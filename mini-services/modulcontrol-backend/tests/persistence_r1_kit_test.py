#!/usr/bin/env python3
"""MODULCONTROL — PERSISTENCE HARDENING R1 (Этап 6): тесты recovery-kit.

Сценарии (ТЗ §6):
  T1  успешное резервирование + восстановление (roundtrip, байт-в-байт storage,
      git HEAD, .env в комплект не попадает);
  T2  нехватка места → BACKUP_FAILED, kit не создан, temp удалён;
  T3  прерванная запись (fault-хук storage_tar) → BACKUP_FAILED без ложного OK;
      осиротевший .kit-tmp после обрыва убирается следующим запуском;
  T4  несоответствие SHA в опубликованном комплекте → restore отказывает;
  T5  неполная БД (обрезанный файл) → create отказывает (integrity/содержимое);
  T6  отсутствующий файл документа (storage_key без файла) → create отказывает;
  T7  повторное восстановление → детерминированный результат в новые каталоги.

Только изолированные фикстуры во временных каталогах; живые пути и живой
backend не используются. Запуск:
    python3 tests/persistence_r1_kit_test.py
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
KIT_TOOL = BACKEND_DIR / "scripts" / "persistence" / "recovery_kit.py"
RESTORE_TOOL = BACKEND_DIR / "scripts" / "persistence" / "restore_kit.py"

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


def make_fixture(base: Path) -> tuple[Path, Path, Path, Path]:
    """Фикстура: git-репо + БД с обязательными таблицами + storage."""
    repo = base / "repo"
    repo.mkdir()
    for f, content in [("app/main.py", "print('mc')\n"), (".gitignore", ".env\n__pycache__/\n"),
                       ("package.json", "{}\n")]:
        (repo / f).parent.mkdir(parents=True, exist_ok=True)
        (repo / f).write_text(content)
    (repo / ".env").write_text("MC_SECRET_SHOULD_NOT_BE_IN_KIT=1\n")  # незакоммичен
    subprocess.run(["git", "-C", str(repo), "init", "--quiet"], check=True, capture_output=True)
    for i, msg in enumerate("ab"):
        (repo / f"file-{i}.txt").write_text(f"revision {i}\n")
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-m", msg, "--quiet"],
                       check=True, capture_output=True, env={**os.environ, "GIT_AUTHOR_NAME": "t",
                                                             "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                                                             "GIT_COMMITTER_EMAIL": "t@t"})
    db = base / "fixture.db"
    con = sqlite3.connect(db)
    con.executescript("""
        CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL);
        CREATE TABLE organizations (id TEXT PRIMARY KEY, name TEXT);
        CREATE TABLE users (id TEXT PRIMARY KEY, email TEXT, organization_id TEXT);
        CREATE TABLE projects (id TEXT PRIMARY KEY, name TEXT, organization_id TEXT);
        CREATE TABLE quotes (id TEXT PRIMARY KEY, project_id TEXT, total REAL);
        CREATE TABLE contracts (id TEXT PRIMARY KEY, project_id TEXT, total REAL);
        CREATE TABLE purchase_orders (id TEXT PRIMARY KEY, number TEXT, status TEXT, total REAL, organization_id TEXT);
        CREATE TABLE purchase_order_items (id TEXT PRIMARY KEY, purchase_order_id TEXT, quantity REAL, unit_price REAL);
        CREATE TABLE costs (id TEXT PRIMARY KEY, category TEXT, amount REAL);
        CREATE TABLE revenues (id TEXT PRIMARY KEY, amount REAL);
        CREATE TABLE acts (id TEXT PRIMARY KEY, number TEXT, status TEXT, revenue REAL);
        CREATE TABLE documents (id TEXT PRIMARY KEY, title TEXT, storage_key TEXT);
        INSERT INTO alembic_version VALUES ('d0e1f2a3b4c5');
        INSERT INTO organizations VALUES ('org-1', 'Org');
        INSERT INTO users VALUES ('u-1', 'a@b.c', 'org-1');
        INSERT INTO projects VALUES ('p-1', 'Proj', 'org-1');
        INSERT INTO quotes VALUES ('q-1', 'p-1', 1000);
        INSERT INTO contracts VALUES ('c-1', 'p-1', 900);
        INSERT INTO purchase_orders VALUES ('po-1', 'PO-2025-0192', 'PARTIALLY_RECEIVED', 753340, 'org-1');
        INSERT INTO purchase_order_items VALUES ('i-1', 'po-1', 1, 763340);
        INSERT INTO costs VALUES ('cost-1', 'LOGISTICS', 52000);
        INSERT INTO revenues VALUES ('r-1', 502250);
        INSERT INTO acts VALUES ('act-1', 'АКТ-2025-0044', 'APPROVED', 502250);
        INSERT INTO documents VALUES ('d-1', 'RFQ', 'org-1/doc-1/v1-rfq.txt');
        INSERT INTO documents VALUES ('d-2', 'Contract', 'org-1/doc-2/v1-contract.txt');
    """)
    con.commit()
    con.close()
    storage = base / "storage"
    for key in ["org-1/doc-1/v1-rfq.txt", "org-1/doc-2/v1-contract.txt"]:
        p = storage / key
        p.parent.mkdir(parents=True)
        p.write_text(f"content of {key}\n")
    return repo, db, storage, base


def run_create(output: Path, repo: Path, db: Path, storage: Path | None, extra: list[str] = [],
               fault: str = "") -> subprocess.CompletedProcess:
    env = {**os.environ}
    if fault:
        env["MC_KIT_FAULT_POINT"] = fault
    cmd = [sys.executable, str(KIT_TOOL), "create", "--db", str(db), "--repo", str(repo),
           "--output", str(output), "--min-free-bytes", "1048576", "--min-db-size", "10240"]
    if storage:
        cmd += ["--storage", str(storage)]
    return subprocess.run(cmd + extra, capture_output=True, text=True, env=env)


def run_restore(kit: Path, target: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(RESTORE_TOOL), str(kit), str(target), "--min-db-size", "10240"],
                          capture_output=True, text=True)


def main() -> int:
    base = Path(tempfile.mkdtemp(prefix="persistence-r1-tests-"))
    print(f"фикстуры: {base}")
    try:
        repo, db, storage, base = make_fixture(base)
        out1 = base / "kits1"

        # ---- T1: успех ----
        print("T1: успешное резервирование и восстановление")
        r = run_create(out1, repo, db, storage)
        check("T1 create exit=0", r.returncode == 0, r.stderr.strip()[:120])
        ok = r.returncode == 0
        kit = None
        if ok:
            kit = Path(json.loads(r.stdout)["kit_dir"])
            status = json.loads((out1 / ".last-kit-status.json").read_text())
            check("T1 status BACKUP_OK", status["status"] == "BACKUP_OK")
            check("T1 MANIFEST+SHA256SUMS", (kit / "MANIFEST.json").exists() and (kit / "SHA256SUMS").exists())
            tgt = base / "restore1"
            rr = run_restore(kit, tgt)
            check("T1 restore exit=0", rr.returncode == 0, rr.stderr.strip()[:120])
            if rr.returncode == 0:
                rep = json.loads((tgt / "RESTORE-REPORT.json").read_text())
                check("T1 restore overall PASS", rep["steps"]["overall"] == "PASS")
                check("T1 storage байт-в-байт",
                      all((tgt / "storage" / k).read_bytes() == (storage / k).read_bytes()
                          for k in ["org-1/doc-1/v1-rfq.txt", "org-1/doc-2/v1-contract.txt"]))
                head_src = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                                          capture_output=True, text=True).stdout.strip()
                head_rest = rep["steps"]["git"]["head"]
                check("T1 git HEAD совпадает", head_src == head_rest)
                check("T1 alembic версии совпадают",
                      rep["steps"]["db"]["alembic_version"] == [["d0e1f2a3b4c5"]])
                check("T1 .env не в комплекте", not (tgt / "repo" / ".env").exists())

        # ---- T2: нехватка места ----
        print("T2: нехватка места")
        out2 = base / "kits2"
        r2 = run_create(out2, repo, db, storage, extra=["--min-free-bytes", str(10**15)])
        check("T2 exit!=0", r2.returncode != 0)
        check("T2 kit не создан", not list(out2.glob("modulcontrol-kit-*")))
        st2 = json.loads((out2 / ".last-kit-status.json").read_text()) if (out2 / ".last-kit-status.json").exists() else {}
        check("T2 статус BACKUP_FAILED", st2.get("status") == "BACKUP_FAILED")
        check("T2 temp удалён", not list(out2.glob(".kit-tmp-*")))

        # ---- T3: прерванная запись + повторный запуск ----
        print("T3: прерванная запись (fault storage_tar) и повторный запуск")
        out3 = base / "kits3"
        r3 = run_create(out3, repo, db, storage, fault="storage_tar")
        check("T3 exit!=0 при обрыве", r3.returncode != 0)
        st3 = json.loads((out3 / ".last-kit-status.json").read_text()) if (out3 / ".last-kit-status.json").exists() else {}
        check("T3 нет ложного BACKUP_OK", st3.get("status") == "BACKUP_FAILED")
        check("T3 kit не создан", not list(out3.glob("modulcontrol-kit-*")))
        (out3 / ".kit-tmp-stale").mkdir(exist_ok=True)
        (out3 / ".kit-tmp-stale" / "garbage.bin").write_bytes(b"x" * 1024)
        r3b = run_create(out3, repo, db, storage)
        check("T3 повторный запуск успешен", r3b.returncode == 0, r3b.stderr.strip()[:120])
        check("T3 stale temp удалён", not (out3 / ".kit-tmp-stale").exists())

        # ---- T4: SHA mismatch в готовом комплекте ----
        print("T4: несоответствие SHA-256")
        if ok and kit:
            kit_tampered = base / "kit-tampered"
            shutil.copytree(kit, kit_tampered)
            f = kit_tampered / "storage" / "storage.tgz"
            data = bytearray(f.read_bytes())
            data[-5:] = b"BREAK"
            f.write_bytes(bytes(data))
            rr4 = run_restore(kit_tampered, base / "restore4")
            check("T4 restore отказал", rr4.returncode != 0)
            check("T4 ошибка kit_sha256", "kit_sha256" in rr4.stderr or "SHA" in rr4.stderr + rr4.stdout)

        # ---- T5: неполная БД ----
        print("T5: неполная/обрезанная БД")
        out5 = base / "kits5"
        db_bad = base / "truncated.db"
        raw = db.read_bytes()
        db_bad.write_bytes(raw[: len(raw) // 3])
        r5 = run_create(out5, repo, db_bad, storage)
        check("T5 create отказал", r5.returncode != 0)
        st5 = json.loads((out5 / ".last-kit-status.json").read_text()) if (out5 / ".last-kit-status.json").exists() else {}
        check("T5 статус BACKUP_FAILED", st5.get("status") == "BACKUP_FAILED")
        check("T5 kit не создан", not list(out5.glob("modulcontrol-kit-*")))

        # ---- T6: отсутствующий файл документа ----
        print("T6: отсутствующий файл документа")
        out6 = base / "kits6"
        storage_broken = base / "storage-broken"
        shutil.copytree(storage, storage_broken)
        (storage_broken / "org-1/doc-2/v1-contract.txt").unlink()
        r6 = run_create(out6, repo, db, storage_broken)
        check("T6 create отказал (реконсиляция)", r6.returncode != 0)
        check("T6 причина — missing storage", "реконсиляция" in r6.stderr)

        # ---- T7: повторное восстановление ----
        print("T7: повторное восстановление (детерминизм)")
        if ok and kit:
            t7a, t7b = base / "restore7a", base / "restore7b"
            ra, rb = run_restore(kit, t7a), run_restore(kit, t7b)
            check("T7 оба восстановления PASS", ra.returncode == 0 and rb.returncode == 0)
            if ra.returncode == 0 and rb.returncode == 0:
                same_db = sha256_file(t7a / "db" / "modulcontrol.db") == sha256_file(t7b / "db" / "modulcontrol.db")
                check("T7 БД идентична между восстановлениями", same_db)
                fa = {str(p.relative_to(t7a / "storage")): sha256_file(p)
                      for p in (t7a / "storage").rglob("*") if p.is_file()}
                fb = {str(p.relative_to(t7b / "storage")): sha256_file(p)
                      for p in (t7b / "storage").rglob("*") if p.is_file()}
                check("T7 storage идентичен между восстановлениями", fa == fb)

        # ---- итог ----
        failed = [r for r in RESULTS if r[1] == "FAIL"]
        print(f"\nИТОГО: {len(RESULTS) - len(failed)}/{len(RESULTS)} PASS")
        for name, status, detail in failed:
            print(f"  FAIL {name}: {detail}")
        return 0 if not failed else 1
    finally:
        shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
