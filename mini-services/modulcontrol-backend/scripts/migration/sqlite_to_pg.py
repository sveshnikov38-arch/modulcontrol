# -*- coding: utf-8 -*-
"""SQLite → PostgreSQL миграция (W17 infrastructure, R-04-030).

Одноразовый/повторно используемый инструмент переноса данных MODULCONTROL
из локального SQLite-контура в PostgreSQL 16 (asyncpg). Фазы:

  A  Схема       — ``alembic upgrade head`` против ``--pg-url`` (subprocess,
                   cwd=backend; URL через env DATABASE_URL/MC_DATABASE_URL —
                   тот же механизм инъекции, что и в migrations/env.py).
  B  Данные      — таблица-за-таблицей в FK-зависимом порядке
                   (Base.metadata.sorted_tables), SQLAlchemy Core батчами
                   (asyncpg, executemany). FK-констрейнты на время загрузки
                   переводятся в replica-режим (session_replication_role,
                   суперпользователь) — в схеме есть self-referencing FK
                   (acts/equipment_categories/organizations/requirements),
                   поэтому построчная валидация выполняется ЯВНО в фазе C.
  C  Верификация — построчные счётчики SQLite↔PG; финансовый паритет —
                   ТОЧНЫЕ Decimal-суммы по всем Numeric-колонкам; tenant
                   parity — мультимножества organization_id по tenant-таблицам
                   (GROUP BY organization_id); FK-целостность PG (anti-join по
                   каждому FK-констрейнту) и SQLite (PRAGMA foreign_key_check);
                   alembic_version == head.
  D  Манифест    — JSON-манифест отката (pg_url замаскирован — пароль не
                   попадает в артефакты).

Идемпотентность: если целевые таблицы PG уже непусты — FAIL с внятным
сообщением; повторный прогон поверх существующих данных требует явного
``--truncate-first`` (TRUNCATE ... CASCADE переносимых таблиц).

Пример:
  python scripts/migration/sqlite_to_pg.py \
      --sqlite-path data/modulcontrol.db \
      --pg-url postgresql://user:***@127.0.0.1:5432/modulcontrol \
      --batch-size 5000 --rollback-manifest /tmp/rollback.json

Exit-коды: 0 OK; 2 верификация провалена; 3 операционная ошибка;
4 целевые таблицы непусты (нужен --truncate-first).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import quote

import sqlalchemy as sa

BACKEND_DIR = Path(__file__).resolve().parents[2]  # backend/
LOG_PREFIX = "[sqlite_to_pg]"

EXIT_OK = 0
EXIT_VERIFY_FAILED = 2
EXIT_ERROR = 3
EXIT_NOT_EMPTY = 4

ALEMBIC_VERSION_TABLE = "alembic_version"


def log(msg: str) -> None:
    print(f"{LOG_PREFIX} {msg}", flush=True)


def mask_url(url: str) -> str:
    """Замаскировать пароль в URL (секреты не печатаются и не пишутся в артефакты)."""
    return re.sub(r"(://[^:/@\s]+:)[^@\s]+(@)", r"\1***\2", url)


def normalize_pg_url(url: str) -> str:
    """postgresql:// → postgresql+asyncpg:// (psycopg/psycopg2 в стенде нет)."""
    if url.startswith("postgresql+asyncpg://"):
        return url
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+asyncpg://", 1)
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+asyncpg://", 1)
    return url


def sqlite_ro_engine_url(path: Path) -> str:
    """Read-only SQLite URL (mode=ro — источник гарантируется НЕизменяемым)."""
    return f"sqlite:///file:{quote(str(path))}?mode=ro&uri=true"


def open_ro(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{quote(str(path))}?mode=ro", uri=True)
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


# --------------------------------------------------------------------------
# Метаданные моделей (источник порядка/типов) и head миграций
# --------------------------------------------------------------------------

def load_app_metadata() -> sa.MetaData:
    """Base.metadata ВСЕХ моделей (import-time only; движок не подключается).

    MC_DATABASE_URL форсируется в валидный dummy ДО импорта app.* — ambient
    DATABASE_URL может быть невалидным (известный питфолл стенда), а
    app.core.db создаёт движок на import.
    """
    os.environ["MC_DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"
    os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"
    sys.path.insert(0, str(BACKEND_DIR))
    from app.core.db import Base  # noqa: E402
    import app.models  # noqa: E402,F401 — регистрация ВСЕХ моделей

    return Base.metadata


def alembic_head() -> str:
    """Текущий head миграций (без subprocess, через ScriptDirectory)."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    return ScriptDirectory.from_config(cfg).get_current_head()


# --------------------------------------------------------------------------
# Фаза A: схема
# --------------------------------------------------------------------------

def run_alembic(args: list[str], pg_url: str) -> tuple[int, str]:
    env = dict(os.environ)
    env["DATABASE_URL"] = pg_url       # migrations/env.py: приоритет env DATABASE_URL
    env["MC_DATABASE_URL"] = pg_url    # app.core.config: движок создаётся с тем же URL
    env.pop("MODULCONTROL_DATABASE_URL", None)
    proc = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(BACKEND_DIR / "alembic.ini"), *args],
        cwd=str(BACKEND_DIR), env=env, capture_output=True, text=True, timeout=1800,
    )
    return proc.returncode, proc.stdout + proc.stderr



async def auto_widen_varchars(src_eng, dst_eng, tables: list[str]) -> list[str]:
    """W17 (R-03-008): SQLite не enforce-ит VARCHAR(n) — в governed-данных встречаются
    строки длиннее декларации модели. Перед загрузкой вычисляем MAX(LENGTH(col)) в
    источнике и при превышении расширяем PG-колонку (ALTER TYPE VARCHAR(n)) —
    widening lossless, данные не изменяются. Возвращает список выполненных widening."""
    import sqlalchemy as sa  # noqa: PLC0415

    widened: list[str] = []
    async with dst_eng.begin() as dconn:  # begin(): ALTER-коммиты при выходе (connect() бы откатил)
        for name in tables:
            tbl = name
            # текущие VARCHAR-колонки в PG
            cols = (await dconn.execute(sa.text(
                "SELECT column_name, character_maximum_length FROM information_schema.columns "
                "WHERE table_name = :t AND data_type = 'character varying'"),
                {"t": tbl})).all()
            if not cols:
                continue
            with src_eng.connect() as sconn:
                for col, maxlen in cols:
                    if not maxlen:
                        continue
                    try:
                        m = (sconn.execute(sa.text(
                            f'SELECT MAX(LENGTH("{col}")) FROM "{tbl}"'))).scalar()
                    except Exception:  # noqa: BLE001 — нет такой колонки в источнике
                        continue
                    if m is not None and int(m) > int(maxlen):
                        newn = max(int(m), int(maxlen) * 2, 64)
                        await dconn.execute(sa.text(
                            f'ALTER TABLE "{tbl}" ALTER COLUMN "{col}" '
                            f'TYPE VARCHAR({newn})'))
                        widened.append(f"{tbl}.{col}: varchar({maxlen}) -> varchar({newn})")
    for w in widened:
        log(f"  WIDEN {w} (SQLite не enforce-ил длину; данные сохранены полностью)")
    return widened

def phase_a_schema(pg_url: str) -> None:
    log("PHASE A: alembic upgrade head (PostgreSQL)")
    rc, out = run_alembic(["upgrade", "head"], pg_url)
    if rc != 0:
        log(out[-4000:])
        raise RuntimeError(f"alembic upgrade head failed (rc={rc})")
    for line in out.strip().splitlines()[-3:]:
        log(f"  alembic: {line.strip()}")


# --------------------------------------------------------------------------
# Обзор SQLite и выбор порядка переноса
# --------------------------------------------------------------------------

def survey_sqlite(path: Path) -> tuple[list[str], dict[str, int]]:
    """Таблицы SQLite (без sqlite_%) + счётчики строк."""
    conn = open_ro(path)
    try:
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        counts = {t: conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}
        return tables, counts
    finally:
        conn.close()


def sqlite_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')}


def choose_order(metadata: sa.MetaData, sqlite_tables: list[str],
                 subset: set[str] | None) -> tuple[list[str], list[str], list[str]]:
    """Порядок переноса: sorted_tables (topological по FK) + extra-таблицы.

    Возвращает (ordered, only_sqlite, only_pg_schema):
      ordered        — таблицы к переносу в FK-зависимом порядке;
      only_sqlite    — таблицы SQLite вне метаданных моделей;
      only_pg_schema — таблицы моделей без источника в SQLite (останутся пустыми).
    """
    meta_names = set(metadata.tables.keys())
    known = set(sqlite_tables)
    chosen = known if subset is None else {t for t in subset if t in known}
    if subset is not None:
        unknown = sorted(subset - known)
        if unknown:
            log(f"WARN: --tables содержит отсутствующие в SQLite таблицы: {unknown}")

    ordered = [t.name for t in metadata.sorted_tables if t.name in chosen]
    extras = sorted(t for t in chosen if t not in meta_names)
    only_sqlite = sorted(known - meta_names - {ALEMBIC_VERSION_TABLE})
    only_pg = sorted(meta_names - known - {ALEMBIC_VERSION_TABLE})
    # alembic_version не переносим: фаза A ставит head, а верификация сверяет
    result = [t for t in ordered + extras if t != ALEMBIC_VERSION_TABLE]
    return result, only_sqlite, only_pg


def preflight_drift(conn: sqlite3.Connection, metadata: sa.MetaData, tables: list[str]) -> None:
    """Дрейф схемы SQLite ↔ метаданных моделей (missing/extra колонки)."""
    problems: list[str] = []
    for name in tables:
        meta_table = metadata.tables.get(name)
        if meta_table is None:
            continue
        actual = sqlite_columns(conn, name)
        missing = [c.name for c in meta_table.columns if c.name not in actual]
        extra = sorted(actual - {c.name for c in meta_table.columns})
        if missing:
            problems.append(f"{name}: колонки моделей отсутствуют в SQLite: {missing}")
        if extra:
            problems.append(f"{name}: лишние колонки в SQLite (данные будут отброшены): {extra}")
    if problems:
        raise RuntimeError(
            "Дрейф схемы SQLite ↔ моделей (перенос невозможен без решения): " + "; ".join(problems))


# --------------------------------------------------------------------------
# Фаза B: данные
# --------------------------------------------------------------------------

async def phase_b_data(pg_url: str, sqlite_path: Path, metadata: sa.MetaData,
                       tables: list[str], batch_size: int,
                       truncate_first: bool) -> tuple[dict[str, int], list[str]]:
    """Копирование данных. Возвращает ({таблица: строк}, [truncated])."""
    from sqlalchemy import create_engine
    from sqlalchemy.ext.asyncio import create_async_engine

    src_url = sqlite_ro_engine_url(sqlite_path)
    src_eng = create_engine(src_url)
    dst_eng = create_async_engine(pg_url)
    copied: dict[str, int] = {}
    truncated: list[str] = []
    replica_ok = True  # session_replication_role=replica (нужен суперпользователь)

    try:
        # 0) Гвард идемпотентности: непустые целевые таблицы.
        async with dst_eng.connect() as conn:
            non_empty: list[tuple[str, int]] = []
            for name in tables:
                # alembic_version заполняется фазой A (upgrade head) — не данные
                if name == ALEMBIC_VERSION_TABLE:
                    continue
                n = (await conn.execute(sa.text(f'SELECT COUNT(*) FROM "{name}"'))).scalar()
                if n:
                    non_empty.append((name, int(n)))
        if non_empty:
            detail = ", ".join(f"{t}={n}" for t, n in non_empty[:10]) \
                + (" ..." if len(non_empty) > 10 else "")
            if not truncate_first:
                raise TableNotEmptyError(
                    "Целевые таблицы PG уже непусты (повторный прогон). "
                    "Используйте --truncate-first для явной перезаписи. Непустые: " + detail)
            log(f"--truncate-first: TRUNCATE {len(non_empty)} непустых таблиц (CASCADE)")
            names_sql = ", ".join(f'"{t}"' for t, _ in non_empty)
            async with dst_eng.begin() as conn:
                await conn.execute(sa.text(f"TRUNCATE TABLE {names_sql} CASCADE"))
            truncated = [t for t, _ in non_empty]

        # 1) Копирование (по таблице — одна транзакция: атомарность на таблицу).
        for name in tables:
            meta_table = metadata.tables.get(name)
            t0 = time.monotonic()
            rows = 0
            if meta_table is None:
                raise RuntimeError(
                    f"Таблица {name} отсутствует в метаданных моделей — перенос "
                    f"extra-таблиц вне моделей требует ручной проекции (в схеме MODULCONTROL "
                    f"таких нет; проверьте источник)")
            with src_eng.connect() as sconn:
                result = sconn.execute(
                    sa.select(meta_table).execution_options(yield_per=batch_size))
                async with dst_eng.begin() as pconn:
                    if replica_ok:
                        try:
                            await pconn.execute(sa.text("SET session_replication_role = replica"))
                        except Exception:  # noqa: BLE001 — не суперпользователь
                            replica_ok = False
                            log("  WARN: session_replication_role недоступен — FK включены "
                                "(порядок sorted_tables)")
                    for partition in result.partitions():
                        batch = [dict(r._mapping) for r in partition]
                        if batch:
                            await pconn.execute(sa.insert(meta_table), batch)
                            rows += len(batch)
            copied[name] = rows
            log(f"  table={name} rows={rows} seconds={time.monotonic() - t0:.2f}s")
    finally:
        src_eng.dispose()
        await dst_eng.dispose()

    return copied, truncated


class TableNotEmptyError(RuntimeError):
    """Целевые таблицы PG непусты — нужен явный --truncate-first."""


# --------------------------------------------------------------------------
# Фаза C: верификация
# --------------------------------------------------------------------------

def _decimal(v: Any) -> Decimal:
    return v if isinstance(v, Decimal) else Decimal(str(v))


async def _stream_sum(conn: Any, selectable: Any) -> Decimal:
    """Точная Decimal-сумма одиночной колонки (python-side, без float-SUM)."""
    total = Decimal(0)
    result = await conn.execute(selectable.execution_options(yield_per=20000))
    for partition in result.partitions():
        for (v,) in partition:
            if v is not None:
                total += _decimal(v)
    return total


async def phase_c_verify(pg_url: str, sqlite_path: Path, metadata: sa.MetaData,
                         tables: list[str]) -> dict[str, Any]:
    from sqlalchemy import create_engine
    from sqlalchemy.ext.asyncio import create_async_engine

    report: dict[str, Any] = {
        "count_mismatches": [], "financial_mismatches": [], "tenant_mismatches": [],
        "fk_violations": [], "fk_constraints_checked": 0, "sqlite_fk_check_violations": 0,
        "financial_columns_checked": 0, "tenant_tables_checked": 0,
        "alembic_head": None, "alembic_head_expected": alembic_head(),
    }
    src_url = sqlite_ro_engine_url(sqlite_path)
    dst_eng = create_async_engine(pg_url)
    src_conn = open_ro(sqlite_path)
    try:
        # 1) Построчные счётчики.
        async with dst_eng.connect() as pconn:
            for name in tables:
                pg_n = (await pconn.execute(sa.text(f'SELECT COUNT(*) FROM "{name}"'))).scalar()
                sq_n = src_conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
                if int(pg_n) != int(sq_n):
                    report["count_mismatches"].append(
                        {"table": name, "sqlite": int(sq_n), "pg": int(pg_n)})
        ok_counts = len(tables) - len(report["count_mismatches"])
        log(f"  counts: {ok_counts}/{len(tables)} равны")

        # 2) Финансовый паритет: точные Decimal-суммы по всем Numeric-колонкам.
        # W17-FINAL (S2-fix): sync-SA Connection не поддерживает async-with
        # (реальный дефект: PHASE C падал TypeError/тихо деградировал в 0 колонок).
        # Sync-соединение открывается штатным sync-контекстом ВНЕ async-with.
        src_eng = create_engine(src_url)
        with src_eng.connect() as sconn:
          async with dst_eng.connect() as pconn:
            for name in tables:
                meta_table = metadata.tables.get(name)
                if meta_table is None:
                    continue
                for col in meta_table.columns:
                    if not isinstance(col.type, sa.Numeric):
                        continue
                    report["financial_columns_checked"] += 1
                    pg_sum = await _stream_sum(pconn, sa.select(col))
                    sq_sum = Decimal(0)
                    result = sconn.execute(sa.select(col).execution_options(yield_per=20000))
                    for partition in result.partitions():
                        for (v,) in partition:
                            if v is not None:
                                sq_sum += _decimal(v)
                    if pg_sum != sq_sum:
                        report["financial_mismatches"].append(
                            {"table": name, "column": col.name,
                             "sqlite": str(sq_sum), "pg": str(pg_sum)})
        src_eng.dispose()
        log(f"  financial: {report['financial_columns_checked']} Numeric-колонок сверено, "
            f"несовпадений {len(report['financial_mismatches'])}")

        # 3) Tenant parity: мультимножества organization_id (GROUP BY) на обеих сторонах.
        async with dst_eng.connect() as pconn:
            for name in tables:
                meta_table = metadata.tables.get(name)
                if meta_table is None or "organization_id" not in meta_table.columns:
                    continue
                report["tenant_tables_checked"] += 1
                pg_map = {r[0]: int(r[1]) for r in (await pconn.execute(sa.text(
                    f'SELECT organization_id, COUNT(*) FROM "{name}" '
                    f"WHERE organization_id IS NOT NULL GROUP BY organization_id"))).all()}
                sq_map = {r[0]: int(r[1]) for r in src_conn.execute(
                    f'SELECT organization_id, COUNT(*) FROM "{name}" '
                    f'WHERE organization_id IS NOT NULL GROUP BY organization_id')}
                if pg_map != sq_map:
                    report["tenant_mismatches"].append({"table": name})
        log(f"  tenant: {report['tenant_tables_checked']} tenant-таблиц сверено, "
            f"несовпадений {len(report['tenant_mismatches'])}")

        # 4) FK-целостность: SQLite foreign_key_check + PG anti-join по каждому констрейнту.
        fk_rows = src_conn.execute("PRAGMA foreign_key_check").fetchall()
        report["sqlite_fk_check_violations"] = len(fk_rows)
        async with dst_eng.connect() as pconn:
            inspector = await pconn.run_sync(sa.inspect)
            for name in tables:
                if not inspector.has_table(name):
                    continue
                for fk in inspector.get_foreign_keys(name):
                    report["fk_constraints_checked"] += 1
                    join_conds = " AND ".join(
                        f'c."{l}" = p."{r}"'
                        for l, r in zip(fk["constrained_columns"], fk["referred_columns"]))
                    nulls = " OR ".join(f'c."{c}" IS NULL' for c in fk["constrained_columns"])
                    sql = (f'SELECT COUNT(*) FROM "{name}" AS c '
                           f'LEFT JOIN "{fk["referred_table"]}" AS p ON {join_conds} '
                           f'WHERE p."{fk["referred_columns"][0]}" IS NULL '
                           f"AND NOT ({nulls})")
                    n = (await pconn.execute(sa.text(sql))).scalar()
                    if int(n):
                        report["fk_violations"].append(
                            {"table": name, "ref": fk["referred_table"], "violations": int(n)})
        log(f"  fk: PG-констрейнтов проверено {report['fk_constraints_checked']}, "
            f"violations {len(report['fk_violations'])}; "
            f"SQLite foreign_key_check violations {report['sqlite_fk_check_violations']}")

        # 5) alembic_version == head.
        async with dst_eng.connect() as pconn:
            ver = (await pconn.execute(
                sa.text(f"SELECT version_num FROM {ALEMBIC_VERSION_TABLE}"))).scalar()
        report["alembic_head"] = ver
        if ver != report["alembic_head_expected"]:
            report["count_mismatches"].append(
                {"table": ALEMBIC_VERSION_TABLE,
                 "sqlite": report["alembic_head_expected"], "pg": ver})
        log(f"  alembic_version={ver} (expected {report['alembic_head_expected']})")
    finally:
        src_conn.close()
        await dst_eng.dispose()

    return report


# --------------------------------------------------------------------------
# Фаза D: манифест отката
# --------------------------------------------------------------------------

def phase_d_manifest(sqlite_path: Path, pg_url: str, copied: dict[str, int],
                     out_path: Path | None) -> dict[str, Any]:
    manifest = {
        "source_sqlite": str(sqlite_path),
        "pg_url_masked": mask_url(pg_url),
        "tables": [{"name": t, "rows": rows} for t, rows in sorted(copied.items())],
        "alembic_head": alembic_head(),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "rollback_instructions": (
            "drop schema public cascade; rollback = untouched SQLite source "
            "(источник открывался mode=ro и не изменялся; PG-контур откатывается "
            "очисткой схемы, приложение возвращается на database_url=sqlite)"),
        "tool": "scripts/migration/sqlite_to_pg.py (W17, R-04-030)",
    }
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        log(f"PHASE D: rollback manifest → {out_path}")
    return manifest


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def parse_args(argv: Iterable[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="SQLite → PostgreSQL migration tool (MODULCONTROL W17)")
    p.add_argument("--sqlite-path", required=True, help="путь к исходному .db (НЕ изменяется)")
    p.add_argument("--pg-url", required=True,
                   help="PostgreSQL URL (postgresql:// или postgresql+asyncpg://)")
    p.add_argument("--batch-size", type=int, default=5000, help="размер батча insert (default 5000)")
    p.add_argument("--tables", default=None, help="подмножество таблиц через запятую (default: все)")
    p.add_argument("--skip-verify", action="store_true", help="пропустить фазу C (верификацию)")
    p.add_argument("--rollback-manifest", default=None, help="путь вывода JSON-манифеста отката")
    p.add_argument("--dry-run", action="store_true", help="только план схемы и счётчики, без записи")
    p.add_argument("--truncate-first", action="store_true",
                   help="TRUNCATE ... CASCADE непустых целевых таблиц вместо отказа")
    return p.parse_args(argv)


def main(argv: Iterable[str] | None = None) -> int:
    args = parse_args(argv)
    t_start = time.monotonic()
    sqlite_path = Path(args.sqlite_path).expanduser().resolve()
    pg_url = normalize_pg_url(args.pg_url)
    subset = {t.strip() for t in args.tables.split(",") if t.strip()} if args.tables else None

    if not sqlite_path.exists():
        log(f"ERROR: sqlite-источник не найден: {sqlite_path}")
        return EXIT_ERROR

    log(f"source_sqlite={sqlite_path} (read-only)")
    log(f"pg_url={mask_url(pg_url)}")

    try:
        metadata = load_app_metadata()
        sqlite_tables, sqlite_counts = survey_sqlite(sqlite_path)
        ordered, only_sqlite, only_pg = choose_order(metadata, sqlite_tables, subset)

        if only_sqlite:
            log(f"WARN: таблицы вне метаданных моделей: {only_sqlite}")
        if only_pg:
            log(f"WARN: таблицы схемы PG без источника в SQLite (останутся пустыми): {only_pg}")

        if not args.dry_run:
            conn = open_ro(sqlite_path)
            try:
                preflight_drift(conn, metadata, [t for t in ordered if t in metadata.tables])
            finally:
                conn.close()

        if args.dry_run:
            plan_rows = sum(sqlite_counts.get(t, 0) for t in ordered)
            log(f"DRY-RUN: план переноса {len(ordered)} таблиц, суммарно {plan_rows} строк:")
            for t in ordered:
                log(f"  - {t}: {sqlite_counts.get(t, 0)} строк")
            log(f"schema plan: alembic upgrade head → head={alembic_head()} "
                f"(сам прогон в --dry-run не выполняется)")
            log(f"DRY-RUN OK: {time.monotonic() - t_start:.1f}s")
            return EXIT_OK

        phase_a_schema(pg_url)

        import asyncio

        async def _widen_and_copy():
            # W17: авто-widening VARCHAR (SQLite не enforce-ит длины; widening lossless)
            from sqlalchemy import create_engine
            from sqlalchemy.ext.asyncio import create_async_engine

            wsrc = create_engine(sqlite_ro_engine_url(sqlite_path))
            wdst = create_async_engine(pg_url)
            try:
                await auto_widen_varchars(wsrc, wdst, ordered)
            finally:
                wsrc.dispose()
                await wdst.dispose()
            return await phase_b_data(
                pg_url, sqlite_path, metadata, ordered,
                max(1, args.batch_size), args.truncate_first)

        copied, truncated = asyncio.run(_widen_and_copy())
        total_rows = sum(copied.values())
        log(f"PHASE B OK: {len(copied)} таблиц, {total_rows} строк")

        report: dict[str, Any] = {}
        if not args.skip_verify:
            log("PHASE C: верификация")
            report = asyncio.run(phase_c_verify(pg_url, sqlite_path, metadata, ordered))
    except TableNotEmptyError as exc:
        log(f"NOT-EMPTY: {exc}")
        return EXIT_NOT_EMPTY
    except RuntimeError as exc:
        log(f"ERROR: {exc}")
        return EXIT_ERROR

    manifest = phase_d_manifest(sqlite_path, pg_url, copied,
                                Path(args.rollback_manifest) if args.rollback_manifest else None)

    problems = (len(report.get("count_mismatches", []))
                + len(report.get("financial_mismatches", []))
                + len(report.get("tenant_mismatches", []))
                + len(report.get("fk_violations", []))
                + report.get("sqlite_fk_check_violations", 0))
    duration = time.monotonic() - t_start
    summary = {
        "ok": problems == 0,
        "tables": len(copied),
        "total_rows": total_rows,
        "problems": problems,
        "count_mismatches": len(report.get("count_mismatches", [])),
        "financial_mismatches": len(report.get("financial_mismatches", [])),
        "financial_columns_checked": report.get("financial_columns_checked", 0),
        "financial_detail": report.get("financial_mismatches", []),
        "tenant_mismatches": len(report.get("tenant_mismatches", [])),
        "tenant_tables_checked": report.get("tenant_tables_checked", 0),
        "fk_violations": len(report.get("fk_violations", [])),
        "fk_constraints_checked": report.get("fk_constraints_checked", 0),
        "alembic_head": report.get("alembic_head", manifest["alembic_head"]),
        "alembic_head_expected": report.get("alembic_head_expected", manifest["alembic_head"]),
        "truncated": truncated,
        "skipped_sqlite_only": only_sqlite,
        "empty_pg_only": only_pg,
        "duration_s": round(duration, 1),
        "manifest": manifest if args.rollback_manifest else None,
    }
    log(f"SUMMARY: tables={summary['tables']} rows={summary['total_rows']} "
        f"problems={problems} duration={duration:.1f}s")
    print("PARITY_SUMMARY_JSON: " + json.dumps(summary, ensure_ascii=False))
    return EXIT_OK if problems == 0 else EXIT_VERIFY_FAILED


if __name__ == "__main__":
    sys.exit(main())
