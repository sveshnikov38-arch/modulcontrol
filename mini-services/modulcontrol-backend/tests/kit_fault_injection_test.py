#!/usr/bin/env python3
"""MODULCONTROL — PERSISTENCE HARDENING R2 (Этап 5): fault-injection recovery-kit/auto-kit.

Дополнительные к R1-тестам сценарии (ТЗ §7):
  F1  отказ SQLite Backup API (fault db_backup) → BACKUP_FAILED, kit не создан,
      temp удалён, никакого ложного OK (сценарий 4);
  F2  отказ упаковки storage через auto-kit (fault storage_tar) → KIT_FAILED (сценарий 5);
  F3  обрыв записи на publish (fault publish) → KIT_FAILED; ПОВТОРНЫЙ запуск →
      успешный kit, осиротевший .kit-tmp-* удалён (сценарий 11);
  F4  восстановление полного auto-kit в НОВЫЙ пустой каталог → RESTORE_OK (сценарий 12);
  F5  restore с неполным MANIFEST (обрезанный JSON) → отказ (сценарий 10);
  F6  restore с отсутствующим файлом из SHA256SUMS → отказ (доп.);
  F7  несовпадение SHA-256 в опубликованном kit → restore отказывает (сценарий 8,
      повтор R1 на R2-артефакте);
  F8  fault-состояние сбрасывается: после неудачных инъекций обычный запуск OK.

Только изолированные фикстуры; живые пути/:3010/production-БД не используются.
Запуск:
    /home/z/.venv/bin/python3 tests/run_isolated.py tests/kit_fault_injection_test.py
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from storage_isolation import MARKER, require_isolated_storage  # noqa: E402

PROOF = require_isolated_storage(root=os.environ.get(MARKER) or None,
                                 purpose="kit_fault_injection_test")
TEST_ROOT = Path(PROOF["root"])

from app.services import kit_scheduler  # noqa: E402
from app.services.kit_scheduler import STATUS_KIT_FAILED, STATUS_KIT_OK, run_auto_kit_once  # noqa: E402

RESULTS: list[tuple[str, str, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, "PASS" if cond else "FAIL", detail))
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def make_fixture(base: Path) -> tuple[Path, Path, Path]:
    """Изолированная фикстура (идемпотентная): git-репо + БД + storage."""
    repo = base / "repo"
    db = base / "data.db"
    storage = base / "storage"
    if (repo / ".git").exists() and db.exists() and storage.exists():
        return repo, db, storage
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "app.py").write_text("print('mc-r2-fault')\n")
    subprocess.run(["git", "-C", str(repo), "init", "--quiet"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "r2", "--quiet"],
                   check=True, capture_output=True, env=GIT_ENV)
    con = sqlite3.connect(db)
    con.executescript("""
        CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL);
        INSERT INTO alembic_version VALUES ('c9d0e1f2a3b4');
        CREATE TABLE document_versions (id TEXT PRIMARY KEY, document_id TEXT, storage_key TEXT);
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
        INSERT INTO document_versions VALUES ('v1', 'd1', 'org-1/doc-1/v1.txt');
    """)
    con.commit()
    con.close()
    (storage / "org-1" / "doc-1").mkdir(parents=True, exist_ok=True)
    (storage / "org-1" / "doc-1" / "v1.txt").write_text("content-1")
    return repo, db, storage


def load_kit_module():
    from app.services.kit_scheduler import _load_kit_module

    return _load_kit_module()


def main() -> int:
    base = TEST_ROOT / "fixture"
    base.mkdir(parents=True, exist_ok=True)
    repo, db, storage = make_fixture(base)
    mod = load_kit_module()
    import argparse

    now = datetime.now(timezone.utc)

    def make_args(output: Path) -> argparse.Namespace:
        return argparse.Namespace(cmd="create", db=str(db), storage=str(storage),
                                  repo=str(repo), output=str(output), keep=0,
                                  min_free_bytes=1024 * 1024, no_storage=False,
                                  min_db_size=1024)

    # --- F1: отказ SQLite Backup API
    out1 = base / "fault-db-backup"
    out1.mkdir(parents=True, exist_ok=True)
    old_fault = mod.FAULT_POINT
    try:
        mod.FAULT_POINT = "db_backup"
        rc1 = mod.create(make_args(out1))
    finally:
        mod.FAULT_POINT = old_fault
    check("F1 db_backup fault → exit 1", rc1 == 1, str(rc1))
    check("F1 kit не создан", not list(out1.glob("modulcontrol-kit-*")))
    check("F1 temp удалён", not list(out1.glob(".kit-tmp-*")))
    st1 = json.loads((out1 / ".last-kit-status.json").read_text())
    check("F1 статус BACKUP_FAILED (не OK)", st1.get("status") == "BACKUP_FAILED", str(st1.get("status")))

    # --- F2: отказ упаковки storage через auto-kit
    auto2 = base / "auto-fault-storage"
    try:
        mod.FAULT_POINT = "storage_tar"
        out2 = run_auto_kit_once(db_path=str(db), storage_dir=str(storage), repo_dir=str(repo),
                                 auto_dir=auto2, offsite_durable_ok=True, enabled=True,
                                 min_db_size=1024, now=now)
    finally:
        mod.FAULT_POINT = old_fault
    check("F2 storage_tar fault → KIT_FAILED", out2.get("status") == STATUS_KIT_FAILED,
          f"{out2.get('status')}: {out2.get('reason')}")
    check("F2 kit не опубликован", not list(auto2.glob("modulcontrol-kit-*")))

    # --- F3: обрыв на publish + повторный запуск (очистка stale temp)
    auto3 = base / "auto-fault-publish"
    try:
        mod.FAULT_POINT = "publish"
        out3 = run_auto_kit_once(db_path=str(db), storage_dir=str(storage), repo_dir=str(repo),
                                 auto_dir=auto3, offsite_durable_ok=True, enabled=True,
                                 min_db_size=1024, now=now)
    finally:
        mod.FAULT_POINT = old_fault
    check("F3 publish fault → KIT_FAILED", out3.get("status") == STATUS_KIT_FAILED,
          str(out3.get("status")))
    # провал зафиксирован в state (после обрыва попытка не теряется)
    st3 = kit_scheduler.load_state(auto3)
    check("F3 state зафиксировал провал", st3.get("last_status") == STATUS_KIT_FAILED,
          str(st3.get("last_status")))
    # повторный запуск БЕЗ fault — cooldown обходим будущим now
    later = now + __import__("datetime").timedelta(minutes=65)
    out3b = run_auto_kit_once(db_path=str(db), storage_dir=str(storage), repo_dir=str(repo),
                              auto_dir=auto3, offsite_durable_ok=True, enabled=True,
                              min_db_size=1024, now=later)
    check("F3 повторный запуск → KIT_OK", out3b.get("status") == STATUS_KIT_OK,
          f"{out3b.get('status')}: {out3b.get('reason')}")
    check("F3 осиротевший .kit-tmp-* убран следующим запуском",
          not list(auto3.glob(".kit-tmp-*")))
    check("F3 опубликован ровно один kit", len(list(auto3.glob("modulcontrol-kit-*"))) == 1,
          str(len(list(auto3.glob("modulcontrol-kit-*")))))

    # --- F4: восстановление полного auto-kit в новый пустой каталог
    kit_dir = Path(out3b["kit_dir"])
    restore_target = base / "restore-target-f4"
    restore_target.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(["/home/z/.venv/bin/python3",
                        str(BACKEND_DIR / "scripts" / "persistence" / "restore_kit.py"),
                        str(kit_dir), str(restore_target), "--min-db-size", "1024"],
                       capture_output=True, text=True, timeout=120)
    check("F4 restore auto-kit → exit 0", r.returncode == 0, r.stderr.strip()[:150])
    check("F4 RESTORE-REPORT.json overall=PASS",
          json.loads((restore_target / "RESTORE-REPORT.json").read_text()).get("steps", {}).get("overall") == "PASS")

    # --- F5: неполный (обрезанный) MANIFEST → restore отказывает
    kit5 = base / "kit-broken-manifest"
    shutil.copytree(kit_dir, kit5)
    man = json.loads((kit5 / "MANIFEST.json").read_text())
    (kit5 / "MANIFEST.json").write_text(json.dumps(man)[: len(json.dumps(man)) // 2])  # обрезан
    target5 = base / "restore-target-f5"
    target5.mkdir(parents=True, exist_ok=True)
    r5 = subprocess.run(["/home/z/.venv/bin/python3",
                         str(BACKEND_DIR / "scripts" / "persistence" / "restore_kit.py"),
                         str(kit5), str(target5), "--min-db-size", "1024"],
                        capture_output=True, text=True, timeout=120)
    check("F5 обрезанный MANIFEST → restore отказывает", r5.returncode != 0,
          r5.stderr.strip()[:150])
    rep5 = json.loads((target5 / "RESTORE-REPORT.json").read_text()) if (target5 / "RESTORE-REPORT.json").exists() else {}
    check("F5 restore остановлен до полной развёртки (FAIL в steps)",
          any(s.get("status") == "FAIL" for s in rep5.get("steps", {}).values() if isinstance(s, dict)),
          str(list(rep5.get("steps", {}).keys())))

    # --- F6: отсутствующий файл из SHA256SUMS → restore отказывает
    kit6 = base / "kit-missing-file"
    shutil.copytree(kit_dir, kit6)
    (kit6 / "storage" / "storage-files.csv").unlink()
    target6 = base / "restore-target-f6"
    target6.mkdir(parents=True, exist_ok=True)
    r6 = subprocess.run(["/home/z/.venv/bin/python3",
                         str(BACKEND_DIR / "scripts" / "persistence" / "restore_kit.py"),
                         str(kit6), str(target6), "--min-db-size", "1024"],
                        capture_output=True, text=True, timeout=120)
    check("F6 отсутствующий файл → restore отказывает", r6.returncode != 0,
          r6.stderr.strip()[:150])

    # --- F7: несовпадение SHA-256 → restore отказывает
    kit7 = base / "kit-sha-mismatch"
    shutil.copytree(kit_dir, kit7)
    db_copy = kit7 / "db" / "modulcontrol.db"
    raw = bytearray(db_copy.read_bytes())
    raw[-1] ^= 0xFF  # повредить последний байт
    db_copy.write_bytes(bytes(raw))
    target7 = base / "restore-target-f7"
    target7.mkdir(parents=True, exist_ok=True)
    r7 = subprocess.run(["/home/z/.venv/bin/python3",
                         str(BACKEND_DIR / "scripts" / "persistence" / "restore_kit.py"),
                         str(kit7), str(target7), "--min-db-size", "1024"],
                        capture_output=True, text=True, timeout=120)
    check("F7 SHA mismatch → restore отказывает", r7.returncode != 0, r7.stderr.strip()[:150])

    # --- F8: после всех fault-инъекций обычный запуск успешен (fault-состояние сброшено)
    out8 = run_auto_kit_once(db_path=str(db), storage_dir=str(storage), repo_dir=str(repo),
                             auto_dir=base / "auto-final", offsite_durable_ok=True,
                             enabled=True, min_db_size=1024, now=later)
    check("F8 обычный запуск после fault-ов → KIT_OK", out8.get("status") == STATUS_KIT_OK,
          str(out8.get("status")))

    # ------------------------------------------------------------------ итог
    failed = [r for r in RESULTS if r[1] == "FAIL"]
    print("=" * 72)
    print(f"ИТОГО kit_fault_injection_test: {len(RESULTS) - len(failed)}/{len(RESULTS)} PASS, failed={len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
