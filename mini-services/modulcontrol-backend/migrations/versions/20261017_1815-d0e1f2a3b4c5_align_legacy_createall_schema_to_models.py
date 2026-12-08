"""align legacy create_all-formed schema to models — релизный гейт Wave 1 (GAP-066)

Revision ID: d0e1f2a3b4c5
Revises: c3d4e5f6a7b8
Create Date: 2026-10-17 18:15:00.000000

Назначение: доведение СУЩЕСТВУЮЩЕЙ БД (схема сформирована create_all +
legacy-ALTER из app/core/migrations.py; alembic_version отсутствует) до точного
состояния моделей. Закрывает 12 строк legacy-расхождений schema-diff Wave 1
(9 объектов; счётчик уточнён сверкой арифметики — отчёт FINAL RELEASE BLOCKER
CLOSURE 17.10 §6.3: «13» было счётной неточностью):
  - 5 модельных индексов, отсутствующих на легаси-схеме
    (ix_leads_external_ref, ix_organizations_org_code, ix_quotes_deleted_at,
     ix_rfqs_deleted_at, ix_stock_items_organization_id);
  - tightening NOT NULL + server_default 'UNKNOWN' для
    delivery_audits.overdelivery_status/schedule_status/price_status
    (на живой БД nullable без default; NULL-значений 187 из 1157 по каждой —
     backfill 'UNKNOWN' выполняется этой же ревизией ДО перестройки таблицы);
  - FK shortages.purchase_order_item_id → purchase_order_items.id
    (ondelete SET NULL; требует batch-реконструкции таблицы; сирот на живой
     БД нет — проверка 17.10: 0 из 623; ревизия падает с явной ошибкой, если
     сироты появились, — молчаливая потеря целостности недопустима).

W1-структуры (ai_tasks.failure_type, ux_delivery_items, as_built.approved_by/at)
этой ревизией НЕ создаются — их создают штатные ревизии a1b2c3d4e5f6,
b2c3d4e5f6a7, c3d4e5f6a7b8. Ревизия содержит fail-safe tripwire: если W1-структуры
отсутствуют, существующая БД была заштампована НЕ тем revision'ом — upgrade
останавливается с инструкцией (молчаливо неполная схема недопустима).

Включение существующей БД в миграционный след — КАНОНИЧЕСКАЯ ПРОЦЕДУРА
(ADR-0001 §7; доказана на консистентной копии живой БД, гейт релиза 17.10):

    alembic stamp 5ee41f8ac436   # легаси-БД объявляется на базлайне консолидации
    alembic upgrade head         # a1b2c3d4e5f6 → b2c3d4e5f6a7 → c3d4e5f6a7b8 → d0e1f2a3b4c5

ЗАПРЕЩЕНО: `alembic stamp head` без последующего upgrade по цепочке от
5ee41f8ac436 — эксперимент B-0 (гейт 17.10) доказал, что тогда W1-структуры
остаются несозданными при проставленной версии head.
`stamp 83a4647eb892` + `upgrade head` также невозможен (эксперимент B-1):
незащищённая консолидационная ревизия 5ee41f8ac436 конфликтует с существующими
таблицами (create_table поверх существующих).

Все операции защищены проверками существования: на БД, поднятой
apply-from-zero (и на любой БД, уже соответствующей моделям), upgrade ревизии —
no-op. Сценарий A (создание с нуля) от этого не меняется.

Известное документированное ограничение downgrade: на БД from-zero ревизия
консолидации УЖЕ создала перечисленные структуры, поэтому downgrade -1 с head
убирает их (возврат к состоянию «легаси-схема»), а повторный `upgrade head`
восстанавливает — обратимость проверяется tests/migrations_apply_from_zero.py.
На существующей БД downgrade возвращает легаси-состояние, предшествовавшее
выравниванию. Backfill NULL → 'UNKNOWN' — ОДНОНАПРАВЛЕННАЯ трансформация
данных (стандартная практика для tightening NOT NULL): downgrade возвращает
схему к nullable, но данные остаются 'UNKNOWN' (семантический эквивалент NULL
по ТЗ 6.26/P0-6; восстановление исходных NULL-ов невозможно без внешнего
состояния).

Conventions: docs/adr/0001-migration-convention.md (Wave 1).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'd0e1f2a3b4c5'
down_revision: Union[str, Sequence[str], None] = 'c3d4e5f6a7b8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (таблица, имя индекса, колонки) — 5 модельных индексов, отсутствующих на легаси-схеме
_LEGACY_INDEXES = [
    ("leads", "ix_leads_external_ref", ["external_ref"]),
    ("organizations", "ix_organizations_org_code", ["org_code"]),
    ("quotes", "ix_quotes_deleted_at", ["deleted_at"]),
    ("rfqs", "ix_rfqs_deleted_at", ["deleted_at"]),
    ("stock_items", "ix_stock_items_organization_id", ["organization_id"]),
]

_DA_STATUS_COLUMNS = ("overdelivery_status", "schedule_status", "price_status")
_DA_TYPE = sa.String(length=16)

_FK_NAME = "fk_shortages_purchase_order_item_id_purchase_order_items"


def _inspect() -> sa.Inspector:
    return sa.inspect(op.get_bind())


def _column_nullable(insp: sa.Inspector, table: str, column: str) -> bool | None:
    for col in insp.get_columns(table):
        if col["name"] == column:
            return bool(col["nullable"])
    return None  # колонки нет — решение принимает tripwire/штатная ревизия


def _fk_present(insp: sa.Inspector, table: str, referred: str, local_col: str) -> bool:
    for fk in insp.get_foreign_keys(table):
        if fk.get("referred_table") == referred and list(fk.get("constrained_columns") or []) == [local_col]:
            return True
    return False


def _w1_tripwire(insp: sa.Inspector) -> None:
    """Fail-safe: W1-структуры обязаны существовать ДО этой ревизии.

    На каноническом пути их создают a1b2c3d4e5f6/b2c3d4e5f6a7/c3d4e5f6a7b8.
    Их отсутствие = существующая БД заштампована НЕ 5ee41f8ac436 (например,
    stamp head) — останавливаемся с инструкцией вместо молчаливо неполной схемы.
    """
    missing: list[str] = []
    if _column_nullable(insp, "ai_tasks", "failure_type") is None:
        missing.append("ai_tasks.failure_type (ревизия a1b2c3d4e5f6)")
    idx_names = {ix["name"] for ix in insp.get_indexes("delivery_items")}
    if "ux_delivery_items_delivery_po_item" not in idx_names:
        missing.append("ux_delivery_items_delivery_po_item (ревизия b2c3d4e5f6a7)")
    if _column_nullable(insp, "as_built_documents", "approved_by") is None:
        missing.append("as_built_documents.approved_by (ревизия c3d4e5f6a7b8)")
    if missing:
        raise RuntimeError(
            "Ревизия выравнивания: вектор включения существующей БД некорректен — "
            "отсутствуют структуры Wave 1: " + "; ".join(missing) + ". "
            "Каноническая процедура: alembic stamp 5ee41f8ac436 && alembic upgrade head "
            "(ADR-0001 §7). Штамп head без прохождения цепи W1-ревизий запрещён "
            "(эксперимент B-0, релизный гейт 17.10)."
        )


def upgrade() -> None:
    """Upgrade schema."""
    insp = _inspect()
    _w1_tripwire(insp)

    # --- 1. Пять модельных индексов (только отсутствующие) ---
    for table, name, cols in _LEGACY_INDEXES:
        existing = {ix["name"] for ix in insp.get_indexes(table)}
        if name not in existing:
            op.create_index(name, table, cols, unique=False)

    # --- 2. delivery_audits: backfill NULL → 'UNKNOWN', затем tightening ---
    need_tighten = [
        col for col in _DA_STATUS_COLUMNS
        if _column_nullable(insp, "delivery_audits", col) is True
    ]
    if need_tighten:
        for col in need_tighten:
            # Backfill ДО перестройки таблицы: NOT NULL при копировании строк не нарушится.
            # NULL = «данных для вывода нет» → семантически корректное значение 'UNKNOWN'.
            op.execute(f"UPDATE delivery_audits SET {col} = 'UNKNOWN' WHERE {col} IS NULL")
        with op.batch_alter_table("delivery_audits", schema=None) as batch_op:
            for col in need_tighten:
                batch_op.alter_column(
                    col, existing_type=_DA_TYPE, nullable=False,
                    existing_server_default=None, server_default='UNKNOWN')

    # --- 3. shortages: FK purchase_order_item_id (fail-safe при сиротах) ---
    if not _fk_present(insp, "shortages", "purchase_order_items", "purchase_order_item_id"):
        orphans = op.get_bind().execute(sa.text(
            "SELECT COUNT(*) FROM shortages s "
            "LEFT JOIN purchase_order_items poi ON s.purchase_order_item_id = poi.id "
            "WHERE s.purchase_order_item_id IS NOT NULL AND poi.id IS NULL"
        )).scalar() or 0
        if orphans:
            raise RuntimeError(
                f"Ревизия выравнивания: в 'shortages' обнаружены сироты "
                f"purchase_order_item_id ({orphans} строк без родителя). "
                "FK не создаётся; требуется решение по данным (очистка/restore)."
            )
        with op.batch_alter_table("shortages", schema=None) as batch_op:
            batch_op.create_foreign_key(
                batch_op.f(_FK_NAME), "purchase_order_items",
                ["purchase_order_item_id"], ["id"], ondelete="SET NULL")


def downgrade() -> None:
    """Downgrade schema."""
    insp = _inspect()

    # --- 1. FK shortages ---
    if _fk_present(insp, "shortages", "purchase_order_items", "purchase_order_item_id"):
        with op.batch_alter_table("shortages", schema=None) as batch_op:
            batch_op.drop_constraint(batch_op.f(_FK_NAME), type_="foreignkey")

    # --- 2. delivery_audits: расслабление к легаси-состоянию (nullable, без default) ---
    need_relax = [
        col for col in _DA_STATUS_COLUMNS
        if _column_nullable(insp, "delivery_audits", col) is False
    ]
    if need_relax:
        with op.batch_alter_table("delivery_audits", schema=None) as batch_op:
            for col in need_relax:
                batch_op.alter_column(col, existing_type=_DA_TYPE, nullable=True,
                                      server_default=None)

    # --- 3. Пять индексов ---
    for table, name, _cols in reversed(_LEGACY_INDEXES):
        existing = {ix["name"] for ix in insp.get_indexes(table)}
        if name in existing:
            op.drop_index(name, table_name=table)
