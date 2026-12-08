"""Alembic environment (ASYNC) — MODULCONTROL backend.

Источник URL БД — тот же, что у приложения: app.core.config.settings.database_url.
Приоритет: env DATABASE_URL → settings (MODULCONTROL_*/MC_* overrides, backend/.env,
дефолт sqlite+aiosqlite:///<backend>/data/modulcontrol.db). Приложение при этом
никак не зависит от Alembic (инфраструктура миграций неинвазивна, ТЗ Part 9/14).
"""
from __future__ import annotations

import asyncio
import os
import sys
from logging.config import fileConfig
from pathlib import Path

from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from alembic import context

# backend/ в sys.path — чтобы `app` импортировался при любом cwd запуска alembic
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import settings  # noqa: E402
from app.core.db import Base  # noqa: E402
import app.models  # noqa: E402,F401  — регистрация ВСЕХ моделей в Base.metadata

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _database_url() -> str:
    """URL из окружения, иначе из настроек приложения (тот же источник, что у engine)."""
    return os.environ.get("DATABASE_URL") or settings.database_url


def run_migrations_offline() -> None:
    """Offline-режим: SQL-скрипт без подключения к БД (--sql)."""
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        render_as_batch=True,  # SQLite: ALTER TABLE через batch-копию
    )

    with context.begin_transaction():
        context.run_migrations()


def _configure(connection: Connection) -> None:
    # W17 (путь PostgreSQL): naming convention ADR-001 порождает FK-неймы длиннее
    # 63 символов (например fk_clarification_answers_source_document_version_id_
    # document_versions — 73). SQLite ограничений не имеет; PostgreSQL-сервер
    # молча обрезает идентификатор до 63, но клиентская валидация SQLAlchemy
    # в этом случае падает IdentifierError ещё до отправки DDL. Исторические
    # констрейнт-неймы в миграциях НЕ переименовываем (обратная совместимость
    # со SQLite-контуром) — ослабляем клиентский лимит, сервер сам обрежет
    # (все >63 неймы в репо различимы уже по первым 63 символам).
    if connection.dialect.name == "postgresql":
        connection.dialect.max_identifier_length = 16383
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        render_as_batch=True,  # SQLite: ALTER TABLE через batch-копию
    )


def run_migrations_online() -> None:
    """Online-режим: async-движок (aiosqlite/asyncpg) + run_sync."""
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = _database_url()

    connectable = async_engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    def _do_run_migrations(connection: Connection) -> None:
        _configure(connection)
        with context.begin_transaction():
            context.run_migrations()

    # run_migrations внутри run_sync (транзакция открывается на sync-соединении)
    async def _run_with_transaction() -> None:
        async with connectable.connect() as connection:
            await connection.run_sync(_do_run_migrations)
        await connectable.dispose()

    asyncio.run(_run_with_transaction())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
