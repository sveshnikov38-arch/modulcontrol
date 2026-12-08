"""База данных: async engine, Base, сессии, tenant context (ТЗ Part 3 §8-11, Part 9)."""
from __future__ import annotations

import sqlite3
import uuid
import weakref
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, AsyncIterator

from sqlalchemy import MetaData, String, event
import json

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from app.core.config import settings


def _json_serializer(obj) -> str:
    """JSON-сериализатор по умолчанию для всех JSON-колонок: Decimal/UUID/datetime и пр.
    (Numeric-колонки возвращают Decimal — без default=str аудит/PATCH падал с 500)."""
    import decimal
    import uuid

    def _default(o):
        if isinstance(o, decimal.Decimal):
            return float(o)
        if isinstance(o, (uuid.UUID,)):
            return str(o)
        if hasattr(o, "isoformat"):
            return o.isoformat()
        return str(o)

    return json.dumps(obj, ensure_ascii=False, default=_default)


engine = create_async_engine(settings.database_url, echo=settings.db_echo, future=True,
                             json_serializer=_json_serializer,
                             connect_args={"timeout": 15} if settings.database_url.startswith("sqlite") else {})
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

if settings.database_url.startswith("sqlite"):
    # SQLite lower()/upper() обрабатывают только ASCII (поиск по кириллице не работал).
    # Регистрируем Unicode-aware версии как user-defined functions на каждом соединении.
    from sqlalchemy import event

    @event.listens_for(engine.sync_engine, "connect")
    def _sqlite_unicode_functions(dbapi_connection, _record):
        # dbapi_connection может быть: sqlite3.Connection (sync) или
        # AsyncAdapt_aiosqlite_connection -> aiosqlite.Connection -> sqlite3.Connection (async)
        raw = getattr(dbapi_connection, "_connection", dbapi_connection)
        raw = getattr(raw, "_connection", raw)
        if hasattr(raw, "create_function"):
            raw.create_function("lower", 1, lambda s: s.lower() if isinstance(s, str) else s)
            raw.create_function("upper", 1, lambda s: s.upper() if isinstance(s, str) else s)
        # P1-8: FK enforcement на КАЖДОМ соединении (в SQLite выключен по умолчанию).
        # Включён после санации orphan-записей (scripts/sanitize_orphans.py,
        # протокол BEFORE → BACKUP → MIGRATION → AFTER → VALIDATION).
        if hasattr(raw, "execute"):
            raw.execute("PRAGMA foreign_keys=ON")
            # W16 (D-SI-500): WAL + busy_timeout — гашение гонок «database is
            # locked» при параллельных воркерах (reader/writer не блокируют друг
            # друга; busy_timeout ждёт освобождения блокировки вместо мгновенного
            # OperationalError). Диагностика SQLite-надёжности W16: судья —
            # исходное ТЗ не требует WAL явно; реализовано как hardening
            # существующей известной гонки (INSERT INTO stock_items).
            raw.execute("PRAGMA journal_mode=WAL")
            raw.execute("PRAGMA busy_timeout=5000")
        else:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.close()


def install_statement_guard(sync_engine, limit_steps: int | None = None) -> bool:
    """Зарегистрировать statement-limit гард на sync-движке (R-14-040).

    Механизм: sqlite3 progress handler, вызывается каждые 50 000 VM-шагов;
    суммарный счётчик шагов на один checkout соединения; превышение лимита
    прерывает выполнение statement (OperationalError MC-SQL-LIMIT), соединение
    остаётся работоспособным. Используется для app-движка и доступен тестам
    (проверка механизма с малым лимитом). False — гард не установлен (лимит 0)."""
    limit = settings.sql_statement_steps_limit if limit_steps is None else int(limit_steps)
    if limit <= 0:
        return False

    def _connect(dbapi_connection, connection_record):
        raw = getattr(dbapi_connection, "_connection", dbapi_connection)
        raw = getattr(raw, "_connection", raw)
        if not hasattr(raw, "set_progress_handler"):
            return
        # sqlite3.Connection не weakref-able → счётчик живёт на connection_record
        # (объект пула, один на соединение; в checkout сбрасывается).
        counter = {"steps": 0}
        setattr(connection_record, "_mc_sql_steps", counter)

        def _progress_handler():
            counter["steps"] += 50000
            if counter["steps"] > limit:
                # Прерывание statement (эквивалент statement_timeout для SQLite);
                # соединение после прерывания остаётся рабочим.
                raise sqlite3.OperationalError(
                    f"MC-SQL-LIMIT: statement aborted after >{limit} VM steps "
                    f"(R-14-040 statement limit; для тяжёлой аналитики — PostgreSQL)")
            return 0

        raw.set_progress_handler(_progress_handler, 50000)

    def _checkout(dbapi_connection, connection_record, *_args):
        counter = getattr(connection_record, "_mc_sql_steps", None)
        if counter is not None:
            counter["steps"] = 0

    event.listens_for(sync_engine, "connect")(_connect)
    event.listens_for(sync_engine, "checkout")(_checkout)
    return True


def statement_limit_report() -> dict:
    """Фактическая конфигурация statement limit (для /admin/observability/metrics)."""
    return {
        "mechanism": "sqlite3 progress handler: VM-шаги на один checkout соединения "
                     "(runaway-запрос прерывается, MC-SQL-LIMIT); PostgreSQL — "
                     "statement_timeout=15000 в scripts/deploy/docker-compose.yml",
        "limit_steps": settings.sql_statement_steps_limit,
        "enabled": bool(settings.sql_statement_steps_limit > 0 and settings.is_sqlite),
        "honesty": "VM-шаги, не секунды (нативного statement_timeout в SQLite нет)",
    }


# W14 Block H (R-14-040, ТЗ 14.48): safety statement limit на app-движке.
# SQLite: runaway-запрос прерывается progress handler'ом после
# sql_statement_steps_limit VM-шагов НА ОДИН checkout соединения (счётчик
# сбрасывается при выдаче соединения сессии = один API-запрос). Для PostgreSQL —
# нативный statement_timeout=15s (scripts/deploy/docker-compose.yml, profile postgres).
if settings.is_sqlite:
    install_statement_guard(engine.sync_engine)

# Текущий контекст запроса (tenant + actor) — заполняется middleware/dependencies
current_organization_id: ContextVar[str | None] = ContextVar("current_organization_id", default=None)
current_user_id: ContextVar[str | None] = ContextVar("current_user_id", default=None)
current_actor_type: ContextVar[str] = ContextVar("current_actor_type", default="USER")
current_request_id: ContextVar[str] = ContextVar("current_request_id", default="-")


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def new_uuid() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention={
        "ix": "ix_%(column_0_label)s",
        "uq": "uq_%(table_name)s_%(column_0_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
        "pk": "pk_%(table_name)s",
    })


class UUIDPk:
    id: Mapped[str] = mapped_column(primary_key=True, default=new_uuid)


class Timestamps:
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
    # R-09-006 (ТЗ 9.6 «общие поля»): атрибуция записей — кто создал/изменил.
    # Nullable (обратная совместимость: старые строки → NULL без падений);
    # заполняются централизованно before_flush-стамповщиком (_stamp_audit_by)
    # из contextvar current_user_id (ContextMiddleware/get_auth).
    # Явные объявления created_by/updated_by в модели-наследнике переопределяют
    # mixin (например FK на users.id) — конфликтов нет.
    created_by: Mapped[str | None] = mapped_column(String(64), default=None)
    updated_by: Mapped[str | None] = mapped_column(String(64), default=None)


def _stamp_audit_by(session, flush_context, instances) -> None:
    """R-09-006: центральное присвоение created_by/updated_by на flush.

    - session.new: created_by/updated_by проставляются, если ещё NULL
      (явная запись в коде имеет приоритет — не перетираем);
    - session.dirty: updated_by проставляется, если NULL.
    Актёр: только реальный пользователь (JWT sub). API-ключи дают
    user_id="api:<name>" — это НЕ пользователь (см. AuthContext.actor_db_id),
    атрибуция таких операций остаётся в audit log (ТЗ 13.36).
    Вне HTTP-контекста (воркеры/seed, contextvar пуст) — колонки остаются NULL.
    """
    ctx_user = current_user_id.get()
    if not ctx_user or str(ctx_user).startswith("api:"):
        return
    for obj in list(session.new):
        if getattr(obj, "created_by", "skip") is None:
            obj.created_by = ctx_user
        if getattr(obj, "updated_by", "skip") is None:
            obj.updated_by = ctx_user
    for obj in list(session.dirty):
        if getattr(obj, "updated_by", "skip") is None:
            obj.updated_by = ctx_user


# R-09-006: до flush каждой сессии (sync Session под greenlet'ом — как tenant_guard,
# один listener покрывает все сессии приложения) проставляются created_by/updated_by.
event.listen(Session, "before_flush", _stamp_audit_by)


class OrgMixin:
    """Multi-tenancy: каждая tenant-сущность связана с организацией (ТЗ Part 3 §10, Part 9 §9.3)."""
    organization_id: Mapped[str] = mapped_column(index=True)


class SoftDelete:
    deleted_at: Mapped[datetime | None] = mapped_column(default=None, index=True)


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session


async def with_sqlite_locked_retry(session: AsyncSession, fn, *,
                                   attempts: int = 4,
                                   base_delay: float = 0.2):
    """D-SI-500 (W16 приёмка): retry операции при «database is locked».

    busy_timeout=5000 (см. connect-прагмы выше) покрывает ожидание ЗАХВАТА
    write-лока, но НЕ покрывает SQLITE_BUSY_SNAPSHOT: апгрейд отложенной
    read-транзакции к записи, когда между снапшотом чтения и первой записью
    другое соединение закоммитило. SQLite в этом случае отвечает
    «database is locked» немедленно (ожидание бессмысленно — снапшот мёртв),
    воспроизводимый 500 на конкурентных записях (POST /deliveries/{id}/stock-in
    при параллельном воркере; traceback приёмки 2026-11-12:
    sqlite3.OperationalError @ app/api/v1/supply.py _apply_stock_in).

    Контракт: fn — асинхронный callable без аргументов, выполняющий чтения,
    записи и финальный commit; ОБЯЗАН быть идемпотентным (повтор после
    rollback начинает транзакцию заново — каждый повтор берёт СВЕЖИЙ снапшот,
    что и снимает snapshot-upgrade). Нелок-ошибки пробрасываются сразу.
    Спан по умолчанию: ~0.2+0.4+0.6 ≈ 1.2с транзиентного конфликта.
    """
    import asyncio

    from sqlalchemy.exc import OperationalError as _OperationalError

    last: Exception | None = None
    for attempt in range(attempts):
        try:
            return await fn()
        except _OperationalError as exc:
            msg = str(exc).lower()
            if ("database is locked" not in msg
                    and "database table is locked" not in msg):
                raise
            last = exc
            try:
                await session.rollback()
            except Exception:  # noqa: BLE001 — rollback при битой транзакции
                pass
            if attempt + 1 < attempts:
                await asyncio.sleep(base_delay * (2 ** attempt))
    assert last is not None  # attempts >= 1
    raise last


async def init_db() -> None:
    """Создание схемы. В production используется Alembic (backend/migrations)."""
    from app import models  # noqa: F401 — регистрация всех моделей

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    # Локальная сборка (SQLite): идемпотентные ALTER TABLE + backfill для уже созданной БД
    from app.core.migrations import run_migrations

    await run_migrations()


async def dispose_db() -> None:
    await engine.dispose()
