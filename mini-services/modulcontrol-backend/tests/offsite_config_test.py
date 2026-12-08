#!/usr/bin/env python3
"""MODULCONTROL — PERSISTENCE HARDENING R2 (Этап 2): тесты durable-offsite конфигурации.

Сценарии (ТЗ Этап 2):
  T1  .env присутствует (поле Settings задано не дефолтом) → env_file, путь уважается;
  T1b MC_BACKUP_OFFSITE_DIR в .env pydantic НЕ читает (только BACKUP_OFFSITE_DIR) →
      кодовый дефолт → durable-fallback компенсирует (задокументированный дефект R1);
  T2  .env отсутствует → durable-fallback на прошедший probe носитель;
  T3  явная системная переменная имеет приоритет над .env и durable;
  T4  постоянный mount недоступен (путь не создаётся) → local_fallback +
      DURABLE_OFFSITE_UNAVAILABLE, никакого durable-пути;
  T5  запись/повторное чтение не проходят (каталог read-only) → local_fallback +
      DURABLE_OFFSITE_UNAVAILABLE;
  T6  запасной fallback НЕ даёт ложного BACKUP_OK: copy_offsite с local_fallback
      резолюцией возвращает DURABLE_OFFSITE_UNAVAILABLE (копия локально выполнена);
  T7  probe read-back mismatch → отказ durable (подменённый probe).

Только изолированные фикстуры во временных каталогах; живые пути, живой backend
и production-значения не используются. Запуск:
    /home/z/.venv/bin/python3 tests/run_isolated.py tests/offsite_config_test.py
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import stat
import sys
import tempfile
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from storage_isolation import MARKER, require_isolated_storage  # noqa: E402 — ОБЯЗАТЕЛЬНО до app.*

# Если запущено через run_isolated.py — маркер уже выставлен harness'ом:
# используем ЕГО корень (не создаём второй, иначе пути инъекции вне корня).
PROOF = require_isolated_storage(root=os.environ.get(MARKER) or None,
                                 purpose="offsite_config_test")
TEST_ROOT = Path(PROOF["root"])

from app.core.config import Settings  # noqa: E402
from app.core.offsite import (  # noqa: E402
    LEGACY_CODE_DEFAULT,
    OffsiteResolution,
    STATUS_DURABLE_UNAVAILABLE,
    resolve_offsite_dir,
)

RESULTS: list[tuple[str, str, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, "PASS" if cond else "FAIL", detail))
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def make_settings(root: Path, **overrides):
    """Settings изолированного контура: durable/storage — только внутри корня."""
    base = dict(
        backup_offsite_dir=LEGACY_CODE_DEFAULT,      # «.env отсутствует/не задал»
        durable_offsite_dir=str(root / "durable"),   # durable внутри корня (не production!)
        storage_dir=str(root / "storage"),
        _env_file=None,                              # .env живого backend не читается
    )
    base.update(overrides)
    return Settings(**base)


def make_mini_db(path: Path) -> None:
    """Валидная копия для copy_offsite: обязательные таблицы + непустое ядро."""
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE organizations (id TEXT PRIMARY KEY, name TEXT);
        CREATE TABLE users (id TEXT PRIMARY KEY, email TEXT, organization_id TEXT);
        CREATE TABLE projects (id TEXT PRIMARY KEY, name TEXT, organization_id TEXT);
        CREATE TABLE quotes (id TEXT PRIMARY KEY, project_id TEXT, total REAL);
        CREATE TABLE contracts (id TEXT PRIMARY KEY, project_id TEXT, total REAL);
        CREATE TABLE purchase_orders (id TEXT PRIMARY KEY, number TEXT, status TEXT, total REAL, organization_id TEXT);
        CREATE TABLE purchase_order_items (id TEXT PRIMARY KEY, purchase_order_id TEXT, quantity REAL, unit_price REAL);
        CREATE TABLE costs (id TEXT PRIMARY KEY, category TEXT, amount REAL);
        CREATE TABLE revenues (id TEXT PRIMARY KEY, amount REAL);
        CREATE TABLE acts (id TEXT PRIMARY KEY, number TEXT, status TEXT);
        INSERT INTO organizations VALUES ('o1', 'Org');
        INSERT INTO users VALUES ('u1', 'a@b.c', 'o1');
        INSERT INTO projects VALUES ('p1', 'Proj', 'o1');
        INSERT INTO purchase_orders VALUES ('po1', 'PO-1', 'APPROVED', 1.0, 'o1');
    """)
    con.commit()
    con.close()


def main() -> int:
    root = TEST_ROOT

    # ---------------------------------------------------------------- T1: .env присутствует
    env_val = root / "env-offsite"
    s = make_settings(root, backup_offsite_dir=str(env_val))
    res = resolve_offsite_dir(s, environ={})
    check("T1 .env задан → source=env_file", res.source == "env_file", f"source={res.source}")
    check("T1 путь = значению .env", res.path == str(env_val), res.path)
    check("T1 durable_status отражает probe", res.durable_status in ("DURABLE_OK", STATUS_DURABLE_UNAVAILABLE),
          res.durable_status)

    # ------------------------------------------------- T1b: MC_-имя в .env не работает
    s = make_settings(root)  # backup_offsite_dir = кодовый дефолт («.env задал только MC_...»)
    res = resolve_offsite_dir(s, environ={})
    check("T1b MC_-имя в .env не читается → durable-fallback", res.source == "durable_fallback",
          f"source={res.source}, path={res.path}")
    check("T1b путь = durable-носителю", res.path == str(root / "durable"), res.path)

    # ------------------------------------------------------------ T2: .env отсутствует
    res = resolve_offsite_dir(make_settings(root), environ={})
    check("T2 без .env → durable_fallback", res.source == "durable_fallback", res.source)
    check("T2 durable_confirmed=True", res.durable_confirmed is True)

    # ------------------------------------------- T3: системная переменная — приоритет
    sys_val = root / "sys-offsite"
    res = resolve_offsite_dir(make_settings(root, backup_offsite_dir=str(env_val)),
                              environ={"MC_BACKUP_OFFSITE_DIR": str(sys_val)})
    check("T3 system_env перекрывает .env", res.source == "system_env", res.source)
    check("T3 путь = системной переменной", res.path == str(sys_val), res.path)
    res = resolve_offsite_dir(make_settings(root),
                              environ={"MODULCONTROL_BACKUP_OFFSITE_DIR": str(sys_val),
                                       "BACKUP_OFFSITE_DIR": str(root / "other")})
    check("T3 MODULCONTROL_-префикс старше голого BACKUP_OFFSITE_DIR",
          res.path == str(sys_val), res.path)

    # ------------------------------------------------- T4: durable mount недоступен
    bad_durable = "/nonexistent-mc-r2/deep/path"
    res = resolve_offsite_dir(make_settings(root, durable_offsite_dir=bad_durable), environ={})
    check("T4 недоступный durable → local_fallback", res.source == "local_fallback", res.source)
    check("T4 статус DURABLE_OFFSITE_UNAVAILABLE", res.durable_status == STATUS_DURABLE_UNAVAILABLE,
          res.durable_status)
    check("T4 probe_error зафиксирован", bool(res.probe_error), str(res.probe_error))
    check("T4 запасной путь внутри data/", res.path.endswith("offsite-local"), res.path)
    check("T4 durable_confirmed=False", res.durable_confirmed is False)

    # --------------------------------------- T5: запись/повторное чтение не проходят
    ro_dir = root / "durable-readonly"
    ro_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(ro_dir, stat.S_IRUSR | stat.S_IXUSR)  # r-x: запись запрещена
    try:
        res = resolve_offsite_dir(make_settings(root, durable_offsite_dir=str(ro_dir)), environ={})
        check("T5 read-only mount → local_fallback", res.source == "local_fallback", res.source)
        check("T5 статус DURABLE_OFFSITE_UNAVAILABLE", res.durable_status == STATUS_DURABLE_UNAVAILABLE,
              res.durable_status)
    finally:
        os.chmod(ro_dir, stat.S_IRWXU)
        shutil.rmtree(ro_dir, ignore_errors=True)

    # ----------------------------- T6: запасной fallback без ложного BACKUP_OK (copy_offsite)
    from app.services import maintenance_service  # noqa: E402 — после маркера изоляции

    backups_root = root / "backups-t6"
    backups_root.mkdir(parents=True, exist_ok=True)
    mini = backups_root / "modulcontrol-20261022-000000.db"
    make_mini_db(mini)
    local_res = OffsiteResolution(
        path=str(root / "offsite-local"), source="local_fallback",
        durable_path="/nonexistent-mc-r2/deep/path", durable_available=False,
        durable_status=STATUS_DURABLE_UNAVAILABLE, probe_error="T6 fixture",
        local_fallback_path=str(root / "offsite-local"))
    out = maintenance_service.copy_offsite(src_dir=backups_root, min_size=1024,
                                           min_free_mb=1, resolution=local_res)
    check("T6 local_fallback → статус НЕ BACKUP_OK",
          out.get("status") == STATUS_DURABLE_UNAVAILABLE, str(out.get("status")))
    check("T6 копия локально выполнена", Path(out.get("copied", "")).exists(), str(out.get("copied")))
    check("T6 резолюция в результате", out.get("offsite_resolution", {}).get("source") == "local_fallback")
    # контроль: годная резолюция сохраняет BACKUP_OK (durable-конфигурация не деградирована)
    ok_res = OffsiteResolution(
        path=str(root / "offsite-t6-ok"), source="durable_fallback",
        durable_path=str(root / "offsite-t6-ok"), durable_available=True,
        durable_status="DURABLE_OK", local_fallback_path=str(root / "offsite-local"))
    out2 = maintenance_service.copy_offsite(src_dir=backups_root, min_size=1024,
                                            min_free_mb=1, resolution=ok_res)
    check("T6 durable_fallback → BACKUP_OK сохранён", out2.get("status") == "BACKUP_OK",
          str(out2.get("status")))

    # --------------------------------------------------- T7: probe read-back mismatch
    def bad_probe(path):
        return False, "probe read-back mismatch (T7)"

    res = resolve_offsite_dir(make_settings(root), environ={}, probe=bad_probe)
    check("T7 mismatch probe → local_fallback", res.source == "local_fallback", res.source)
    check("T7 probe_error проброшен в результат", res.probe_error == "probe read-back mismatch (T7)",
          str(res.probe_error))

    # ---------------------------------------------------------------------------- итог
    failed = [r for r in RESULTS if r[1] == "FAIL"]
    print("=" * 72)
    print(f"ИТОГО offsite_config_test: {len(RESULTS) - len(failed)}/{len(RESULTS)} PASS, failed={len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
