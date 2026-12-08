#!/usr/bin/env python3
"""MODULCONTROL — PERSISTENCE HARDENING R1: контрольное восстановление комплекта.

PERSISTENCE-R1 (Этап 4 / ТЗ §4). Восстанавливает комплект recovery_kit в НОВЫЙ
пустой каталог: git bundle → клон + fsck; БД → отдельная копия (integrity_check,
alembic_version, содержательная проверка); storage → распаковка + сверка SHA-256
каждого файла с манифестом комплекта. Живые пути НЕ затрагиваются никогда
(явный guard). Никаких пишущих обращений к живым сервисам.

Запуск: python3 scripts/persistence/restore_kit.py <kit-dir> <target-dir> [--no-code]
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

# живые пути, в которые восстановление ЗАПРЕЩЕНО
FORBIDDEN_TARGETS = [
    Path("/home/z/my-project"),
    Path("/home/user_skills"),
    Path("/home/sync/modulcontrol-guard"),
]
BACKEND_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND_DIR))

from app.services import backup_verifier  # noqa: E402


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def is_under(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def restore(kit_dir: Path, target: Path, no_code: bool = False, min_db_size: int | None = None) -> int:
    report: dict = {"utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "kit_dir": str(kit_dir), "target": str(target), "steps": {}}

    def fail(step: str, reason: str) -> int:
        report["steps"][step] = {"status": "FAIL", "reason": reason}
        (target / "RESTORE-REPORT.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
        print(f"RESTORE FAILED at {step}: {reason}", file=sys.stderr)
        return 1

    kit_dir = kit_dir.resolve()
    target = target.resolve()

    # --- guard: живые пути и непустой target ---
    if target.exists() and any(target.iterdir()):
        print("RESTORE FAILED: target существует и не пуст — восстановление только в новый пустой каталог", file=sys.stderr)
        return 1
    for forbidden in FORBIDDEN_TARGETS:
        if is_under(target, forbidden) or target == forbidden:
            return fail("guard", f"target внутри живого пути запрещён: {forbidden}")
    target.mkdir(parents=True, exist_ok=True)

    # --- [1] проверка комплекта SHA256SUMS ---
    sums = {}
    for line in (kit_dir / "SHA256SUMS").read_text().splitlines():
        h, p = line.strip().split("  ", 1)
        sums[p] = h
    bad = [p for p, h in sums.items() if not (kit_dir / p).exists() or sha256_file(kit_dir / p) != h]
    report["steps"]["kit_sha256"] = {"status": "PASS" if not bad else "FAIL", "checked": len(sums), "bad": bad}
    if bad:
        return fail("kit_sha256", f"несовпадение SHA-256: {bad[:5]}")

    # --- [1b] MANIFEST.json: валидный JSON и согласованность с SHA256SUMS ---
    # PERSISTENCE R2 (Этап 5, ТЗ §7-10): неполный/битый манифест = комплект
    # непригоден для контролируемого восстановления — отказ ДО развёртки.
    try:
        manifest = json.loads((kit_dir / "MANIFEST.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        return fail("manifest", f"MANIFEST.json отсутствует/неполный (битый JSON): {e}")
    mfiles = {e.get("path"): e.get("sha256") for e in manifest.get("files", []) if isinstance(e, dict)}
    if not mfiles:
        return fail("manifest", "MANIFEST.json не содержит списка файлов")
    if mfiles != sums:
        only_m = sorted(set(mfiles) - set(sums))[:5]
        only_s = sorted(set(sums) - set(mfiles))[:5]
        sha_diff = sorted(p for p in set(mfiles) & set(sums) if mfiles[p] != sums[p])[:5]
        return fail("manifest",
                    f"MANIFEST не согласован с SHA256SUMS: только_в_манифесте={only_m}, "
                    f"только_в_суммах={only_s}, sha_различия={sha_diff}")
    report["steps"]["manifest"] = {"status": "PASS", "files": len(mfiles)}

    # --- [2] код: git bundle → клон + fsck ---
    if not no_code:
        bundle = kit_dir / "git" / "repo.bundle"
        v = subprocess.run(["git", "bundle", "verify", str(bundle)], capture_output=True, text=True)
        if v.returncode != 0:
            return fail("git_bundle", v.stderr.strip()[:200])
        repo_dir = target / "repo"
        cl = subprocess.run(["git", "clone", "--quiet", str(bundle), str(repo_dir)], capture_output=True, text=True)
        if cl.returncode != 0:
            return fail("git_clone", cl.stderr.strip()[:200])
        fs = subprocess.run(["git", "-C", str(repo_dir), "fsck", "--full"], capture_output=True, text=True)
        head = subprocess.run(["git", "-C", str(repo_dir), "rev-parse", "HEAD"],
                              capture_output=True, text=True).stdout.strip()
        report["steps"]["git"] = {"status": "PASS" if fs.returncode == 0 else "FAIL", "head": head}
        if fs.returncode != 0:
            return fail("git_fsck", fs.stderr.strip()[:200])

    # --- [3] БД: отдельная копия, живая БД не открывается ---
    kit_db = kit_dir / "db" / "modulcontrol.db"
    db_dest = target / "db" / "modulcontrol.db"
    db_dest.parent.mkdir(parents=True)
    shutil.copy2(kit_db, db_dest)
    if sha256_file(db_dest) != sums["db/modulcontrol.db"]:
        return fail("db_copy", "SHA-256 копии БД не совпал")
    con = sqlite3.connect(f"file:{db_dest}?mode=ro", uri=True)
    try:
        ic = con.execute("PRAGMA integrity_check").fetchone()[0]
        tables = con.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
        try:
            alembic = con.execute("SELECT version_num FROM alembic_version").fetchall()
        except sqlite3.Error:
            alembic = "ABSENT"
        counts = backup_verifier.business_counts(con)
    finally:
        con.close()
    ver = backup_verifier.verify_backup_file(db_dest, min_size=min_db_size or backup_verifier.MIN_REASONABLE_SIZE)
    db_ok = ic == "ok" and ver.get("status") == "BACKUP_OK"
    report["steps"]["db"] = {
        "status": "PASS" if db_ok else "FAIL",
        "integrity_check": ic, "tables": tables,
        "alembic_version": alembic, "content_status": ver.get("status"),
        "counts": counts,
    }
    if not db_ok:
        return fail("db", f"integrity={ic}, content={ver.get('status')}")

    # --- [4] storage: распаковка + сверка каждого файла ---
    if (kit_dir / "storage" / "storage.tgz").exists():
        storage_dir = target / "storage"
        storage_dir.mkdir()
        with tarfile.open(kit_dir / "storage" / "storage.tgz", "r:gz") as tf:
            try:
                tf.extractall(storage_dir, filter="data")  # noqa: S202 — архив из верифицированного комплекта
            except TypeError:  # python < 3.12
                tf.extractall(storage_dir)  # noqa: S202
        mism, missing = [], []
        for line in (kit_dir / "storage" / "storage-files.csv").read_text().splitlines():
            h, rel = line.strip().split("  ", 1)
            p = storage_dir / rel
            if not p.exists():
                missing.append(rel)
            elif sha256_file(p) != h:
                mism.append(rel)
        storage_ok = not mism and not missing
        report["steps"]["storage"] = {
            "status": "PASS" if storage_ok else "FAIL",
            "files": sum(1 for _ in storage_dir.rglob("*") if _.is_file()),
            "sha_mismatch": mism[:5], "missing": missing[:5],
        }
        if not storage_ok:
            return fail("storage", f"mismatch={len(mism)}, missing={len(missing)}")

    report["steps"]["overall"] = "PASS"
    (target / "RESTORE-REPORT.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps({"status": "RESTORE_OK", "target": str(target), "steps": report["steps"]}, ensure_ascii=False))
    return 0


def main() -> int:
    if len(sys.argv) < 3:
        print("Использование: restore_kit.py <kit-dir> <target-dir> [--no-code] [--min-db-size N]", file=sys.stderr)
        return 2
    kit_dir = Path(sys.argv[1])
    target = Path(sys.argv[2])
    no_code = "--no-code" in sys.argv
    min_db_size = None
    if "--min-db-size" in sys.argv:
        min_db_size = int(sys.argv[sys.argv.index("--min-db-size") + 1])
    return restore(kit_dir, target, no_code, min_db_size)


if __name__ == "__main__":
    sys.exit(main())
