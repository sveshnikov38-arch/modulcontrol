"""W17 infrastructure (R-04-030, R-09-072): pgvector + FTS scaffolding (PostgreSQL).

Блок инфраструктуры W17 (PostgreSQL 16 + pgvector + Redis):

На PostgreSQL:
- включает расширение ``vector`` (pgvector) — guarded try/except: расширение
  может отсутствовать в дистрибутиве PG, тогда колонки остаются на
  Text/JSON-fallback (совместимость с SQLite-контуром не ломается);
- scaffolding для векторного/полнотекстового поиска: sanity-проверка типа
  ``vector`` и наличия access methods HNSW/GIN (без создания объектов,
  которых нет в моделях — autogenerate-diff обязан оставаться пустым);
- конвертация легаси Text-колонок векторных эмбеддингов в VECTOR — ТОЛЬКО
  если такие колонки фактически существуют (детекция по Base.metadata:
  колонки, объявленные через app.models.types.VectorType / vector_type() и
  имеющие pgvector-тип на PG-dialect). Сейчас таких колонок в моделях нет —
  миграция ограничивается включением расширения и scaffolding.

На SQLite — no-op (векторного типа нет; JSON-fallback в Text сохраняется).
Идемпотентно по pg_catalog/inspector (ADR-0001).

Revision ID: w5x6y7z8a9b0
Revises: l4m5n6o7p8q0
Create Date: 2026-11-18 12:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "w5x6y7z8a9b0"
down_revision: Union[str, Sequence[str], None] = "l4m5n6o7p8q0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(conn, name: str) -> bool:
    insp = sa.inspect(conn)
    return bool(insp.dialect.has_table(conn, name)) if hasattr(insp.dialect, "has_table") \
        else name in insp.get_table_names()


def _has_column(conn, table: str, column: str) -> bool:
    return column in [c["name"] for c in sa.inspect(conn).get_columns(table)]


def _vector_declared_columns() -> list[tuple[str, str]]:
    """Колонки моделей, объявленные VectorType/vector_type() (pgvector на PG-dialect).

    Источник метаданных — тот же, что у migrations/env.py (target_metadata).
    Ошибка импорта не роняет миграцию: возврат [] (колонки конвертируются
    отдельной ревизией, когда появятся в моделях).
    """
    try:
        from sqlalchemy.dialects import postgresql as _pg

        from app.core.db import Base
        import app.models  # noqa: F401 — регистрация всех моделей
    except Exception:  # noqa: BLE001 — метаданные недоступны вне app-контекста
        return []
    result: list[tuple[str, str]] = []
    dialect = _pg.dialect()
    for table in Base.metadata.tables.values():  # sorted_tables: циклы FK (SAWarning)
        for col in table.columns:
            try:
                impl = col.type.dialect_impl(dialect)
            except Exception:  # noqa: BLE001 — нестандартный тип колонки
                continue
            if type(impl).__module__.startswith("pgvector"):
                result.append((table.name, col.name))
    return result


def _pg_column_udt(conn, table: str, column: str) -> str | None:
    """Фактический udt_name колонки в information_schema (PostgreSQL)."""
    row = conn.execute(
        sa.text("SELECT udt_name FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = :t "
                "AND column_name = :c"),
        {"t": table, "c": column},
    ).first()
    return row[0] if row else None


def _report_scaffolding(conn) -> None:
    """Scaffolding-отчёт: доступность типа vector и access methods HNSW/GIN.

    Никаких объектов не создаёт (в моделях нет векторных колонок — лишние
    объекты ломали бы autogenerate-diff «модели ↔ БД»).
    """
    vector_ok = False
    try:
        conn.execute(sa.text("SELECT '[1,2,3]'::vector"))
        vector_ok = True
    except Exception as exc:  # noqa: BLE001 — расширение не установлено
        print(f"[w17_pg_pgvector_and_fts] WARNING: тип vector недоступен: {exc}")
    ams = {r[0] for r in conn.execute(
        sa.text("SELECT amname FROM pg_am WHERE amname IN ('hnsw', 'gin', 'ivfflat')"))}
    print(f"[w17_pg_pgvector_and_fts] scaffolding: vector_ok={vector_ok}, "
          f"access_methods={sorted(ams)} "
          f"(HNSW-индекс: CREATE INDEX ... USING hnsw (col vector(N)_vector_cosine_ops) — "
          f"требует известную dim, см. app.models.types.vector_type)")


def upgrade() -> None:
    conn = op.get_bind()
    if conn.dialect.name != "postgresql":
        return  # SQLite: no-op — векторный поиск в локальном контуре не включается

    # 1) Расширение vector (pgvector) — guarded: может отсутствовать в сборке PG.
    try:
        conn.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
        print("[w17_pg_pgvector_and_fts] CREATE EXTENSION vector: OK")
    except Exception as exc:  # noqa: BLE001 — расширение недоступно
        print(f"[w17_pg_pgvector_and_fts] WARNING: CREATE EXTENSION vector "
              f"не выполнено (Text/JSON-fallback сохраняется): {exc}")

    # 2) Scaffolding для векторного/полнотекстового поиска.
    _report_scaffolding(conn)

    # 3) Конвертация легаси Text-колонок эмбеддингов в VECTOR — только если
    #    такие колонки существуют в моделях И в БД (Text → vector, data-preserving).
    for table, column in _vector_declared_columns():
        if not (_has_table(conn, table) and _has_column(conn, table, column)):
            continue
        udt = _pg_column_udt(conn, table, column)
        if udt == "vector":
            continue  # уже конвертирована (идемпотентность)
        if udt not in ("text", "varchar", "bpchar"):
            print(f"[w17_pg_pgvector_and_fts] SKIP {table}.{column}: udt={udt} (не Text)")
            continue
        try:
            conn.execute(sa.text(
                f'ALTER TABLE "{table}" ALTER COLUMN "{column}" '
                f"TYPE vector USING \"{column}\"::vector"))
            print(f"[w17_pg_pgvector_and_fts] converted {table}.{column}: text -> vector")
        except Exception as exc:  # noqa: BLE001 — кривые данные не роняют миграцию
            print(f"[w17_pg_pgvector_and_fts] WARNING: конвертация {table}.{column} "
                  f"не выполнена (осталась Text): {exc}")


def downgrade() -> None:
    """Downgrade: снять расширение vector, если на нём не держится ни одна колонка."""
    conn = op.get_bind()
    if conn.dialect.name != "postgresql":
        return  # SQLite: no-op
    vector_columns = conn.execute(sa.text(
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND udt_name = 'vector'")).fetchall()
    if vector_columns:
        print(f"[w17_pg_pgvector_and_fts] WARNING: DROP EXTENSION vector пропущен — "
              f"есть зависимые колонки: {vector_columns}")
        return
    conn.execute(sa.text("DROP EXTENSION IF EXISTS vector"))
    print("[w17_pg_pgvector_and_fts] DROP EXTENSION vector: OK")
