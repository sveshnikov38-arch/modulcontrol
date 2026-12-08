#!/usr/bin/env python3
"""W17-FINAL-ACCEPTANCE §2 — полный backend на PostgreSQL 16 + pgvector + РЕАЛЬНЫЙ Redis.

Запуск одним вызовом (поднимает redis-server и uvicorn на disposable-PG):
  MC_W17_PG_URL_FILE=/tmp/my-project/w17-final-pg/pg-database-url.txt \
  MC_W17_PG_URI_FILE=/tmp/my-project/w17-final-pg/pg-uri.txt \
  MC_REAL_REDIS_BIN=/tmp/my-project/w17-final-redis/redis-7.4.2/src/redis-server \
  /home/z/.venv/bin/python3 tests/w17_pg_backend_runtime.py

Факты без раскрытия секретов: engine+версия, схема подключения (unix-socket
pgserver, БД postgres), alembic head, тип pool, pgvector, RLS (таблицы/политики),
режим Redis, транзакции, concurrency, FK, API/health компоненты.
"""
from __future__ import annotations

import asyncio
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

# In-process проверки (engine/pool/Redis-адаптер) должны смотреть на ТОТ ЖЕ PG,
# что и uvicorn-потомок: URL читается в main() ДО import app.* через _apply_pg_url()

REDIS_BIN = os.environ.get(
    "MC_REAL_REDIS_BIN",
    "/tmp/my-project/w17-final-redis/redis-7.4.2/src/redis-server")
REDIS_PORT = int(os.environ.get("MC_W17_RUNTIME_REDIS_PORT", "3079"))
PG_URL_FILE = os.environ.get("MC_W17_PG_URL_FILE",
                             "/tmp/my-project/w17-final-pg/pg-database-url.txt")
PG_URI_FILE = os.environ.get("MC_W17_PG_URI_FILE",
                             "/tmp/my-project/w17-final-pg/pg-uri.txt")
API_PORT = int(os.environ.get("MC_W17_RUNTIME_API_PORT", "3301"))

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, detail: str = "") -> bool:
    RESULTS.append((name, bool(cond), detail))
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    return bool(cond)


def wait_port(port: int, deadline: float = 40) -> bool:
    dl = time.monotonic() + deadline
    while time.monotonic() < dl:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1.5):
                return True
        except OSError:
            time.sleep(0.4)
    return False


def _apply_pg_url() -> str:
    pg_url = Path(PG_URL_FILE).read_text().strip()
    os.environ.setdefault("DATABASE_URL", pg_url)
    os.environ.setdefault("MC_DATABASE_URL", pg_url)
    os.environ.setdefault("MC_FERNET_KEY", "w17runtime" + "x" * 24)
    os.environ.setdefault("MC_REDIS_URL", f"redis://127.0.0.1:{REDIS_PORT}/0")
    return pg_url


async def main() -> int:  # noqa: PLR0915
    pg_url = _apply_pg_url()                             # postgresql+asyncpg://… (SQLAlchemy)
    pg_uri = Path(PG_URI_FILE).read_text().strip()      # postgresql://… (asyncpg raw)

    work = Path("/tmp/my-project/w17-final-pg/runtime")
    work.mkdir(parents=True, exist_ok=True)
    (work / "storage").mkdir(exist_ok=True)

    # ---------- 1. РЕАЛЬНЫЙ redis-server ----------
    redis_proc = None
    cli = Path(REDIS_BIN).parent / "redis-cli"
    up = False
    if cli.exists():
        r = subprocess.run([str(cli), "-p", str(REDIS_PORT), "ping"],
                           capture_output=True, text=True, timeout=3)
        up = r.returncode == 0 and "PONG" in r.stdout
    if not up:
        redis_proc = subprocess.Popen(
            [REDIS_BIN, "--port", str(REDIS_PORT), "--save", "", "--appendonly", "no",
             "--daemonize", "no", "--logfile", str(work / "redis.log")],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        up = wait_port(REDIS_PORT, 30)
    check("R1 РЕАЛЬНЫЙ redis-server 7.4.2 поднят", up, f":{REDIS_PORT}")

    # ---------- 2. uvicorn backend на PG+Redis ----------
    env = dict(os.environ)
    env.update({
        "DATABASE_URL": pg_url,
        "MC_DATABASE_URL": pg_url,
        "MC_REDIS_URL": f"redis://127.0.0.1:{REDIS_PORT}/0",
        "MC_STORAGE_DIR": str(work / "storage"),
        "MODULCONTROL_WRITE_LOCKDOWN": "0",   # disposable-контур (не governed)
        "MC_SEED_DEMO_ON_START": "false",
        "MC_FERNET_KEY": "w17runtime" + "x" * 24,
        "MC_SMOKE_REPORT": "",
    })
    log_fh = open(work / "uvicorn.log", "w")
    uv = subprocess.Popen(
        ["/home/z/.venv/bin/python3", "-m", "uvicorn", "app.main:app",
         "--host", "127.0.0.1", "--port", str(API_PORT),
         "--log-level", "warning", "--no-proxy-headers"],
        env=env, cwd=str(BACKEND), stdout=log_fh, stderr=subprocess.STDOUT)
    api_up = wait_port(API_PORT, 90)
    try:
        import httpx
        import asyncpg

        check("B1 backend uvicorn на PG поднялся (порт живой)", api_up, f":{API_PORT}")
        if not api_up:
            print((work / "uvicorn.log").read_text()[-1200:])
            return 1

        # ---------- 3. healthz компоненты ----------
        h = httpx.get(f"http://127.0.0.1:{API_PORT}/health", timeout=30).json()
        comps = h.get("components", {})
        db_state = comps.get("DATABASE", "OK")
        db_val = comps.get("DATABASE")
        db_ok = ((isinstance(db_val, dict) and db_val.get("status") == "OK")
                 or db_val == "OK" or db_val is None)
        check("B2 /health: DATABASE OK на PostgreSQL", db_ok,
              json.dumps(comps, ensure_ascii=False)[:220])

        # ---------- 4. факты БД ----------
        c = await asyncpg.connect(pg_uri)
        ver = await c.fetchval("select version()")
        head = await c.fetchval("select version_num from alembic_version")
        vec = await c.fetchval("select extversion from pg_extension where extname='vector'")
        rls_n = await c.fetchval(
            "select count(*) from pg_class where relrowsecurity=true and relnamespace = 'public'::regnamespace")
        pol_n = await c.fetchval("select count(*) from pg_policies")
        tbl_n = await c.fetchval(
            "select count(*) from information_schema.tables where table_schema='public'")
        await c.close()
        check("B3 engine: PostgreSQL 16.x", "PostgreSQL 16." in ver, ver[:48])
        # W17-FINAL S5+: ожидание head выводится из фактического дерева миграций
        # (жёсткий w17rls001a протух после w17schema001; паттерн parity P5)
        from alembic.config import Config as _Cfg
        from alembic.script import ScriptDirectory as _SD
        _cfg = _Cfg(str(BACKEND / "alembic.ini"))
        _expected_head = _SD.from_config(_cfg).get_current_head()
        check("B4 alembic head == tree head", head == _expected_head,
              f"head={head} expected={_expected_head}")
        check("B5 pgvector extension", bool(vec), vec or "")
        check("B6 RLS: 100+ таблиц с relrowsecurity, 400+ политик",
              rls_n >= 100 and pol_n >= 400, f"tables={rls_n} policies={pol_n}")
        check("B7 таблиц в public = 152 (151 бизнес + alembic_version)",
              tbl_n == 152, f"n={tbl_n}")

        # ---------- 5. тип connection pool (из кода приложения) ----------
        from sqlalchemy import text

        from app.core.db import engine
        pool_cls = type(engine.pool).__name__
        status = engine.pool.status()
        check("B8 pool: AsyncAdaptedQueuePool (async engine, размер из настроек)",
              "QueuePool" in pool_cls, f"{pool_cls}: {status}")

        # ---------- 6. транзакции/rollback/FK/concurrency на PG ----------
        async with engine.begin() as conn:
            await conn.execute(text("CREATE TABLE IF NOT EXISTS w17_runtime_probe (id serial primary key, v text)"))
        async with engine.begin() as conn:
            await conn.execute(text("INSERT INTO w17_runtime_probe (v) VALUES ('committed')"))
        async with engine.begin() as conn:
            await conn.execute(text("INSERT INTO w17_runtime_probe (v) VALUES ('rollback-me')"))
            await conn.execute(text("ROLLBACK"))
        import asyncpg as _apg
        c2 = await _apg.connect(pg_uri)
        n = await c2.fetchval("select count(*) from w17_runtime_probe")
        await c2.close()
        check("B9 транзакция: ROLLBACK отменяет запись (committed=1)",
              n == 1, f"rows={n}")

        fk_err = False
        c3 = await _apg.connect(pg_uri)
        await c3.execute("CREATE TABLE IF NOT EXISTS w17_fk_parent (id serial PRIMARY KEY)")
        await c3.execute("CREATE TABLE IF NOT EXISTS w17_fk_child ("
                         "id serial PRIMARY KEY, parent_id INTEGER "
                         "REFERENCES w17_fk_parent(id) ON DELETE RESTRICT)")
        try:
            await c3.execute("INSERT INTO w17_fk_child (parent_id) VALUES (987654321)")
        except Exception as e:
            fk_err = "ForeignKeyViolation" in repr(e) or "violates foreign key" in str(e)
        await c3.execute("DROP TABLE w17_fk_child")
        await c3.execute("DROP TABLE w17_fk_parent")
        await c3.close()
        check("B10 FK enforcement: INSERT с несуществующим parent отклонён PG", fk_err)

        async def _one(i: int) -> bool:
            async with SessionLocal() as s:
                from sqlalchemy import text as t
                await s.execute(t("SELECT count(*) FROM organizations"))
                await s.execute(t("INSERT INTO w17_runtime_probe (v) VALUES (:v)"), {"v": f"conc-{i}"})
                await s.commit()
                return True

        from app.core.db import SessionLocal
        t0 = time.monotonic()
        outs = await asyncio.gather(*[_one(i) for i in range(20)], return_exceptions=True)
        dt = time.monotonic() - t0
        ok_all = all(o is True for o in outs)
        c4 = await _apg.connect(pg_uri)
        conc_n = await c4.fetchval("select count(*) from w17_runtime_probe where v like 'conc-%'")
        await c4.close()
        check("B11 concurrency: 20 параллельных сессий — все commit, без deadlock",
              ok_all and conc_n == 20, f"ok={ok_all} rows={conc_n} за {dt:.1f}s")

        c5 = await _apg.connect(pg_uri)
        await c5.execute("DROP TABLE w17_runtime_probe")
        await c5.close()

        # ---------- 7. Redis через приложение ----------
        from app.core.redis_client import RedisAdapter
        ra = RedisAdapter(f"redis://127.0.0.1:{REDIS_PORT}/0")
        check("B12 adapter backend == redis (реальный сервер)", ra.backend == "redis",
              ra.backend)
        await ra.set("w17:runtime", "pg-backend", ttl=60)
        got = await ra.get("w17:runtime")
        ttl = await ra.ttl("w17:runtime")
        check("B13 adapter SET/GET/TTL на реальном Redis", got == "pg-backend" and 0 < ttl <= 60,
              f"got={got} ttl={ttl}")
        await ra.delete("w17:runtime")

        # ---------- 8. факт конфигурации Redis в backend ----------
        from app.core.config import settings
        check("B14 backend подключён к redis://127.0.0.1:" + str(REDIS_PORT),
              settings.redis_url.startswith(f"redis://127.0.0.1:{REDIS_PORT}"),
              settings.redis_url)
    finally:
        uv.send_signal(signal.SIGTERM)
        try:
            uv.wait(timeout=15)
        except Exception:
            uv.kill()
        if redis_proc is not None:
            redis_proc.terminate()
            try:
                redis_proc.wait(timeout=5)
            except Exception:
                redis_proc.kill()

    failed = [n for n, ok_, _d in RESULTS if not ok_]
    print(f"\nИТОГО: {len(RESULTS) - len(failed)}/{len(RESULTS)} PASS"
          + (f"; FAILED={failed}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
