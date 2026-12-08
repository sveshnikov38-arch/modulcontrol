#!/usr/bin/env python3
"""W1-1 / GAP-066 — тест миграционного следа Alembic (apply-from-zero + обратимость).

Проверяет (все — на изолированных временных БД, живая БД не используется):
1. пустая БД → `alembic upgrade head` → таблицы = моделям, autogenerate-diff пуст;
2. обратимость консолидационной ревизии: downgrade -1 → upgrade head → diff пуст;
3. путь приложения (create_all + run_migrations) на свежей БД эквивалентен моделям;
4. штампованная копия app-пути распознаётся как head;
5. down-скрипт консолидационной ревизии существует и структурен (не заглушка).

Изоляция env: платформа экспортирует DATABASE_URL=file:... (не-SQLAlchemy URL),
поэтому тест ПЕРЕОПРЕДЕЛЯЕТ DATABASE_URL/MC_DATABASE_URL до импорта app.* и
удаляет MODULCONTROL_LIVE_MODE (G-1: live-разрешение не проникает в тест).

Запуск (изолированно): /home/z/.venv/bin/python3 tests/run_isolated.py tests/migrations_apply_from_zero.py
"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    mark = "PASS" if cond else "FAIL"
    print(f"[{mark}] {name}" + (f" — {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


# --- Изоляция env ДО импорта app.* (platform DATABASE_URL непригоден для SQLAlchemy) ---
_TMP = tempfile.mkdtemp(prefix="mc-w11-")
_APP_DB = os.path.join(_TMP, "app_path.db")
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_APP_DB}"
os.environ["MC_DATABASE_URL"] = os.environ["DATABASE_URL"]
os.environ.pop("MODULCONTROL_LIVE_MODE", None)


def _alembic_env(db_path: str) -> dict:
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path}"
    env["MC_DATABASE_URL"] = env["DATABASE_URL"]
    env.pop("MODULCONTROL_LIVE_MODE", None)
    return env


def _run_alembic(args: list[str], db_path: str) -> int:
    import subprocess
    proc = subprocess.run(
        ["/home/z/.venv/bin/alembic", *args], cwd=str(BACKEND), env=_alembic_env(db_path),
        capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        print("  alembic stdout:", proc.stdout[-1500:])
        print("  alembic stderr:", proc.stderr[-1500:])
    return proc.returncode


def _model_diff(db_path: str) -> list:
    """Alembic autogenerate-diff «модели ↔ БД» (синхронно, без записи ревизий)."""
    from alembic.autogenerate import compare_metadata
    from alembic.runtime.migration import MigrationContext
    from sqlalchemy import create_engine

    from app.core.db import Base
    import app.models  # noqa: F401 — регистрация всех моделей

    engine = create_engine(f"sqlite:///{db_path}")
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        diff = compare_metadata(ctx, Base.metadata)
    engine.dispose()
    return list(diff)


def _script_head() -> str:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "migrations"))
    sd = ScriptDirectory.from_config(cfg)
    return sd.get_current_head()


def _script_prev_of(rev: str) -> str:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "migrations"))
    sd = ScriptDirectory.from_config(cfg)
    rev_obj = sd.get_revision(rev)
    down = rev_obj.down_revision
    return down[0] if isinstance(down, tuple) else down


def _tables(db_path: str) -> set[str]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return {r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name != 'alembic_version'")}
    finally:
        con.close()


def main() -> int:
    from app.core.db import Base
    import app.models  # noqa: F401

    model_tables = set(Base.metadata.tables.keys())

    # --- 1. apply-from-zero ---
    db0 = os.path.join(_TMP, "from_zero.db")
    open(db0, "w").close()
    rc = _run_alembic(["upgrade", "head"], db0)
    check("upgrade head из пустой БД", rc == 0)
    if rc == 0:
        check("таблицы = моделям", _tables(db0) == model_tables,
              f"delta={sorted(_tables(db0) ^ model_tables)}")
        diff0 = _model_diff(db0)
        check("autogenerate-diff пуст (модели ↔ from-zero)", not diff0, str(diff0[:5]))

        # --- 2. обратимость: downgrade -1 → upgrade head ---
        head_rev = _script_head()
        prev_rev = _script_prev_of(head_rev)
        rc1 = _run_alembic(["downgrade", "-1"], db0)
        revs_after = sqlite3.connect(db0).execute("SELECT version_num FROM alembic_version").fetchall()
        check(f"downgrade -1 от {head_rev} к {prev_rev}", rc1 == 0 and revs_after == [(prev_rev,)], str(revs_after))
        rc2 = _run_alembic(["upgrade", "head"], db0)
        diff2 = _model_diff(db0)
        check("повторный upgrade head → diff пуст", rc2 == 0 and not diff2, str(diff2[:5]))

    # --- 3. путь приложения (create_all + run_migrations) ↔ модели ---
    # движок уже настроен на _APP_DB (env задан до импорта app.*)

    async def _create_app_db() -> None:
        from app.core.db import init_db, engine
        await init_db()
        await engine.dispose()

    import asyncio
    asyncio.run(_create_app_db())
    diff_app = _model_diff(_APP_DB)
    structural = [d for d in diff_app if str(d[0]) != "modify_type"]
    check("путь приложения эквивалентен моделям", not structural, str(structural[:5]))

    # --- 4. stamp app-пути → head ---
    rc3 = _run_alembic(["stamp", "head"], _APP_DB)
    cur = sqlite3.connect(_APP_DB).execute("SELECT version_num FROM alembic_version").fetchall()
    check("stamp head на существующей БД", rc3 == 0 and cur == [(_script_head(),)], f"{cur} vs {_script_head()}")

    # --- 5. down-скрипты структурны (каждая ревизия имеет downgrade с op-командами) ---
    head_dir = BACKEND / "migrations" / "versions"
    rev_file = next(iter(head_dir.glob("*consolidate*")))
    src = rev_file.read_text(encoding="utf-8")
    has_down = "def downgrade()" in src and ("drop_column" in src or "drop_table" in src or "drop_index" in src)
    check("down-скрипт консолидации структурен", has_down)

    print()
    if FAILS:
        print(f"ИТОГО: FAIL ({len(FAILS)}): {FAILS}")
        return 1
    print("ИТОГО: PASS — миграционный след воспроизводим и обратим (W1-1/GAP-066)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
