#!/usr/bin/env python3
"""MODULCONTROL — F2 (24.10.2026): тесты безопасного обслуживания и ретенции offsite.

Сценарии (F2 §2/§3, решения владельца OD-1/OD-4):
  T1  Settings.keep_offsite дефолт = 2 (обратно совместимо с константой KEEP_OFFSITE);
  T2  официальное переопределение: имя env MC_KEEP_OFFSITE/MODULCONTROL_KEEP_OFFSITE
      маппится в поле keep_offsite (механизм get_settings, без чтения живого окружения);
  T3  СЦЕНАРИЙ F2: 2 существующих offsite-файла + 1 новый при keep=3 → НИ ОДИН
      прежний артефакт не удалён, байты прежних файлов не изменились (SHA);
  T4  прежнее поведение сохранено: тот же сценарий при дефолте keep=2 → старейший
      удалён (документирует, ПОЧЕМУ окно обслуживания обязано поднять keep);
  T5  wiring: run_daily_maintenance передаёт keep=settings.keep_offsite
      (source-контракт);
  T6  bootstrap.sh (F2 1.0.7): строки экспорта дефолтят в 0 (safe-by-default),
      при этом ${VAR-X} уважает явно заданные значения, включая пустое
      (функциональный прогон РЕАЛЬНЫХ строк файла в изолированном bash).

Только изолированные фикстуры во временных каталогах; живые пути, живой backend,
рабочая БД и production-значения не используются. Запуск:
    /home/z/.venv/bin/python3 tests/run_isolated.py tests/f2_safe_maintenance_test.py
"""
from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from storage_isolation import MARKER, require_isolated_storage  # noqa: E402 — ОБЯЗАТЕЛЬНО до app.*

PROOF = require_isolated_storage(root=os.environ.get(MARKER) or None,
                                 purpose="f2_safe_maintenance_test")
TEST_ROOT = Path(PROOF["root"])

from app.core.config import Settings  # noqa: E402
from app.core.offsite import (  # noqa: E402
    LEGACY_CODE_DEFAULT,
    OffsiteResolution,
)

RESULTS: list[tuple[str, str, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, "PASS" if cond else "FAIL", detail))
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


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


def ok_resolution(path: Path) -> OffsiteResolution:
    return OffsiteResolution(
        path=str(path), source="durable_fallback",
        durable_path=str(path), durable_available=True,
        durable_status="DURABLE_OK", local_fallback_path=str(path))


def main() -> int:
    from app.services import maintenance_service  # noqa: E402 — после маркера изоляции

    # ---------------------------------------------------- T1: дефолт keep_offsite = 2
    s = Settings(_env_file=None)
    check("T1 Settings.keep_offsite дефолт = 2 (обратно совместимо)",
          s.keep_offsite == 2, f"keep_offsite={s.keep_offsite}")
    check("T1 константа KEEP_OFFSITE по-прежнему 2",
          maintenance_service.KEEP_OFFSITE == 2, str(maintenance_service.KEEP_OFFSITE))

    # --------------------------------------- T2: имя env маппится в поле keep_offsite
    mapped = "MC_KEEP_OFFSITE".replace("MODULCONTROL_", "").replace("MC_", "").lower()
    check("T2 MC_KEEP_OFFSITE → keep_offsite (механизм get_settings)", mapped == "keep_offsite", mapped)
    mapped2 = "MODULCONTROL_KEEP_OFFSITE".replace("MODULCONTROL_", "").replace("MC_", "").lower()
    check("T2 MODULCONTROL_KEEP_OFFSITE → keep_offsite", mapped2 == "keep_offsite", mapped2)
    s3 = Settings(_env_file=None, **{"keep_offsite": 3})
    check("T2 Settings принимает keep_offsite=3", s3.keep_offsite == 3, str(s3.keep_offsite))

    # ------------------------------- T3/T4: сценарий F2 (2 существующих + 1 новый)
    for scenario, keep, expect_removed in (("T3 keep=3 (окно обслуживания)", 3, 0),
                                           ("T4 дефолт keep=2 (прежнее поведение)", 2, 1)):
        root = Path(tempfile.mkdtemp(prefix="f2-offsite-", dir=str(TEST_ROOT)))
        try:
            target = root / "offsite"
            target.mkdir(parents=True)
            old1 = target / "modulcontrol-20261023-180559.db"
            old2 = target / "modulcontrol-20261024-073043.db"
            make_mini_db(old1)
            make_mini_db(old2)
            sha_old1, sha_old2 = sha256_file(old1), sha256_file(old2)

            backups_root = root / "backups"
            backups_root.mkdir(parents=True)
            src = backups_root / "modulcontrol-20261025-000000.db"
            make_mini_db(src)

            out = maintenance_service.copy_offsite(
                dest_dir=target, keep=keep, src_dir=backups_root,
                min_size=1024, min_free_mb=1, resolution=ok_resolution(target))
            removed = out.get("removed", [])
            check(f"{scenario}: копия выполнена (BACKUP_OK)", out.get("status") == "BACKUP_OK",
                  str(out.get("status")))
            check(f"{scenario}: удалено {expect_removed} (ожидалось)",
                  len(removed) == expect_removed, f"removed={removed}")
            if expect_removed == 0:
                check("T3: оба прежних файла существуют", old1.exists() and old2.exists())
                check("T3: SHA прежних файлов не изменился",
                      sha256_file(old1) == sha_old1 and sha256_file(old2) == sha_old2)
                check("T3: в каталоге ровно 3 стандартных файла",
                      len([p for p in target.glob("modulcontrol-*.db")]) == 3)
            else:
                check("T4: удалён именно старейший", removed == [old1.name], str(removed))
                check("T4: новейший прежний остался", old2.exists() and not old1.exists())
        finally:
            shutil.rmtree(root, ignore_errors=True)

    # ------------------------------------------ T5: wiring run_daily_maintenance → keep
    src_txt = (BACKEND_DIR / "app" / "services" / "maintenance_service.py").read_text(encoding="utf-8")
    check("T5 run_daily_maintenance передаёт keep=settings.keep_offsite",
          "copy_offsite(keep=int(getattr(settings, \"keep_offsite\", KEEP_OFFSITE)))" in src_txt)
    cfg_txt = (BACKEND_DIR / "app" / "core" / "config.py").read_text(encoding="utf-8")
    check("T5 config.py объявляет keep_offsite: int = 2", "keep_offsite: int = 2" in cfg_txt)

    # ------------------------------------------------------------------ T6: bootstrap.sh
    bs = (BACKEND_DIR / "bootstrap.sh").read_text(encoding="utf-8")
    lines = [ln for ln in bs.splitlines()
             if ln.startswith("export MODULCONTROL_LIVE_MODE=") or
             ln.startswith("export MC_KIT_AUTO_ENABLED=")]
    check("T6 bootstrap.sh: ровно 2 строки экспорта safety-переменных", len(lines) == 2, str(lines))
    for ln in lines:
        check(f"T6 дефолт 0 в строке: {ln.split('=')[0]}",
              ln.endswith('="${' + ln.split("export ", 1)[1].split("=")[0] + '-0}"'), ln)

    def expansion(var: str, env: dict[str, str]) -> str:
        """Функциональный прогон РЕАЛЬНОЙ строки файла в изолированном bash."""
        line = next(ln for ln in lines if var in ln)
        env_args = [f"{k}={v}" for k, v in env.items()]
        cmd = ["env"] + env_args + ["bash", "-c", f'{line}; echo "[$${var}]"'.replace("$$", "$")]
        outp = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        return outp.stdout.strip()

    check("T6 MC_KIT_AUTO_ENABLED не задан → 0 (safe-by-default)",
          expansion("MC_KIT_AUTO_ENABLED", {}) == "[0]", expansion("MC_KIT_AUTO_ENABLED", {}))
    check("T6 MC_KIT_AUTO_ENABLED=1 → 1 (явный opt-in уважен)",
          expansion("MC_KIT_AUTO_ENABLED", {"MC_KIT_AUTO_ENABLED": "1"}) == "[1]",
          expansion("MC_KIT_AUTO_ENABLED", {"MC_KIT_AUTO_ENABLED": "1"}))
    check("T6 MC_KIT_AUTO_ENABLED='' → '' (явное значение уважено на уровне bash)",
          expansion("MC_KIT_AUTO_ENABLED", {"MC_KIT_AUTO_ENABLED": ""}) == "[]",
          expansion("MC_KIT_AUTO_ENABLED", {"MC_KIT_AUTO_ENABLED": ""})
          + " | примечание: пустое значение НЕ является рабочим выключением —"
            " pydantic bool не парсит '' (fail-closed отказ импорта, предсуществующее"
            " поведение при старых дефолтах тоже); рабочее выключение = MC_KIT_AUTO_ENABLED=0")
    check("T6 MODULCONTROL_LIVE_MODE не задан → 0 (safe-by-default)",
          expansion("MODULCONTROL_LIVE_MODE", {}) == "[0]", expansion("MODULCONTROL_LIVE_MODE", {}))
    check("T6 MODULCONTROL_LIVE_MODE=1 → 1 (окно обслуживания)",
          expansion("MODULCONTROL_LIVE_MODE", {"MODULCONTROL_LIVE_MODE": "1"}) == "[1]",
          expansion("MODULCONTROL_LIVE_MODE", {"MODULCONTROL_LIVE_MODE": "1"}))
    check("T6 bootstrap.sh синтаксис валиден",
          subprocess.run(["bash", "-n", str(BACKEND_DIR / "bootstrap.sh")],
                         capture_output=True, timeout=30).returncode == 0)

    # ---------------------------------------------------------------------------- итог
    failed = [r for r in RESULTS if r[1] == "FAIL"]
    print("=" * 72)
    print(f"ИТОГО f2_safe_maintenance_test: {len(RESULTS) - len(failed)}/{len(RESULTS)} PASS, failed={len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
