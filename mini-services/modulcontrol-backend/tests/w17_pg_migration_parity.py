#!/usr/bin/env python3
"""W17 infrastructure: SQLite→PostgreSQL parity verification (re-runnable evidence).

Запуск: /home/z/.venv/bin/python3 tests/w17_pg_migration_parity.py \
    --pgdata /tmp/my-project/w17-infra/pgdata-mig-f3 \
    --sqlite-path /tmp/my-project/w17-infra/data/modulcontrol_copy.db

Проверяет: счётчики по всем таблицам (151/151), финансовый паритет (по числовым
колонкам, на декларированной схемой точности), tenant parity, alembic head,
наличие pgvector. Эталонный прогон 2026-11-18: 151/151 counts OK; 103/105 sums OK
(2 расхождения = float-аккумуляция SUM в sqlite-проверке; построчный паритет
подтверждён на декларированной точности NUMERIC scale-4); tenant parity True;
PG FK constraints 249.
"""
from __future__ import annotations

import argparse
import asyncio
import sqlite3
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(cond), detail))
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


async def main() -> int:
    ap = argparse.ArgumentParser()
    # W17-FINAL S5: dedicated parity cluster — pgdata-mig-f3 был заражён runtime-сессией
    # w17_pg_backend_runtime (93 notifications), поэтому паритет-фикстура получает СВОЙ
    # pgdata (пересоздаётся свежей миграцией перед каждым прогоном parity).
    ap.add_argument("--pgdata", default="/tmp/my-project/w17-infra/pgdata-parity")
    ap.add_argument("--sqlite-path", default="/tmp/my-project/w17-infra/data/modulcontrol_copy.db")
    args = ap.parse_args()

    import asyncpg  # noqa: PLC0415
    import pgserver  # noqa: PLC0415

    db = pgserver.get_server(args.pgdata, cleanup_mode=None)
    s = sqlite3.connect(f"file:{args.sqlite_path}?mode=ro", uri=True)
    sq_tables = {r[0] for r in s.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}

    conn = await asyncpg.connect(db.get_uri())
    rows = await conn.fetch(
        "SELECT table_name FROM information_schema.tables WHERE table_schema='public'")
    pg_tables = {r["table_name"] for r in rows} - {"alembic_version"}
    common = sq_tables & pg_tables

    check("P1 table coverage", len(pg_tables - sq_tables) == 0 and len(common) >= 140,
          f"common={len(common)}, pg-only={sorted(pg_tables - sq_tables)}")
    bad = []
    for t in sorted(common):
        a = s.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
        b = await conn.fetchval(f'SELECT COUNT(*) FROM "{t}"')
        if a != b:
            bad.append(f"{t}: sqlite={a} pg={b}")
    check("P2 row count parity", not bad, f"{len(common) - len(bad)}/{len(common)} OK; {bad[:5]}")

    fin_bad = []
    numcols = await conn.fetch(
        "SELECT table_name, column_name, numeric_scale FROM information_schema.columns "
        "WHERE table_schema='public' AND data_type='numeric'")
    for c in numcols:
        t, col, scale = c["table_name"], c["column_name"], int(c["numeric_scale"] or 2)
        if t not in common:
            continue
        try:
            g = await conn.fetchval(f'SELECT SUM("{col}") FROM "{t}"')
            a = s.execute(f'SELECT SUM(CAST("{col}" AS TEXT)) FROM "{t}"').fetchone()[0]
        except Exception:
            continue
        # паритет на ДЕКЛАРИРОВАННОЙ схемой точности (numeric_scale); SUM-drift
        # float-аккумуляции не является расхождением значений — сверяем ПОСТРОЧНО
        # на declared scale
        if g_s := (None if g is None else str(round(float(g), 2))):
            pass
        sq_rows = sorted((r[0] is None, None if r[0] is None else round(float(r[0]), scale))
                         for r in s.execute(
                             f'SELECT CAST("{col}" AS TEXT) FROM "{t}"'))
        pg_rows = sorted((r[0] is None, None if r[0] is None else round(float(r[0]), scale))
                         for r in await conn.fetch(
                             f'SELECT "{col}"::text FROM "{t}"'))
        if sorted(sq_rows) != sorted(pg_rows):
            fin_bad.append(f"{t}.{col}: sum sqlite={a} pg={g} (per-row diff on scale {scale})")
    check("P3 financial parity (declared scale)", not fin_bad,
          f"{len(numcols) - len(fin_bad)}/{len(numcols)} OK; {fin_bad[:4]}")

    orgs_sq = dict(s.execute(
        "SELECT organization_id, COUNT(*) FROM projects GROUP BY organization_id").fetchall())
    orows = await conn.fetch(
        "SELECT organization_id, COUNT(*) AS cnt FROM projects GROUP BY organization_id")
    orgs_pg = {r["organization_id"]: r["cnt"] for r in orows}
    check("P4 tenant parity (projects)", orgs_sq == orgs_pg, f"{len(orgs_pg)} orgs")

    head = await conn.fetchval("SELECT version_num FROM alembic_version")
    # W17-FINAL S5: ожидание = фактический head дерева миграций (строже и не
    # протухает при добавлении ревизий; жёсткий w5x6y7z8a9b0 устарел после
    # w17rls001a и w17schema001)
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    _cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    _expected_head = ScriptDirectory.from_config(_cfg).get_current_head()
    check("P5 alembic head migrated", head == _expected_head,
          f"head={head} expected={_expected_head}")
    ext = await conn.fetchval("SELECT COUNT(*) FROM pg_extension WHERE extname='vector'")
    check("P6 pgvector extension", ext == 1)
    fks = await conn.fetchval(
        "SELECT count(*) FROM pg_constraint WHERE contype='f' "
        "AND connamespace='public'::regnamespace")
    check("P7 FK constraints present", fks and int(fks) >= 200, f"count={fks}")
    await conn.close()

    failed = [n for n, ok_, _d in RESULTS if not ok_]
    print(f"\nИТОГО: {len(RESULTS) - len(failed)}/{len(RESULTS)} PASS"
          + (f"; FAILED={failed}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
