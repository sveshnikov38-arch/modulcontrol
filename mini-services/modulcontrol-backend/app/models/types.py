"""Типы колонок, совместимые с PostgreSQL (JSONB/VECTOR) и SQLite (JSON/Text) — ТЗ Part 3 §8, ADR-001."""
from __future__ import annotations

from typing import Optional

from sqlalchemy import JSON, DateTime, Numeric, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.types import TypeEngine

# JSONB на PostgreSQL, JSON на SQLite
JsonType: TypeEngine = JSON().with_variant(JSONB(), "postgresql")


# --- VectorType (R-04-030, W17 infrastructure block: PostgreSQL 16 + pgvector) ---
# Вариантный тип эмбеддингов:
#   PostgreSQL → pgvector VECTOR (расширение `vector` включается миграцией
#   w17_pg_pgvector_and_fts; HNSW-индекс требует известную dim — см. vector_type());
#   SQLite     → Text (JSON-fallback: список float хранится как JSON-строка, как прежде).
#
# Вариант строится через with_variant (как JsonType выше), а не через сайд-эффект
# импорта: если python-пакет pgvector не установлен, колонка честно деградирует
# до Text и на PostgreSQL (совместимость с SQLite-контуром сохраняется, схема не
# ломается). Обратная совместимость: существующие модели на SQLite не меняются.


def _pg_vector_variant(dim: Optional[int] = None) -> TypeEngine:
    """Dialect-вариант для PostgreSQL: pgvector.sqlalchemy.Vector, иначе Text."""
    try:
        from pgvector.sqlalchemy import Vector as _PgVector
    except Exception:  # noqa: BLE001 — python-пакет pgvector недоступен
        return Text()
    return _PgVector(dim) if dim else _PgVector()


def _make_vector_type(dim: Optional[int] = None) -> TypeEngine:
    """Text с pgvector-вариантом на PostgreSQL (dim=None → VECTOR без typmod)."""
    return Text().with_variant(_pg_vector_variant(dim), "postgresql")


# Дефолтный тип БЕЗ фиксированной размерности (dimension-agnostic: VECTOR
# без typmod — размерность фиксируется при создании HNSW-индекса).
VectorType: TypeEngine = _make_vector_type()


def vector_type(dim: Optional[int] = None) -> TypeEngine:
    """Фабрика векторных колонок фиксированной размерности.

    vector_type(768) → PostgreSQL: VECTOR(768), SQLite: Text (JSON-fallback).
    Использовать, когда размерность эмбеддинга известна заранее (условие
    для HNSW/IVFFlat-индекса в pgvector)."""
    return _make_vector_type(dim)


InetType: TypeEngine = String(64)  # INET на PostgreSQL

Money = Numeric(18, 2)
Rate = Numeric(8, 4)
Confidence = Numeric(5, 4)
__all__ = [
    "JsonType",
    "VectorType",
    "vector_type",
    "InetType",
    "Money",
    "Rate",
    "Confidence",
    "Text",
    "DateTime",
]
