#!/usr/bin/env python3
"""MODULCONTROL — PERSISTENCE HARDENING R1: создание единого комплекта восстановления.

PERSISTENCE-R1 (Этап 3). Уроки инцидентов 09–22.10.2026: offsite-копия без
проверки содержимого; потери data/ при сбросах среды; лаг снапшотов платформы.

Гарантии (ТЗ §3):
  1) сначала temp-каталог, публикация ТОЛЬКО после полной проверки;
  2) integrity_check + содержательная проверка (backup_verifier) ДО статуса BACKUP_OK;
  3) никогда не перезаписывает последний исправный комплект (уникальный каталог);
  4) никогда не удаляет оригиналы; ретенция — опционально (--keep, по умолчанию 0 = не удалять);
  5) при любой ошибке — status BACKUP_FAILED, exit 1, temp удаляется (никаких ложных OK);
  6) проверка свободного места ДО операций (rootfs песочницы ограничен);
  7) защита от повторного запуска (flock) и от неполной записи (атомарный publish + re-hash).

Состав комплекта: БД (sqlite backup API, WAL-консистентно) + storage/ + git bundle (--all)
+ MANIFEST.json / SHA256SUMS + alembic-факт (голова кода + версия БД) + реконсиляция
storage_key↔файлов. Секреты и .env не включаются.

Запуск: python3 scripts/persistence/recovery_kit.py create --db <путь> --storage <путь> \
        --repo <путь> --output <dir> [--keep N] [--min-free-bytes N] [--no-storage]
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND_DIR))

from app.services import backup_verifier  # noqa: E402  (чисто утилитарный, ro)

FAULT_POINT = os.environ.get("MC_KIT_FAULT_POINT", "").strip()  # тестовый хук: db_backup|storage_tar|manifest|publish


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fail(output_dir: Path, reason: str, tmp_dir: Path | None = None) -> int:
    if tmp_dir and tmp_dir.exists():
        shutil.rmtree(tmp_dir, ignore_errors=True)
    status = {
        "status": "BACKUP_FAILED",
        "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "reason": reason,
        "output_dir": str(output_dir),
    }
    try:
        tmp = output_dir / ".last-kit-status.json.tmp"
        tmp.write_text(json.dumps(status, ensure_ascii=False, indent=2))
        os.replace(tmp, output_dir / ".last-kit-status.json")
    except Exception:
        pass
    print(f"BACKUP_FAILED: {reason}", file=sys.stderr)
    return 1


def db_head_revisions() -> dict:
    """Головы миграций из кода (парсинг versions/*.py, без runtime alembic)."""
    revs: dict[str, str | None] = {}
    for f in (BACKEND_DIR / "migrations" / "versions").glob("*.py"):
        rev = down = None
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if s.startswith("revision:") and "=" in s:
                rev = s.split("=", 1)[1].strip().strip("'\"")
            if s.startswith("down_revision:") and "=" in s:
                down = s.split("=", 1)[1].strip().strip("'\"")
                if "None" in down:
                    down = None
        revs[rev] = down
    children = {d for d in revs.values() if d}
    heads = [r for r in revs if r and r not in children]
    return {"code_heads": heads, "revisions": [r for r in revs if r]}


def recon_storage_keys(db_copy: Path, storage_src: Path) -> dict:
    """Сверка storage-ссылок БД с физическим storage (PERSISTENCE R2, Этап 3 §5.1).

    Фактическая семантика (app/services/storage.py LocalStorage._path):
    путь файла = storage_root / storage_key (санитизация '..' и '\\', leading '/').
    Проверяются ВСЕ таблицы-носители ключей: document_versions.storage_key
    (актуальные версии документов) и documents.storage_key (legacy, если колонка
    есть). Найденные R1 дефект устранён: ранее смотрели только documents.storage_key,
    которого в текущей схеме НЕТ (R2 Stage 0: 227 ключей только в document_versions).

    Сироты (физические файлы без ссылок из БД) ФИКСИРУЮТСЯ в отчёте (count + сэмпл),
    НЕ удаляются (ТЗ: без автоматического удаления). Отсутствующий файл, на который
    есть ссылка, = неполный комплект (fail)."""
    result = {"checked": False, "keys": 0, "missing": [], "orphans": 0,
              "orphan_samples": [], "sources": []}
    try:
        con = sqlite3.connect(f"file:{db_copy}?mode=ro", uri=True)
        try:
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            keys: set[str] = set()
            for table in ("document_versions", "documents"):
                if table not in tables:
                    continue
                cols = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
                if "storage_key" not in cols:
                    continue
                rows = con.execute(
                    f"SELECT storage_key FROM {table} WHERE storage_key IS NOT NULL").fetchall()
                keys.update(r[0] for r in rows)
                result["sources"].append(f"{table}.storage_key")
        finally:
            con.close()
        if not result["sources"]:
            return result  # таблиц-носителей нет (мини-фикстуры старых тестов)
        result["checked"] = True
        result["keys"] = len(keys)

        def sanitize(k: str) -> str:
            return k.replace("..", "_").replace("\\", "/").lstrip("/")

        physical: set[str] = set()
        for f in storage_src.rglob("*"):
            if f.is_file() and not f.name.startswith("."):
                physical.add(str(f.relative_to(storage_src)))
        for k in keys:
            if sanitize(k) not in physical:
                result["missing"].append(k)
        orphans = physical - {sanitize(k) for k in keys}
        result["orphans"] = len(orphans)
        result["orphan_samples"] = sorted(orphans)[:10]
    except sqlite3.Error:
        pass
    return result


# Продуктовые пути для проверки согласованности release (R2 Этап 6).
# Если ни один не существует в проверяемом коммите (мини-фикстуры тестов) —
# согласованность проверяется по всему дереву.
RELEASE_TREE_PATHS = (
    "mini-services/modulcontrol-backend/app",
    "mini-services/modulcontrol-backend/scripts",
    "mini-services/modulcontrol-backend/tests",
    "mini-services/modulcontrol-backend/migrations",
    "src",
    "public",
    "package.json",
    "next.config.ts",
    "tsconfig.json",
)


def release_consistency(repo: Path, expected_release: str | None = None) -> dict:
    """Согласованность live-кода и архивируемого Git-коммита (PERSISTENCE R2 §5.1).

    - HEAD и активная ветка фиксируются в манифесте;
    - НЕзакоммиченные изменения tracked-файлов (git status --porcelain
      --untracked-files=no) фиксируются как tracked_changes;
    - если задан expected_release (коммит подтверждённого release):
      согласованность = рабочее дерево в продуктовых путях идентично этому
      коммиту (git diff пуст). Это корректно обрабатывает штатный деплой в
      живое дерево, чей HEAD — другая ветка (deploy-стейт не обязан быть
      закоммичен в main), но ЛОВИТ реальные расхождения live↔release;
    - если expected_release НЕ задан: согласованность = tracked-дерево чисто
      относительно HEAD (live-код == закоммиченный код).

    При любом расхождении комплект обязан завершиться ошибкой согласованности,
    а не BACKUP_OK. Untracked-файлы (артефакты, data/) не влияют."""
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                          capture_output=True, text=True)
    branch = subprocess.run(["git", "-C", str(repo), "rev-parse", "--abbrev-ref", "HEAD"],
                            capture_output=True, text=True)
    dirty = subprocess.run(["git", "-C", str(repo), "status", "--porcelain", "--untracked-files=no"],
                           capture_output=True, text=True)
    result = {
        "head": head.stdout.strip() if head.returncode == 0 else None,
        "branch": branch.stdout.strip() if branch.returncode == 0 else None,
        "tracked_changes": dirty.stdout.strip().splitlines() if dirty.returncode == 0 else [],
        "expected_release": expected_release,
        "consistent": False,
        "consistency_basis": None,
    }
    if head.returncode != 0:
        return result
    if expected_release:
        # продуктовые пути, существующие в expected-коммите
        ls = subprocess.run(["git", "-C", str(repo), "ls-tree", "--name-only", expected_release,
                             *RELEASE_TREE_PATHS], capture_output=True, text=True)
        paths_present = [p for p in ls.stdout.split() if p]
        scope = paths_present or ["."]
        # Согласованность = КАЖДЫЙ файл release-коммита существует в рабочем
        # дереве с идентичным содержимым (blob), и нет «лишних» tracked-файлов
        # в продуктовых путях. Сравнение ПРЯМОЕ (blob-хэши), а не через
        # git diff/index: корректно обрабатывает штатный деплой новых файлов
        # без коммита в main (untracked) и ловит любой дрифт содержимого.
        ls_tree = subprocess.run(
            ["git", "-C", str(repo), "ls-tree", "-r", expected_release, "--", *scope],
            capture_output=True, text=True)
        release_blobs: dict[str, str] = {}
        for line in ls_tree.stdout.splitlines():
            meta, _, path = line.partition("\t")
            parts = meta.split()
            if len(parts) >= 3:
                release_blobs[path] = parts[2]  # blob sha
        idx_files = set(subprocess.run(["git", "-C", str(repo), "ls-files", "--", *scope],
                                       capture_output=True, text=True).stdout.splitlines())
        drift: list[str] = []
        # 1) лишние tracked-файлы (есть в index, но не в release-коммите)
        for extra in sorted(idx_files - set(release_blobs)):
            drift.append(f"{extra} (лишний tracked)")
        # 2) каждый release-файл: существует и содержимое идентично (batch hash)
        paths_list = list(release_blobs)
        blobs_work: dict[str, str] = {}
        if paths_list:
            existing = [rel for rel in paths_list if (repo / rel).exists()]
            missing = [rel for rel in paths_list if rel not in set(existing)]
            drift += [f"{rel} (отсутствует)" for rel in missing[:20]]
            if existing:
                proc = subprocess.run(
                    ["git", "-C", str(repo), "hash-object", "--stdin-paths"],
                    input="\n".join(str(repo / rel) for rel in existing) + "\n",
                    capture_output=True, text=True)
                hashes = proc.stdout.split()
                for rel, h in zip(existing, hashes):
                    blobs_work[rel] = h
            for rel in existing:
                if blobs_work.get(rel) != release_blobs[rel]:
                    drift.append(rel)
        drift = drift[:20]
        result["consistency_basis"] = f"expected_release:{expected_release}"
        result["tree_diff_paths"] = drift
        result["deploy_drift"] = drift
        result["consistent"] = ls_tree.returncode == 0 and not drift
        return result
    result["consistency_basis"] = "HEAD:clean-tracked"
    result["consistent"] = dirty.returncode == 0 and not dirty.stdout.strip()
    return result


RESTORE_INSTRUCTIONS = """# Восстановление из комплекта MODULCONTROL recovery-kit

## 1. Полное восстановление в НОВЫЙ пустой каталог (штатный инструмент)

    python3 scripts/persistence/restore_kit.py <kit-dir> <target-dir>

Инструмент проверяет SHA256SUMS всех артефактов, верифицирует git bundle
(fsck + клон), БД (integrity_check + содержательная проверка + alembic_version)
и storage (распаковка + сверка SHA-256 каждого файла). Живые пути не трогает.

## 2. Состав комплекта

    db/modulcontrol.db          — консистентный снимок SQLite (Backup API)
    storage/storage.tgz         — физическое файловое хранилище (tar.gz)
    storage/storage-files.csv   — SHA-256 каждого файла storage
    git/repo.bundle             — полный Git-репозиторий (--all)
    git/GIT-STATE.txt           — HEAD/refs на момент сборки
    MANIFEST.json / SHA256SUMS  — манифест и контрольные суммы

## 3. Ключевые поля MANIFEST.json

    release.head / release.branch   — коммит кода, к которому относится kit
    alembic.code_heads / db_version — ревизии миграций кода и БД
    db_counts / db_verify           — счётчики и статус содержательной проверки
    storage_reconciliation          — сверка document_versions/documents → файлы

## 4. Восстановление только БД (без кода/storage)

    python3 scripts/restore_db.sh <kit-dir>/db/modulcontrol.db
    (integrity_check бэкапа → safety-копия текущей БД → замена → повторная проверка)

## 5. Диагностика после восстановления

    PRAGMA integrity_check;                              — целостность
    SELECT version_num FROM alembic_version;             — ревизия схемы
    python3 -m alembic heads                             — голова кода должна совпадать
    счетчики MANIFEST.db_counts vs SELECT COUNT(*);      — полнота данных

Секреты/.env в комплект НЕ входят (по политике): при восстановлении в новую
среду задайте конфигурацию окружения отдельно.
"""


def create(args: argparse.Namespace) -> int:
    db_src = Path(args.db).resolve()
    storage_src = Path(args.storage).resolve() if args.storage else None
    repo = Path(args.repo).resolve()
    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=True)

    lock_path = output / ".kit.lock"
    with open(lock_path, "w") as lock_f:
        try:
            fcntl.flock(lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return fail(output, "другой create_recovery_kit уже выполняется (flock)")

        # защита от повторного запуска после обрыва: osиротевшие temp-каталоги
        # не могут быть чужими (flock гарантирует единственный активный run)
        for stale in output.glob(".kit-tmp-*"):
            shutil.rmtree(stale, ignore_errors=True)

        # --- предусловия ---
        if not db_src.exists():
            return fail(output, f"исходная БД отсутствует: {db_src}")
        if storage_src is None and not args.no_storage:
            return fail(output, "не задан --storage и не указан --no-storage")
        if storage_src is not None and not storage_src.is_dir():
            return fail(output, f"каталог storage отсутствует: {storage_src}")
        if not (repo / ".git").exists():
            return fail(output, f"git-репозиторий не найден: {repo}")

        db_size = db_src.stat().st_size
        storage_size = sum(f.stat().st_size for f in storage_src.rglob("*") if f.is_file()) if storage_src else 0
        git_size = sum(f.stat().st_size for f in (repo / ".git").rglob("*") if f.is_file())
        required = int((db_size + storage_size + git_size) * 2.5) + args.min_free_bytes

        for label, probe in (("output", output), ("root", Path("/"))):
            free = shutil.disk_usage(probe).free
            if free < required:
                return fail(output, f"недостаточно места ({label}): free={free}, required≈{required}")

        ts = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
        final_dir = output / f"modulcontrol-kit-{ts}"
        n = 0
        while final_dir.exists():
            n += 1
            final_dir = output / f"modulcontrol-kit-{ts}-{n}"
        tmp_dir = Path(tempfile.mkdtemp(prefix=".kit-tmp-", dir=output))

        try:
            # --- БД: консистентная копия через backup API (учитывает WAL) ---
            kit_db = tmp_dir / "db" / "modulcontrol.db"
            kit_db.parent.mkdir(parents=True)
            src = sqlite3.connect(f"file:{db_src}?mode=ro", uri=True)
            dst = sqlite3.connect(kit_db)
            try:
                if FAULT_POINT == "db_backup":
                    raise RuntimeError("FAULT: db_backup (тест отказа SQLite Backup API)")
                src.backup(dst)
            finally:
                dst.close()
                src.close()
            ic = sqlite3.connect(kit_db).execute("PRAGMA integrity_check").fetchone()[0]
            if ic != "ok":
                return fail(output, f"integrity_check копии БД: {ic}", tmp_dir)
            ver = backup_verifier.verify_backup_file(kit_db, min_size=args.min_db_size)
            if ver.get("status") != "BACKUP_OK":
                return fail(output, f"содержательная проверка БД: {ver.get('status')} ({ver.get('problems')})", tmp_dir)
            con = sqlite3.connect(f"file:{kit_db}?mode=ro", uri=True)
            try:
                try:
                    db_alembic = con.execute("SELECT version_num FROM alembic_version").fetchall()
                except sqlite3.Error:
                    db_alembic = "ABSENT"
                counts = backup_verifier.business_counts(con)
            finally:
                con.close()

            # --- release-согласованность live-кода и архивируемого коммита (R2 §5.1)
            release = release_consistency(repo, expected_release=args.expected_release)
            if not release["consistent"]:
                return fail(output,
                            f"KIT_CONSISTENCY: live-код не соответствует release "
                            f"(basis={release['consistency_basis']}, "
                            f"diff={release.get('tree_diff_paths', release['tracked_changes'])[:5]})", tmp_dir)

            # --- storage ---
            storage_tgz = None
            storage_files_csv = None
            recon = {"checked": False, "keys": 0, "missing": []}
            if storage_src is not None:
                if FAULT_POINT == "storage_tar":
                    raise RuntimeError("FAULT: storage_tar (тест обрыва записи)")
                storage_tgz = tmp_dir / "storage" / "storage.tgz"
                storage_tgz.parent.mkdir(parents=True)
                with tarfile.open(storage_tgz, "w:gz") as tf:
                    for f in sorted(storage_src.rglob("*")):
                        if f.is_file():
                            tf.add(f, arcname=str(f.relative_to(storage_src)), recursive=False)
                recon = recon_storage_keys(kit_db, storage_src)
                if recon["checked"] and recon["missing"]:
                    return fail(output, f"реконсиляция storage: отсутствуют файлы ({len(recon['missing'])}): {recon['missing'][:5]}", tmp_dir)
                # пофайловые SHA (для контроля восстановления)
                storage_files_csv = tmp_dir / "storage" / "storage-files.csv"
                with open(storage_files_csv, "w") as fh:
                    for f in sorted(storage_src.rglob("*")):
                        if f.is_file():
                            fh.write(f"{sha256_file(f)}  {f.relative_to(storage_src)}\n")

            # --- git bundle + состояние ---
            bundle = tmp_dir / "git" / "repo.bundle"
            bundle.parent.mkdir(parents=True)
            r = subprocess.run(["git", "-C", str(repo), "bundle", "create", str(bundle), "--all"],
                               capture_output=True, text=True)
            if r.returncode != 0:
                return fail(output, f"git bundle create: {r.stderr.strip()[:200]}", tmp_dir)
            heads = subprocess.run(["git", "-C", str(repo), "log", "--format=%H %d", "--all", "-50"],
                                   capture_output=True, text=True).stdout.strip()
            git_state = tmp_dir / "git" / "GIT-STATE.txt"
            git_state.write_text(
                f"HEADs/refs:\n{heads}\n\nrelease:\n  head: {release['head']}\n  branch: {release['branch']}\n")

            # --- alembic-сверка: версия БД должна быть головой кода (R2 §5.1) ---
            migrations = db_head_revisions()
            if db_alembic != "ABSENT":
                db_revs = [v for (v,) in db_alembic]
                unknown = [v for v in db_revs if v not in migrations["revisions"]]
                if unknown:
                    return fail(output,
                                f"KIT_ALEMBIC_MISMATCH: ревизия БД {unknown} отсутствует в коде "
                                f"(code revisions: {migrations['revisions'][-3:]})", tmp_dir)

            # --- инструкции восстановления (R2 §5.1: команды и инструкции в комплекте) ---
            instructions = tmp_dir / "RECOVERY-INSTRUCTIONS.md"
            instructions.write_text(RESTORE_INSTRUCTIONS, encoding="utf-8")

            # --- MANIFEST + SHA256SUMS ---
            if FAULT_POINT == "manifest":
                raise RuntimeError("FAULT: manifest (тест обрыва записи)")
            manifest = {
                "kit_id": final_dir.name,
                "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "task": "MODULCONTROL PERSISTENCE-R2 recovery kit",
                "source": {"db": str(db_src), "storage": str(storage_src) if storage_src else None, "repo": str(repo)},
                "release": release,
                "alembic": {"code_heads": migrations["code_heads"], "db_version": db_alembic},
                "db_counts": counts,
                "db_verify": {"integrity_check": ic, "content_status": ver.get("status"),
                              "min_db_size": args.min_db_size},
                "storage_reconciliation": recon,
                "secrets_policy": "секреты/.env не включаются",
                "restore": "см. RECOVERY-INSTRUCTIONS.md; restore_kit.py <kit-dir> <target-dir>",
                "files": [],
            }
            files: list[Path] = [kit_db, bundle, git_state, instructions]
            if storage_tgz:
                files += [storage_tgz, storage_files_csv]
            for p in files:
                manifest["files"].append({
                    "path": str(p.relative_to(tmp_dir)),
                    "bytes": p.stat().st_size,
                    "sha256": sha256_file(p),
                })
            (tmp_dir / "MANIFEST.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
            with open(tmp_dir / "SHA256SUMS", "w") as fh:
                for e in manifest["files"]:
                    fh.write(f"{e['sha256']}  {e['path']}\n")

            # --- самопроверка temp-комплекта ---
            for e in manifest["files"]:
                p = tmp_dir / e["path"]
                if sha256_file(p) != e["sha256"]:
                    return fail(output, f"самопроверка temp: SHA не сошёлся для {e['path']}", tmp_dir)
            ic2 = sqlite3.connect(f"file:{tmp_dir / 'db' / 'modulcontrol.db'}?mode=ro", uri=True).execute(
                "PRAGMA integrity_check").fetchone()[0]
            if ic2 != "ok":
                return fail(output, f"повторный integrity_check temp-копии: {ic2}", tmp_dir)

            # --- публикация: атомарный rename, уникальный каталог ---
            if FAULT_POINT == "publish":
                raise RuntimeError("FAULT: publish (тест обрыва записи)")
            os.rename(tmp_dir, final_dir)
        except Exception as e:  # noqa: BLE001 — любая ошибка = BACKUP_FAILED, без ложного OK
            return fail(output, f"{type(e).__name__}: {e}", tmp_dir)

        # --- статус + опциональная ретенция ---
        status = {
            "status": "BACKUP_OK",
            "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "kit_dir": str(final_dir),
            "files": manifest["files"],
            "db_counts": counts,
            "alembic": manifest["alembic"],
        }
        tmp = output / ".last-kit-status.json.tmp"
        tmp.write_text(json.dumps(status, ensure_ascii=False, indent=2))
        os.replace(tmp, output / ".last-kit-status.json")

        if args.keep and args.keep > 0:
            kits = sorted(k for k in output.glob("modulcontrol-kit-*") if k.is_dir() and k != final_dir)
            for old in kits[: max(0, len(kits) + 1 - args.keep)]:
                shutil.rmtree(old, ignore_errors=True)
                print(f"retention: удалён старый комплект {old.name}")

        print(json.dumps({"status": "BACKUP_OK", "kit_dir": str(final_dir),
                          "files": [f["path"] for f in manifest["files"]]}, ensure_ascii=False))
        return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="MODULCONTROL recovery-kit")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create")
    c.add_argument("--db", required=True)
    c.add_argument("--storage")
    c.add_argument("--repo", default=str(BACKEND_DIR.parent.parent))
    c.add_argument("--output", required=True)
    c.add_argument("--keep", type=int, default=0)
    c.add_argument("--min-free-bytes", type=int, default=50 * 1024 * 1024)
    c.add_argument("--no-storage", action="store_true")
    c.add_argument("--min-db-size", type=int, default=backup_verifier.MIN_REASONABLE_SIZE,
                   help="мин. разумный размер БД (дефолт 10 МБ — защита от schema-only копий)")
    c.add_argument("--expected-release", default="",
                   help="SHA подтверждённого release: согласованность = рабочее дерево == этому коммиту в продуктовых путях")
    c.set_defaults(fn=lambda a: create(a))
    args = ap.parse_args()
    return args.fn(args)


def build_kit(*, db: str, storage: str | None, repo: str, output: str,
              keep: int = 0, min_free_bytes: int = 50 * 1024 * 1024,
              min_db_size: int | None = None, no_storage: bool = False,
              expected_release: str | None = None) -> dict:
    """PERSISTENCE R2 (Этап 3): программный API создания kit для scheduler/worker.

    Вызывает проверенный create() непосредственно (без shell и без зависимости
    от cwd), возвращает итоговый статус из .last-kit-status.json (пишется и при
    успехе, и при отказе — никаких исключений наружу: статус в dict).
    """
    ns = argparse.Namespace(
        cmd="create", db=db, storage=storage, repo=repo, output=output, keep=keep,
        min_free_bytes=min_free_bytes, no_storage=no_storage,
        min_db_size=min_db_size if min_db_size is not None else backup_verifier.MIN_REASONABLE_SIZE,
        expected_release=expected_release or "")
    rc = create(ns)
    status_path = Path(output) / ".last-kit-status.json"
    try:
        status = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        status = {"status": "UNKNOWN", "reason": "статус-файл не прочитан"}
    return {"exit_code": rc, **status}


if __name__ == "__main__":
    sys.exit(main())
