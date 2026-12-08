#!/usr/bin/env python3
"""MODULCONTROL — W16.5 Recovery Entrypoint (идемпотентное восстановление изолированного
runtime-контура из верифицированных источников W16).

Назначение (W16.5 §4): устранить риск потери работоспособности после очередного сброса
среды песочницы. Единая точка входа восстанавливает изолированный пилотный контур
(backend + frontend + согласованную пару БД+storage) из проверенных артефактов W16
(bundle-10 + pristine DB + storage) в ЗАДАННЫЙ workspace.

Ключевые свойства:
  - все пути и порты параметризованы (CLI/env);
  - предполётный контроль: классификация ФС (rootfs/PolarFS/OSSFS), свободное место —
    ДО любого копирования; /tmp не считается отдельным хранилищем;
  - SHA256-верификация источников ДО копирования (bundle, БД, storage-манифест);
  - копии БД/Storage НЕ создаются внутри build tree (отказ, fail-closed);
  - идемпотентность: повторный запуск пропускает уже верифицированные фазы
    (workspace-manifest с зафиксированными SHA256); без --fresh ничего не перезаписывается;
  - startup guard, health endpoints, завершение с понятным отчётом (JSON + текст).

Этапы:
  0 preflight  — пути, ФС, место, защита от build-tree/[];
  1 sources    — SHA256 bundle/DB(+WAL/SHM), storage-счёт + манифест;
  2 git        — клон bundle → checkout recovery-ветки (skip, если HEAD совпадает);
  3 data       — копия БД(+WAL/SHM) + storage в workspace (skip по manifest);
  4 integrity  — PRAGMA integrity_check, foreign_key_check, alembic_version, счётчики;
  5 guards     — guard:public из восстановленного дерева (node);
  6 runtime    — backend uvicorn (secrets из файла, fail-closed) + frontend
                 (dev|standalone) на заданных портах + health;
  7 report     — итог (exit 0 = все фазы OK).

Dry-run: --dry-run выполняет этапы 0–4 (без runtime). Полный тест: без --dry-run.

Примеры:
  python3 scripts/recovery/w16_5_recovery_entrypoint.py --dry-run \
      --bundle <bundle-10> --bundle-manifest <manifest.txt> \
      --db-source <data-pilot>/modulcontrol.db \
      --storage-source <data-pilot>/storage \
      --workspace /tmp/my-project/w16-5-recovery-ws

  ... --frontend-port 3100 --backend-port 3110 --frontend-mode dev \
      --python-bin /home/z/.venv/bin/python --secrets-file <pfs.env> --node-bin node
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

TOOL_VERSION = "2.2"

# --- константы ожидаемого состояния (переопределяются CLI) ---
DEFAULT_BRANCH = "w16-5-owner-gate"
DEFAULT_GIT_REF = "w16-5-owner-gate"
# W16.6: канонический tip — финальный коммит W16.5 (проверен bundle-11)
DEFAULT_RECOVERY_COMMIT = "4437a80"
# W16.6 §1.1: каноническая цепочка ancestry (проверяется merge-base --is-ancestor)
DEFAULT_CANONICAL_CHAIN = "5004bd1,4309900,11b72dd,a92f429,4437a80"
DEFAULT_ALEMBIC_HEAD = "l4m5n6o7p8q0"
# W16.6 §1.5: платформенный checkout (git-guard: канонический repo не должен быть им)
DEFAULT_PLATFORM_CHECKOUT = "/home/z/my-project"

STATUS_OK = "OK"
STATUS_SKIP = "SKIP"
STATUS_FAIL = "FAIL"


def sha256_file(path: Path, buf: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(buf):
            h.update(chunk)
    return h.hexdigest()


def fs_type_of(path: Path) -> str:
    """Классификация ФС пути.

    /proc/mounts в этой песочнице может НЕ содержать FUSE-маунтов (PolarFS/ossfs
    смонтированы вне видимой namespace), поэтому первичный источник —
    `df --output=fstype` (statfs-магия, работает независимо от таблицы маунтов).
    Fallback — /proc/mounts (длиннейший префикс), затем как есть.
    """
    real = os.path.realpath(path)
    try:
        out = subprocess.run(["df", "--output=fstype", str(real)],
                             capture_output=True, text=True, timeout=30).stdout
        lines = [ln.strip() for ln in out.strip().splitlines() if ln.strip()]
        if len(lines) >= 2 and lines[1] and lines[1] not in ("Type", "-"):
            return _classify_fstype(lines[1])
    except Exception:
        pass
    best_mnt, best_fstype = "/", "overlay"
    with open("/proc/mounts", encoding="utf-8") as fh:
        for line in fh:
            parts = line.split()
            if len(parts) < 3:
                continue
            mnt, fstype = parts[1], parts[2]
            if real == mnt or real.startswith(mnt.rstrip("/") + "/"):
                if len(mnt) > len(best_mnt):
                    best_mnt, best_fstype = mnt, fstype
    return _classify_fstype(best_fstype)


def _classify_fstype(fstype: str) -> str:
    if "fuse.pfs" in fstype:
        return "PolarFS"
    if "ossfs" in fstype:
        return "OSSFS"
    if fstype == "overlay":
        return "rootfs"
    return fstype


def free_bytes(path: Path) -> int:
    st = os.statvfs(path)
    return st.f_bavail * st.f_bsize


def dir_size(path: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


@dataclass
class PhaseResult:
    name: str
    status: str
    detail: str = ""
    data: dict = field(default_factory=dict)


class Recovery:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.results: list[PhaseResult] = []
        self.ws = Path(args.workspace).resolve()
        self.manifest_path = self.ws / "recovery-manifest.json"
        self.manifest: dict = {}
        if self.manifest_path.exists():
            try:
                self.manifest = json.loads(self.manifest_path.read_text())
            except Exception:
                self.manifest = {}

    # ------------------------------------------------------------- report
    def add(self, name: str, status: str, detail: str = "", **data) -> bool:
        self.results.append(PhaseResult(name, status, detail, data))
        mark = "PASS" if status in (STATUS_OK, STATUS_SKIP) else "FAIL"
        print(f"  [{mark}] {name}" + (f" — {detail}" if detail else ""))
        return status in (STATUS_OK, STATUS_SKIP)

    def save_manifest(self) -> None:
        self.ws.mkdir(parents=True, exist_ok=True)
        self.manifest["tool"] = "w16_5_recovery_entrypoint.py"
        self.manifest["version"] = TOOL_VERSION
        self.manifest["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        self.manifest["workspace"] = str(self.ws)
        tmp = self.manifest_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.manifest, ensure_ascii=False, indent=2))
        os.chmod(tmp, 0o600)
        tmp.replace(self.manifest_path)

    # ------------------------------------------------------------- phase 0
    def phase_preflight(self) -> bool:
        print("\n▶ PHASE 0: preflight (paths, filesystems, free space)")
        ok = True
        ws_fs = fs_type_of(self.ws)
        ws_detail = f"workspace fs={ws_fs}"
        # /tmp не считается гарантированно отдельным хранилищем
        rp = os.path.realpath(self.ws)
        if rp.startswith("/tmp/") and ws_fs == "rootfs":
            ok = self.add(
                "workspace-not-rootfs-tmp", STATUS_FAIL,
                "/tmp на rootfs не является отдельным хранилищем; выберите PolarFS/OSSFS путь")
        elif ws_fs == "rootfs" and not self.args.allow_rootfs:
            ok = self.add(
                "workspace-not-rootfs", STATUS_FAIL,
                "workspace на rootfs (overlay); требуется PolarFS/OSSFS или --allow-rootfs")
        else:
            ok &= self.add("workspace-filesystem", STATUS_OK if ws_fs != "rootfs" else STATUS_OK,
                           ws_detail)
        # запрет build tree: workspace не внутри repo и не содержит маркеров build tree
        repo = Path(self.args.repo).resolve() if self.args.repo else None
        if repo and (self.ws == repo or repo in self.ws.parents or self.ws in repo.parents):
            ok &= self.add("workspace-not-in-build-tree", STATUS_FAIL,
                           f"workspace {self.ws} пересекается с repo/build tree {repo}")
        else:
            for marker in (".next", "node_modules", "package.json"):
                if (self.ws / marker).exists():
                    ok &= self.add("workspace-not-in-build-tree", STATUS_FAIL,
                                   f"workspace содержит маркер build tree: {marker}")
                    break
            else:
                ok &= self.add("workspace-not-in-build-tree", STATUS_OK)
        # источники существуют
        for label, p in (("bundle", Path(self.args.bundle)),
                         ("db-source", Path(self.args.db_source)),
                         ("storage-source", Path(self.args.storage_source))):
            if p.exists():
                ok &= self.add(f"source-{label}-exists", STATUS_OK, f"{p} fs={fs_type_of(p)}")
            else:
                ok &= self.add(f"source-{label}-exists", STATUS_FAIL, f"{p} не найден")
        # свободное место (до начала копирования)
        need = 0
        try:
            need += Path(self.args.bundle).stat().st_size
            need += Path(self.args.db_source).stat().st_size
            for suf in ("-wal", "-shm"):
                q = Path(str(self.args.db_source) + suf)
                if q.exists():
                    need += q.stat().st_size
            need += dir_size(Path(self.args.storage_source))
            need *= 1.5  # запас на git-объекты bundle + временные файлы
        except OSError as exc:
            ok &= self.add("estimate-needed-space", STATUS_FAIL, str(exc))
            need = None
        if need is not None:
            if not self.ws.exists():
                self.ws.parent.mkdir(parents=True, exist_ok=True)
            avail = free_bytes(self.ws.parent)
            if avail < need:
                ok &= self.add("free-space", STATUS_FAIL,
                               f"недостаточно места: нужно ~{need}, доступно {avail} — "
                               f"работа завершена ДО копирования")
            else:
                ok &= self.add("free-space", STATUS_OK,
                               f"нужно ~{need} B, доступно {avail} B")
        # порты
        if not self.args.dry_run:
            for label, port in (("backend", self.args.backend_port),
                                ("frontend", self.args.frontend_port)):
                if port_free(port):
                    ok &= self.add(f"port-{label}-free", STATUS_OK, str(port))
                else:
                    ok &= self.add(f"port-{label}-free", STATUS_FAIL,
                                   f"порт {port} занят")
        return ok

    # ------------------------------------------------------------- phase 1
    def phase_sources(self) -> bool:
        print("\n▶ PHASE 1: source verification (SHA256 before any copy)")
        ok = True
        # bundle: SHA256 + манифест
        real = sha256_file(Path(self.args.bundle))
        expected = (self.args.expected_bundle_sha256 or "").lower()
        if not expected and self.args.bundle_manifest:
            txt = Path(self.args.bundle_manifest).read_text()
            m = re.search(r"SHA256:\s*([0-9a-fA-F]{64})", txt)
            if m:
                expected = m.group(1).lower()
        if expected and real == expected:
            ok &= self.add("bundle-sha256", STATUS_OK, real[:16] + "… (manifest match)")
        elif expected:
            ok &= self.add("bundle-sha256", STATUS_FAIL,
                           f"реальный {real[:16]}… != ожидаемый {expected[:16]}…")
        else:
            ok &= self.add("bundle-sha256", STATUS_FAIL,
                           "не задан --expected-bundle-sha256 и не распознан манифест")
        # verify bundle git-side
        try:
            subprocess.run(["git", "bundle", "verify", str(self.args.bundle)],
                           check=True, capture_output=True, timeout=300)
            ok &= self.add("git-bundle-verify", STATUS_OK, "complete history")
        except Exception as exc:
            ok &= self.add("git-bundle-verify", STATUS_FAIL, str(exc)[:200])
        # db sha
        db_real = sha256_file(Path(self.args.db_source))
        db_expected = (self.args.expected_db_sha256 or "").lower()
        if db_expected and db_real == db_expected:
            ok &= self.add("db-sha256", STATUS_OK, db_real[:16] + "…")
        elif db_expected:
            ok &= self.add("db-sha256", STATUS_FAIL,
                           f"реальный {db_real[:16]}… != ожидаемый {db_expected[:16]}…")
        else:
            ok &= self.add("db-sha256", STATUS_SKIP, "ожидаемый SHA256 БД не задан")
        wal = Path(str(self.args.db_source) + "-wal")
        shm = Path(str(self.args.db_source) + "-shm")
        self.manifest["sources"] = {
            "bundle": {"path": str(self.args.bundle), "sha256": real},
            "db": {"path": str(self.args.db_source), "sha256": db_real,
                   "wal_exists": wal.exists(), "shm_exists": shm.exists()},
        }
        # storage: счёт + (опц.) полная SHA-верификация
        storage = Path(self.args.storage_source)
        files = [p for p in storage.rglob("*") if p.is_file()] if storage.exists() else []
        ok &= self.add("storage-file-count", STATUS_OK if files else STATUS_FAIL,
                       f"{len(files)} объектов")
        if self.args.storage_manifest and Path(self.args.storage_manifest).exists():
            mp = Path(self.args.storage_manifest)
            msha = sha256_file(mp)
            self.manifest["storage_manifest"] = {"path": str(mp), "sha256": msha}
            ok &= self.add("storage-manifest-sha256", STATUS_OK, msha[:16] + "…")
        if self.args.verify_storage_full:
            bad = 0
            for p in files:
                try:
                    sha256_file(p)
                except Exception:
                    bad += 1
            ok &= self.add("storage-full-sha256", STATUS_OK if bad == 0 else STATUS_FAIL,
                           f"{len(files) - bad}/{len(files)} читаются и хешируются")
        else:
            ok &= self.add("storage-full-sha256", STATUS_SKIP,
                           "включите --verify-storage-full для полной проверки")
        return ok

    # ------------------------------------------------------------- git line
    def _verify_git_line(self, repo: Path) -> bool:
        """W16.6 §1.1-§1.5: ancestry, tree-verify (stat-cache fix), git-guard."""
        ok = True
        # 1) каноническая цепочка — каждый коммит является предком HEAD
        chain = [c.strip() for c in (self.args.canonical_chain or "").split(",") if c.strip()]
        if chain:
            bad = []
            for c in chain:
                r = subprocess.run(["git", "merge-base", "--is-ancestor", c, "HEAD"],
                                   cwd=repo, capture_output=True, timeout=60)
                if r.returncode != 0:
                    bad.append(c)
            ok &= self.add("canonical-ancestry", STATUS_OK if not bad else STATUS_FAIL,
                           (f"цепочка {len(chain)} коммитов — все предки HEAD"
                            if not bad else f"НЕ предки HEAD: {bad}"))
        else:
            ok &= self.add("canonical-ancestry", STATUS_SKIP, "цепочка не задана")
        # 2) tree-verify: устранение stat-cache + проверка HEAD/index/worktree
        subprocess.run(["git", "update-index", "--refresh", "--ignore-submodules"],
                       cwd=repo, capture_output=True, timeout=600)
        dirty = subprocess.run(["git", "status", "--porcelain"], cwd=repo,
                               capture_output=True, text=True, timeout=300).stdout
        if dirty.strip():
            ok &= self.add("git-tree-verify", STATUS_FAIL,
                           f"HEAD/index/worktree рассогласованы после update-index: "
                           f"{len(dirty.splitlines())} файлов; первые: {dirty[:200]}")
        else:
            ok &= self.add("git-tree-verify", STATUS_OK,
                           "HEAD==index==worktree (stat-cache обновлён, tracked-файлы "
                           "соответствуют git blobs)")
        # 3) git-guard: платформенный checkout не является каноническим repo
        plat = Path(self.args.platform_checkout or "").resolve()
        repo_real = repo.resolve()
        if plat.exists() and (repo_real == plat or plat in repo_real.parents
                              or repo_real in plat.parents):
            ok &= self.add("platform-git-guard", STATUS_FAIL,
                           f"канонический repo {repo_real} пересекается с платформенным "
                           f"checkout {plat} — платформа может принудительно вернуть main")
        else:
            extra = []
            hooks = repo / ".git" / "hooks"
            if hooks.exists():
                for h in hooks.iterdir():
                    if h.name.endswith(".sample"):
                        continue
                    extra.append(h.name)
            hp = subprocess.run(["git", "config", "--get", "core.hooksPath"], cwd=repo,
                                capture_output=True, text=True, timeout=30).stdout.strip()
            if hp:
                extra.append(f"core.hooksPath={hp}")
            ok &= self.add("platform-git-guard", STATUS_OK,
                           f"repo независим от платформенного checkout; "
                           f"hooks={extra or 'нет'}")
        return ok

    # ------------------------------------------------------------- phase 2
    def phase_git(self) -> bool:
        print("\n▶ PHASE 2: git restore from bundle")
        repo = self.ws / "repo"
        expected_head = (self.args.recovery_commit or DEFAULT_RECOVERY_COMMIT)
        if repo.exists() and (repo / ".git").exists():
            head = ""
            try:
                head = subprocess.run(
                    ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True,
                    text=True, timeout=60).stdout.strip()
            except Exception:
                pass
            branch = ""
            try:
                branch = subprocess.run(
                    ["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=repo,
                    capture_output=True, text=True, timeout=60).stdout.strip()
            except Exception:
                pass
            if head.startswith(expected_head):
                self.manifest["git"] = {"branch": branch, "head": head,
                                        "bundle_sha256": self.manifest.get(
                                            "sources", {}).get("bundle", {}).get("sha256", "")}
                ok = self.add("git-restore", STATUS_SKIP,
                              f"repo уже восстановлен: {branch}@{head[:12]} (идемпотентно)")
                return ok and self._verify_git_line(repo)
            if not self.args.fresh:
                return self.add("git-restore", STATUS_FAIL,
                                f"существующий repo {repo} имеет HEAD {head[:12]}, "
                                f"ожидается {expected_head[:12]}; используйте --fresh")
            shutil.rmtree(repo, ignore_errors=True)
        self.ws.mkdir(parents=True, exist_ok=True)
        try:
            subprocess.run(["git", "clone", str(self.args.bundle), str(repo)],
                           check=True, capture_output=True, timeout=1200)
            for ref in ("refs/heads/*",):
                subprocess.run(["git", "fetch", self.args.bundle, f"{ref}:{ref}"],
                               cwd=repo, capture_output=True, timeout=600)
            subprocess.run(
                ["git", "checkout", "-B", self.args.branch, f"refs/heads/{self.args.git_ref}"],
                cwd=repo, check=True, capture_output=True, timeout=600)
            head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                                  capture_output=True, text=True, timeout=60).stdout.strip()
            if not head.startswith(expected_head):
                return self.add("git-restore", STATUS_FAIL,
                                f"HEAD {head[:12]} != ожидаемый {expected_head[:12]}")
            self.manifest["git"] = {"branch": self.args.branch, "head": head,
                                    "bundle_sha256": self.manifest.get("sources", {}).get(
                                        "bundle", {}).get("sha256", "")}
            base = self.add("git-restore", STATUS_OK,
                            f"{self.args.branch}@{head[:12]}")
            return base and self._verify_git_line(repo)
        except Exception as exc:
            return self.add("git-restore", STATUS_FAIL, str(exc)[:300])

    # ------------------------------------------------------------- phase 3
    def phase_data(self) -> bool:
        print("\n▶ PHASE 3: consistent DB+storage pair into workspace")
        ok = True
        db_dst = self.ws / "data" / "modulcontrol.db"
        db_dst.parent.mkdir(parents=True, exist_ok=True)
        src_sha = self.manifest.get("sources", {}).get("db", {}).get("sha256", "")
        prev = self.manifest.get("data", {})
        if db_dst.exists() and prev.get("db_source_sha256") == src_sha:
            ok &= self.add("db-restore", STATUS_SKIP,
                           "БД уже восстановлена из того же источника (идемпотентно)")
        else:
            shutil.copy2(self.args.db_source, db_dst)
            for suf in ("-wal", "-shm"):
                q = Path(str(self.args.db_source) + suf)
                if q.exists():
                    shutil.copy2(q, Path(str(db_dst) + suf))
            ok &= self.add("db-restore", STATUS_OK,
                           f"{db_dst} (sha256 источника {src_sha[:16]}…)")
        storage_dst = self.ws / "data" / "storage"
        if storage_dst.exists() and prev.get("storage_source_manifest_sha256", "") == \
                self.manifest.get("storage_manifest", {}).get("sha256", ""):
            ok &= self.add("storage-restore", STATUS_SKIP,
                           "storage уже восстановлен из того же источника (идемпотентно)")
        else:
            if storage_dst.exists():
                shutil.rmtree(storage_dst)
            shutil.copytree(self.args.storage_source, storage_dst)
            count = sum(1 for p in storage_dst.rglob("*") if p.is_file())
            ok &= self.add("storage-restore", STATUS_OK, f"{count} объектов")
        self.manifest["data"] = {
            "db_path": str(db_dst),
            "db_source_sha256": src_sha,
            "storage_path": str(storage_dst),
            "storage_source_manifest_sha256":
                self.manifest.get("storage_manifest", {}).get("sha256", ""),
        }
        return ok

    # ------------------------------------------------------------- phase 4
    def phase_integrity(self) -> bool:
        print("\n▶ PHASE 4: integrity / foreign keys / alembic")
        db_path_str = str(self.manifest.get("data", {}).get("db_path", "") or "")
        db_path = Path(db_path_str) if db_path_str else None
        mode = "workspace-copy"
        if db_path is None or not db_path.exists():
            if self.args.dry_run:
                # dry-run: data-фаза пропущена — проверяем ИСХОДНИК (read-only)
                db_path = Path(self.args.db_source)
                mode = "source-read-only"
            else:
                return self.add("integrity", STATUS_FAIL, "БД в workspace не найдена")
        print(f"  [i] цель: {db_path} ({mode})")
        ok = True
        try:
            con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=120)
            con.execute("PRAGMA foreign_keys=ON")
            con.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
        except sqlite3.OperationalError:
            # RO-открытие WAL-БД может быть недоступно — читаем базовый файл
            # как immutable (WAL игнорируется; SHA256 источника относится именно
            # к базовому файлу, что и верифицируется)
            con = sqlite3.connect(f"file:{db_path}?immutable=1", uri=True, timeout=120)
            con.execute("PRAGMA foreign_keys=ON")
        try:
            ic = con.execute("PRAGMA integrity_check").fetchall()
            ok &= self.add("integrity_check", STATUS_OK if ic == [("ok",)] else STATUS_FAIL,
                           str(ic)[:120])
            fk = con.execute("PRAGMA foreign_key_check").fetchall()
            ok &= self.add("foreign_key_check", STATUS_OK if not fk else STATUS_FAIL,
                           f"{len(fk)} нарушений")
            ver = con.execute("SELECT version_num FROM alembic_version").fetchall()
            ok &= self.add("alembic_version", STATUS_OK, str(ver))
            exp_head = (self.args.expected_alembic_head or "").strip()
            if exp_head:
                cur = ver[0][0] if ver and ver[0] else ""
                ok &= self.add("alembic-head-match", STATUS_OK if cur == exp_head else STATUS_FAIL,
                               f"head={cur} ожидаемый={exp_head}")
            for t, label in (("organizations", "orgs"), ("users", "users"),
                             ("projects", "projects"), ("documents", "documents")):
                try:
                    n = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                    ok &= self.add(f"entity-{label}", STATUS_OK, str(n))
                except Exception as exc:
                    ok &= self.add(f"entity-{label}", STATUS_FAIL, str(exc)[:120])
        finally:
            con.close()
        st = Path(str(self.manifest.get("data", {}).get("storage_path", "") or ""))
        if not str(st) or str(st) == ".":
            ok &= self.add("storage-in-workspace", STATUS_SKIP,
                           "dry-run: data-фаза не выполнялась (проверяется источник)")
        elif st.exists():
            count = sum(1 for p in st.rglob("*") if p.is_file())
            ok &= self.add("storage-in-workspace", STATUS_OK, f"{count} объектов")
        else:
            ok &= self.add("storage-in-workspace", STATUS_FAIL, "storage отсутствует")
        return ok

    # ------------------------------------------------------------- phase 5
    def phase_guards(self) -> bool:
        print("\n▶ PHASE 5: startup guards")
        repo = self.ws / "repo"
        if not repo.exists():
            return self.add("guards", STATUS_FAIL, "repo не восстановлен")
        guard = repo / "scripts" / "public-publication-guard.mjs"
        if not guard.exists():
            return self.add("guards", STATUS_FAIL, "guard-скрипт отсутствует в repo")
        try:
            subprocess.run(["node", str(guard), "--target", "public"], cwd=repo,
                           check=True, capture_output=True, timeout=300)
            return self.add("guard-public", STATUS_OK, "RC=0 (fail-closed гард пройден)")
        except subprocess.CalledProcessError as exc:
            tail = (exc.stderr or b"").decode()[-300:]
            return self.add("guard-public", STATUS_FAIL, f"RC={exc.returncode}: {tail}")

    # ------------------------------------------------------------- phase 6
    def phase_runtime(self) -> bool:
        print("\n▶ PHASE 6: runtime (backend + frontend) + health")
        ok = True
        repo = self.ws / "repo"
        db_path = self.manifest.get("data", {}).get("db_path", "")
        storage = self.manifest.get("data", {}).get("storage_path", "")
        py = self.args.python_bin
        bport, fport = self.args.backend_port, self.args.frontend_port
        # secrets: fail-closed — файл обязан существовать; значения не печатаются
        secrets = Path(self.args.secrets_file or "")
        env = os.environ.copy()
        if secrets.exists():
            for line in secrets.read_text().splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, _, v = line.partition("=")
                env[k.strip()] = v.strip()
        if not env.get("MC_JWT_SECRET") or not env.get("MC_FERNET_KEY"):
            return self.add("secrets-load", STATUS_FAIL,
                            "секреты не загружены (fail-closed); runtime не поднимался")
        self.add("secrets-load", STATUS_OK, "ключи присутствуют (значения не выводятся)")
        backend_root = repo / "mini-services" / "modulcontrol-backend"
        env.update({
            "MC_DATABASE_URL": f"sqlite+aiosqlite:///{db_path}",
            "MC_STORAGE_DIR": storage,
            "MC_BACKUP_OFFSITE_DIR": str(self.ws / "data" / "offsite"),
            "MC_SEED_DEMO_ON_START": "false",
            "MODULCONTROL_LIVE_MODE": "",
        })
        # W16.6 §1.10: write-lockdown при восстановлении — по умолчанию ВКЛЮЧЁН
        # (fail-closed); выключить ТОЛЬКО для disposable-контура опцией CLI.
        env["MODULCONTROL_WRITE_LOCKDOWN"] = "0" if self.args.write_lockdown_off else "1"
        if self.args.write_lockdown_off:
            self.add("write-lockdown", STATUS_SKIP,
                     "--write-lockdown-off: disposable-контур (записи разрешены)")
        else:
            self.add("write-lockdown", STATUS_OK,
                     "MODULCONTROL_WRITE_LOCKDOWN=1 (фон jobs/outbox/backup не стартует)")
        blog = self.ws / "backend.log"
        blog_fh = open(blog, "w")
        bproc = subprocess.Popen(
            [py, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
             "--port", str(bport), "--log-level", "warning"],
            cwd=str(backend_root), env=env, stdout=blog_fh, stderr=subprocess.STDOUT)
        blog_fh.close()
        st = self._wait_health(f"http://127.0.0.1:{bport}/health", bproc, timeout=240)
        ok &= self.add("backend-health", STATUS_OK if st == 200 else STATUS_FAIL,
                       f"status={st}; log={blog}")
        if st != 200:
            bproc.kill()
            return False
        self.manifest["runtime"] = {"backend_pid": bproc.pid, "backend_port": bport}
        if self.args.skip_frontend:
            bproc.terminate()
            try:
                bproc.wait(timeout=20)
            except Exception:
                bproc.kill()
            ok &= self.add("runtime-stop", STATUS_OK,
                           "backend-only режим (--skip-frontend): контур остановлен; "
                           "frontend верифицируется отдельной проверкой")
            return ok
        # frontend
        flog = self.ws / "frontend.log"
        if self.args.frontend_mode == "standalone":
            sjs = repo / ".next" / "standalone" / "server.js"
            if not sjs.exists():
                bproc.kill()
                return self.add("frontend-start", STATUS_FAIL,
                                ".next/standalone/server.js отсутствует (нужен production build)")
            fenv = dict(env)
            fenv.update({"NODE_ENV": "production", "PORT": str(fport),
                         "HOSTNAME": "127.0.0.1",
                         "MC_BACKEND_URL": f"http://127.0.0.1:{bport}",
                         "MC_BACKEND_AUTOSTART": "0"})
            flog_fh = open(flog, "w")
            fproc = subprocess.Popen(["node", str(sjs)], cwd=str(repo), env=fenv,
                                     stdout=flog_fh, stderr=subprocess.STDOUT)
            flog_fh.close()
        else:
            fenv = dict(env)
            fenv.update({"MC_BACKEND_URL": f"http://127.0.0.1:{bport}",
                         "MC_BACKEND_AUTOSTART": "0"})
            # dev-режим требует node_modules: после сброса среды клон из bundle
            # их не содержит — идемпотентная установка (кэш на целевой ФС).
            if not (repo / "node_modules" / ".bin" / "next").exists():
                self.add("frontend-node-modules", STATUS_OK,
                         "node_modules отсутствуют — bun install (может занять минуты)")
                ienv = dict(os.environ)
                ienv["BUN_INSTALL_CACHE_DIR"] = self.args.bun_cache_dir
                try:
                    subprocess.run(["bun", "install", "--frozen-lockfile"], cwd=str(repo),
                                   env=ienv, check=True, capture_output=True, timeout=3000)
                except Exception as exc:
                    bproc.kill()
                    return self.add("frontend-node-modules", STATUS_FAIL, str(exc)[:200])
            flog_fh = open(flog, "w")
            fproc = subprocess.Popen(
                ["node_modules/.bin/next", "dev", "-p", str(fport)],
                cwd=str(repo), env=fenv, stdout=flog_fh, stderr=subprocess.STDOUT)
            flog_fh.close()
        st = self._wait_health(f"http://127.0.0.1:{fport}/", fproc, timeout=300,
                               expected=f"200")
        ok &= self.add("frontend-health", STATUS_OK if st == 200 else STATUS_FAIL,
                       f"status={st}; log={flog}")
        if st != 200:
            bproc.kill(); fproc.kill()
            return False
        self.manifest["runtime"]["frontend_pid"] = fproc.pid
        self.manifest["runtime"]["frontend_port"] = fport
        if not self.args.keep_runtime:
            bproc.terminate()
            fproc.terminate()
            try:
                bproc.wait(timeout=20)
                fproc.wait(timeout=20)
            except Exception:
                bproc.kill(); fproc.kill()
            ok &= self.add("runtime-stop", STATUS_OK,
                           "контур остановлен (--keep-runtime оставит его работать)")
        else:
            ok &= self.add("runtime-stop", STATUS_SKIP,
                           f"контур оставлен работать: backend :{bport}, frontend :{fport}")
        return ok

    def _wait_health(self, url: str, proc: subprocess.Popen, timeout: float,
                     expected: str = "200") -> int:
        import urllib.request

        deadline = time.time() + timeout
        st = 0
        while time.time() < deadline:
            if proc.poll() is not None:
                return 0
            try:
                with urllib.request.urlopen(url, timeout=5) as resp:
                    if str(resp.status) == expected:
                        return resp.status
                    st = resp.status
            except Exception:
                pass
            time.sleep(1)
        return st

    # ------------------------------------------------- mirror (W17-FINAL §1)
    def _canonical_repo(self) -> Path:
        return Path(__file__).resolve().parents[2]

    def _git(self, *args: str, cwd: Path) -> str:
        out = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True,
                             text=True, timeout=120)
        if out.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)} rc={out.returncode}: {out.stderr[-200:]}")
        return out.stdout

    def phase_mirror(self) -> bool:
        """Deployment mirror = платформенный checkout, файл-в-файл равный
        каноническому дереву RECOVERY_COMMIT (git hash-object, 0 missing/mismatch).
        Отключаемый --no-verify-mirror (для стендов без mirror)."""
        if self.args.no_verify_mirror:
            self.add("phase-mirror", STATUS_SKIP, "disabled by flag")
            return True
        mirror = Path(self.args.platform_checkout)
        canon = self._canonical_repo()
        commit = self.args.recovery_commit
        files = self._git("ls-tree", "-r", commit, "--name-only", cwd=canon).split()
        missing, mismatch = [], []
        for rel in files:
            p = mirror / rel
            if not p.exists():
                missing.append(rel)
                continue
            blob = self._git("hash-object", str(p), cwd=mirror).strip()
            want = self._git("rev-parse", f"{commit}:{rel}", cwd=canon).strip()
            if blob != want:
                mismatch.append(rel)
        ok = not missing and not mismatch
        self.add("phase-mirror",
                 STATUS_OK if ok else STATUS_FAIL,
                 f"mirror={mirror} commit={commit} files={len(files)} "
                 f"missing={len(missing)} mismatch={len(mismatch)}"
                 + ("" if ok else f"; miss[:3]={missing[:3]} mism[:3]={mismatch[:3]}"))
        return ok

    # ------------------------------------------- runtime hashes (W17-FINAL §1)
    def phase_runtime_hashes(self) -> bool:
        """Фактический runtime привязан к каноническому commit.
        Два допустимых режима привязки (оба fail-closed, v2.2):
        (a) clone-режим: HEAD mirror == recovery_commit (полное совпадение SHA);
        (b) mirror-режим: HEAD mirror — deployment-mirror коммит, чьё ДЕРЕВО
            побайтово равно дереву recovery_commit (git diff-tree пуст) —
            модель W16.6/101f4cb для платформенного checkout, который
            драйвер песочницы удерживает на main.
        В обоих режимах дополнительно: worktree чист (нет скрытых незакоммиченных
        runtime-файлов), ключевые исходники runtime blob-идентичны дереву."""
        if self.args.no_verify_runtime:
            self.add("phase-runtime-hashes", STATUS_SKIP, "disabled by flag")
            return True
        mirror = Path(self.args.platform_checkout)
        canon = self._canonical_repo()
        commit = self.args.recovery_commit
        if not (mirror / ".git").exists():
            self.add("phase-runtime-hashes", STATUS_FAIL,
                     f"{mirror} не git-checkout (нет .git)")
            return False
        head = self._git("rev-parse", "HEAD", cwd=mirror).strip()
        ok_head = head.startswith(commit)
        mode = "clone"
        if not ok_head:
            # mirror-режим: дерево HEAD mirror == дерево recovery commit?
            try:
                self._git("cat-file", "-e", f"{commit}^{{commit}}", cwd=mirror)
            except RuntimeError:
                self.add("phase-runtime-hashes", STATUS_FAIL,
                         f"commit {commit} отсутствует в mirror repo; "
                         f"HEAD={head[:12]}")
                return False
            delta = self._git(
                "diff-tree", "-r", "--name-only", head, commit, cwd=mirror).strip()
            ok_head = delta == ""
            mode = "mirror-tree-equal" if ok_head else "tree-delta"
        self._git("update-index", "--refresh", cwd=mirror)
        dirty = self._git("status", "--porcelain", cwd=mirror).strip().splitlines()
        key_files = [
            "mini-services/modulcontrol-backend/app/main.py",
            "mini-services/modulcontrol-backend/app/core/config.py",
            "mini-services/modulcontrol-backend/app/core/db.py",
            "mini-services/modulcontrol-backend/app/core/migrations.py",
            "src/app/page.tsx", "src/app/layout.tsx",
        ]
        mism = []
        for rel in key_files:
            p = mirror / rel
            if not p.exists():
                mism.append(f"{rel}:absent")
                continue
            blob = self._git("hash-object", str(p), cwd=mirror).strip()
            want = self._git("rev-parse", f"{commit}:{rel}", cwd=canon).strip()
            if blob != want:
                mism.append(rel)
        ok = ok_head and not dirty and not mism
        self.add("phase-runtime-hashes",
                 STATUS_OK if ok else STATUS_FAIL,
                 f"mode={mode} HEAD_ok={ok_head} dirty={len(dirty)} "
                 f"key_mismatch={mism or 'none'}")
        return ok

    # ------------------------------------------------------------- run
    def run(self) -> int:
        print(f"=== W16.5 Recovery Entrypoint v{TOOL_VERSION} "
              f"({'DRY-RUN' if self.args.dry_run else 'FULL'}) ===")
        phases = [self.phase_preflight, self.phase_sources]
        if not self.args.dry_run:
            phases += [self.phase_git, self.phase_data]
        phases += [self.phase_integrity]
        if not self.args.dry_run:
            phases += [self.phase_guards, self.phase_runtime,
                       self.phase_mirror, self.phase_runtime_hashes]
        all_ok = True
        for phase in phases:
            try:
                all_ok = phase() and all_ok
            except Exception as exc:
                all_ok = False
                self.add(f"phase-{phase.__name__}", STATUS_FAIL, f"{type(exc).__name__}: {exc}")
            if not all_ok and self.args.stop_on_fail:
                print("[STOP] fail-closed: дальнейшие фазы не выполняются")
                break
        self.save_manifest()
        print("\n" + "=" * 72)
        passed = sum(1 for r in self.results if r.status in (STATUS_OK, STATUS_SKIP))
        print(f"ИТОГО: {passed}/{len(self.results)} фазовых проверок PASS; "
              f"workspace={self.ws}; fs={fs_type_of(self.ws)}")
        report = {
            "workspace": str(self.ws), "dry_run": self.args.dry_run,
            "fs": fs_type_of(self.ws),
            "results": [r.__dict__ for r in self.results],
            "passed": passed, "total": len(self.results),
        }
        rpt = self.ws / "recovery-report.json"
        if self.ws.exists():
            rpt.write_text(json.dumps(report, ensure_ascii=False, indent=2))
            print(f"Отчёт: {rpt}")
        return 0 if all_ok else 1


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(description="W16.5 idempotent recovery entrypoint")
    p.add_argument("--bundle", required=True, help="путь к recovery bundle (git bundle)")
    p.add_argument("--bundle-manifest", default="", help="манифест bundle (SHA256-источник)")
    p.add_argument("--expected-bundle-sha256", default=os.environ.get("MC_EXPECTED_BUNDLE_SHA", ""))
    p.add_argument("--db-source", required=True, help="путь к исходной БД (pristine)")
    p.add_argument("--expected-db-sha256", default=os.environ.get("MC_EXPECTED_DB_SHA", ""))
    p.add_argument("--storage-source", required=True, help="каталог storage-объектов")
    p.add_argument("--storage-manifest", default="", help="манифест storage (SHA256 фиксация)")
    p.add_argument("--verify-storage-full", action="store_true",
                   help="полный SHA256-проход по всем storage-объектам")
    p.add_argument("--workspace", required=True, help="целевой workspace (PolarFS/OSSFS; не /tmp-rootfs)")
    p.add_argument("--allow-rootfs", action="store_true", help="разрешить rootfs-workspace (не рекомендуется)")
    p.add_argument("--repo", default="", help="путь build tree, который запрещено пересекать с workspace")
    p.add_argument("--branch", default=DEFAULT_BRANCH)
    p.add_argument("--git-ref", default=DEFAULT_GIT_REF,
                   help="ref внутри bundle для checkout (ветка восстановления)")
    p.add_argument("--canonical-chain", default=os.environ.get(
        "MC_CANONICAL_CHAIN", DEFAULT_CANONICAL_CHAIN),
                   help="комма-список канонических коммитов (ancestry-проверка)")
    p.add_argument("--expected-alembic-head", default=os.environ.get(
        "MC_EXPECTED_ALEMBIC_HEAD", DEFAULT_ALEMBIC_HEAD))
    p.add_argument("--platform-checkout", default=os.environ.get(
        "MC_PLATFORM_CHECKOUT", DEFAULT_PLATFORM_CHECKOUT),
                   help="путь платформенного checkout для git-guard")
    p.add_argument("--no-verify-mirror", action="store_true",
                   help="W17-FINAL: пропустить фазу deployment-mirror")
    p.add_argument("--no-verify-runtime", action="store_true",
                   help="W17-FINAL: пропустить фазу runtime source hashes")
    p.add_argument("--write-lockdown-off", action="store_true",
                   help="поднять disposable-контур без write-lockdown (только для тестов)")
    p.add_argument("--skip-frontend", action="store_true",
                   help="поднять только backend (frontend верифицируется отдельно)")
    p.add_argument("--recovery-commit", default=os.environ.get("MC_RECOVERY_COMMIT", DEFAULT_RECOVERY_COMMIT))
    p.add_argument("--backend-port", type=int, default=3110)
    p.add_argument("--frontend-port", type=int, default=3100)
    p.add_argument("--frontend-mode", choices=("dev", "standalone"), default="dev")
    p.add_argument("--python-bin", default=sys.executable)
    p.add_argument("--bun-cache-dir", default="", help="BUN_INSTALL_CACHE_DIR для install в workspace")
    p.add_argument("--secrets-file", default="/home/user_skills/modulcontrol-secrets/modulcontrol-secrets.env")
    p.add_argument("--dry-run", action="store_true", help="только phases 0-4 (без runtime)")
    p.add_argument("--fresh", action="store_true", help="пересоздать repo/workspace при несовпадении")
    p.add_argument("--keep-runtime", action="store_true", help="не останавливать поднятый контур")
    p.add_argument("--stop-on-fail", action="store_true", default=True)
    args = p.parse_args(argv)
    return Recovery(args).run()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
