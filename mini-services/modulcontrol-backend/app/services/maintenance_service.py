"""Maintenance (P1-10, P1.6-4): backup / retention / offsite / log rotation.

«backup.sh существует» — не доказательство production readiness. Минимум,
реализованный здесь и проверяемый тестом:
  - РАСПИСАНИЕ: ежедневная задача воркера (app/workers/scheduler.py,
    daily maintenance: backup → retention → offsite → log rotation);
  - BACKUP: онлайн-снапшот SQLite (sqlite3 Connection.backup — консистентный
    без остановки бэкенда) в data/backups/modulcontrol-<ts>.db;
  - P1.6-4 FULL BACKUP: DB + файловое хранилище ВМЕСТЕ (data/backups/full/
    modulcontrol-full-<ts>/{database.db, storage.tar.gz, manifest.json}) —
    восстановимое состояние MODULCONTROL, а не только БД;
  - RETENTION: хранятся последние KEEP_BACKUPS бэкапов, старые удаляются
    (по mtime), факт удаления фиксируется в результате;
  - OFFSITE: копия последнего бэкапа во вторую директорию (MC_BACKUP_OFFSITE_DIR,
    по умолчанию /home/z/my-project/offsite-backups) — носитель, отличный от
    основного диска данных; для боевого развёртывания — та же функция с
    MC_BACKUP_OFFSITE_DIR, смонтированным на внешний bucket/rsync-target;
  - RESTORE: scripts/restore_db.sh <файл-бэкапа> — проверка integrity_check
    бэкапа, safety-копия текущей БД, замена файла, повторная integrity_check;
    P1.6-4: scripts/restore_full.sh <full-backup-dir> <target-dir> — ИЗОЛИРОВАННОЕ
    восстановление DB+FILES (никогда не трогает живые пути);
  - LOG ROTATION: /home/z/my-project/dev.log (и логи backend) — при превышении
    MAX_LOG_BYTES сжимается в archive (gzip, копируются последние KEEP_LOGS),
    исходник обнуляется (copytruncate — открытые fd процесса остаются валидны).
"""
from __future__ import annotations

import gzip
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import tarfile
import time
from datetime import datetime
from pathlib import Path

from app.core.config import STORAGE_DIR, settings
from app.core.offsite import (  # noqa: E402 — PERSISTENCE R2 Этап 2: durable-резолюция
    STATUS_DURABLE_UNAVAILABLE,
    get_offsite_resolution,
)
from app.services import backup_verifier
from app.services import storage_guard  # noqa: E402 — stdlib-only, без config (SIH-1)

logger = logging.getLogger("modulcontrol.maintenance")

BACKUP_DIR = Path(settings.storage_dir).parent / "backups"  # data/backups
FULL_BACKUP_DIR = BACKUP_DIR / "full"  # data/backups/full — P1.6-4 DB+FILES
# P1-10/policy: БД ~250 МБ — ретенция сбалансирована с размером диска песочницы;
# для боевого развёртывания с внешним хранилищем увеличить KEEP_BACKUPS
KEEP_BACKUPS = 3
KEEP_OFFSITE = 2
MAX_LOG_BYTES = 100 * 1024 * 1024  # 100 МБ
KEEP_LOG_ARCHIVES = 5
DEFAULT_LOG_PATH = "/home/z/my-project/dev.log"

# --- Харденинг 11.10.2026 (инцидент: offsite закопировал schema-only пустую БД) ---
# Стандартное имя root/offsite-бэкапа: modulcontrol-YYYYMMDD-HHMMSS.db.
# Всё остальное (modulcontrol-fake-8.db и прочий мусор от старых неизолированных
# тестов) ИСКЛЮЧАЕТСЯ из отбора/ретенции, но не удаляется молча.
BACKUP_NAME_RE = re.compile(r"^modulcontrol-\d{8}-\d{6}\.db$")
# Offsite считается устаревшим (BACKUP_STALE) если новее этого нет:
DEFAULT_OFFSITE_MAX_AGE_H = 48.0
# Копирование не начинается при свободном месте меньше этого (МБ) —
# и в этом случае НИЧЕГО не удаляется.
DEFAULT_MIN_FREE_MB = 512

# PERSISTENCE R2 (Этап 2): OFFSITE_DIR резолвится по зафиксированному приоритету
# (system_env → .env → durable-fallback /home/sync/modulcontrol-offsite →
# local <data>/offsite-local со статусом DURABLE_OFFSITE_UNAVAILABLE).
# Существующие конфигурации (в т.ч. тестовые MC_BACKUP_OFFSITE_DIR) сохраняют
# прежнее поведение через приоритет п.1/п.2.
_OFFSITE_RESOLUTION = get_offsite_resolution(settings)
OFFSITE_DIR = Path(_OFFSITE_RESOLUTION.path)

# SIH-1 (15.10.2026): импорт-тайм гард изоляции файлового хранилища.
# В помеченном (MODULCONTROL_TEST_STORAGE_ROOT) тестовом процессе проверяет
# канонические resolved-пути storage/backups/full/offsite и отказает ДО
# любых файловых операций; в живом режиме (без маркера) — no-op (None).
storage_guard.enforce_module_paths(storage_dir=STORAGE_DIR, offsite_dir=OFFSITE_DIR)


def create_backup(reason: str = "scheduled") -> dict:
    """Консистентный онлайн-снапшот БД (sqlite3 backup API).

    timeout=30: бэкап живёт с работающим воркером — он обязан дождаться
    коротких транзакций (heartbeat/события), а не падать «database is locked».
    """
    storage_guard.assert_write_path(BACKUP_DIR, "create_backup")  # SIH-1: гард до записи
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = BACKUP_DIR / f"modulcontrol-{ts}.db"
    db_path = Path(settings.database_url.replace("sqlite+aiosqlite:///", ""))
    src = sqlite3.connect(str(db_path), timeout=30)
    dst = sqlite3.connect(str(dest), timeout=30)
    try:
        src.backup(dst)
        integrity = dst.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        dst.close()
        src.close()
    result = {"file": str(dest), "size_bytes": dest.stat().st_size,
              "integrity": integrity, "reason": reason}
    if integrity != "ok":
        dest.unlink(missing_ok=True)
        raise RuntimeError(f"Backup integrity_check failed: {integrity}")
    logger.info("maintenance_backup_created", extra={"props": result})
    return result


# ------------------------------------------------------------ P1.6-4: FULL backup (DB + FILES)

def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


BACKUP_ENCRYPTION_ALGO = "FERNET_AES128CBC_HMAC"
_BACKUP_ENCRYPT_MAX_BYTES = 512 * 1024 * 1024  # in-memory Fernet: guard от неограниченных файлов


def _resolve_backup_encryption_key(explicit_key: str | None = None) -> str | None:
    """R-13-056: ключ шифрования бэкапа — env MC_BACKUP_ENCRYPTION_KEY или явный аргумент.

    Default OFF: ключ пустой → plaintext-конвейер без изменений (совместимость).
    """
    key = explicit_key or getattr(settings, "backup_encryption_key", "")
    return key or None


def _fernet_encrypt_file(src: Path, key: str) -> Path:
    """Шифровать файл Fernet'ом (AES-128-CBC + HMAC) → <имя>.enc; исходник удаляется."""
    if src.stat().st_size > _BACKUP_ENCRYPT_MAX_BYTES:
        raise RuntimeError(
            f"backup artifact {src.name} слишком велик для in-memory шифрования "
            f"({src.stat().st_size} > {_BACKUP_ENCRYPT_MAX_BYTES}); потоковый режим — следующий шаг")
    from cryptography.fernet import Fernet

    token = Fernet(key.encode()).encrypt(src.read_bytes())
    dst = src.with_name(src.name + ".enc")
    dst.write_bytes(token)
    src.unlink()  # plaintext артефакт не остаётся рядом с шифртекстом
    return dst


def _fernet_decrypt_file(src: Path, dst: Path, key: str) -> None:
    from cryptography.fernet import Fernet, InvalidToken

    try:
        plain = Fernet(key.encode()).decrypt(src.read_bytes())
    except InvalidToken as exc:  # неверный ключ/повреждённый шифртекст — fail-closed
        raise RuntimeError(f"Расшифровка {src.name} не удалась: неверный ключ или повреждённый архив") from exc
    dst.write_bytes(plain)


# F2b (28.10.2026): финансовый снимок и схема в манифесте полного бэкапа.
# Таблица → (числовая колонка, ключ суммы, включать ли count). Отсутствующая
# колонка честно фиксируется как {"missing_column": ...} — манифест описывает
# КОПИЮ, а не ожидания схемы (T3f).
_FINANCIAL_SNAPSHOT_TABLES = (
    ("quotes", "total", "sum_total", True),
    ("purchase_orders", "total", "sum_total", False),
    ("contracts", "total", "sum_total", False),
    ("acts", "amount", "sum_amount", False),
    ("revenues", "amount", "sum_amount", False),
)


def _manifest_introspection(db_copy: Path) -> dict:
    """F2b: schema_revision + financial + document_versions_count из КОПИИ БД.

    Read-only sqlite3 по файлу копии (до возможного шифрования). Любая таблица
    может отсутствовать (свежая схема) — просто пропускается; отсутствующая
    колонка декларируется честно (missing_column)."""
    out: dict = {"schema_revision": [], "document_versions_count": 0, "financial": {}}
    try:
        con = sqlite3.connect(f"file:{db_copy}?mode=ro", uri=True)
    except sqlite3.Error:
        return out
    try:
        rows = con.execute("SELECT version_num FROM alembic_version").fetchall()
        out["schema_revision"] = [r[0] for r in rows]
        trow = con.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='table' AND name='document_versions'").fetchone()
        if trow and trow[0]:
            out["document_versions_count"] = con.execute(
                "SELECT count(*) FROM document_versions").fetchone()[0]
        fin: dict = {}
        for table, column, sum_key, with_count in _FINANCIAL_SNAPSHOT_TABLES:
            exists = con.execute(
                "SELECT count(*) FROM sqlite_master WHERE type='table' AND name=?",
                (table,)).fetchone()[0]
            if not exists:
                continue
            cols = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
            if column not in cols:
                fin[table] = {"missing_column": column}
                continue
            entry: dict = {}
            if with_count:
                entry["count"] = con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            entry[sum_key] = con.execute(
                f"SELECT COALESCE(SUM({column}),0) FROM {table}").fetchone()[0]
            fin[table] = entry
        out["financial"] = fin
    except sqlite3.Error:
        # честный деградировавший снимок лучше падения бэкапа
        pass
    finally:
        con.close()
    return out


def create_full_backup(reason: str = "scheduled", encryption_key: str | None = None) -> dict:
    """P1.6-4: восстановимое состояние MODULCONTROL = DB + файловое хранилище ВМЕСТЕ.

    data/backups/full/modulcontrol-full-<ts>/
      database.db      — онлайн-снапшот SQLite (backup API, integrity ok)
      storage.tar.gz   — полное файловое хранилище (загрузки/версии/evidence)
      manifest.json    — sha256 обоих артефактов + количество файлов/байт

    W14 Block G (R-13-056): при заданном ключе (encryption_key или env
    MC_BACKUP_ENCRYPTION_KEY) артефакты шифруются Fernet'ом и ПЛАНТЕКСТ НЕ
    ОСТАЁТСЯ: database.db.enc / storage.tar.gz.enc, manifest фиксирует
    encryption.enabled + sha256 ШИФРТЕКСТОВ. Default OFF — существующий
    restore-конвейер (scripts/restore_full.sh) не меняется.
    """
    storage_guard.assert_write_path(FULL_BACKUP_DIR, "create_full_backup")  # SIH-1
    FULL_BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest_dir = FULL_BACKUP_DIR / f"modulcontrol-full-{ts}"
    # ACC-FIX5 (финальная приёмка): ts имеет секундное разрешение; ручной бэкап
    # и тик планировщика в одну секунду (например после перезапуска контура)
    # дважды mkdir одну директорию → FileExistsError и аварийный след вместо
    # бэкапа. Коллизионная устойчивость: свободное имя с суффиксом.
    suffix = 2
    while dest_dir.exists():
        dest_dir = FULL_BACKUP_DIR / f"modulcontrol-full-{ts}-{suffix}"
        suffix += 1
    dest_dir.mkdir(parents=True)

    db_path = Path(settings.database_url.replace("sqlite+aiosqlite:///", ""))
    db_dest = dest_dir / "database.db"
    src = sqlite3.connect(str(db_path), timeout=30)
    dst = sqlite3.connect(str(db_dest), timeout=30)
    try:
        src.backup(dst)
        integrity = dst.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        dst.close()
        src.close()
    if integrity != "ok":
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise RuntimeError(f"Full backup integrity_check failed: {integrity}")

    tar_dest = dest_dir / "storage.tar.gz"
    file_count = 0
    with tarfile.open(tar_dest, "w:gz") as tar:
        for f in sorted(STORAGE_DIR.rglob("*")):
            if f.is_file():
                tar.add(str(f), arcname=str(f.relative_to(STORAGE_DIR)))
                file_count += 1

    manifest = {
        "created_at": datetime.utcnow().isoformat() + "Z",
        "reason": reason,
        "database": {"sha256": _sha256_file(db_dest), "size_bytes": db_dest.stat().st_size,
                     "integrity": integrity},
        "storage": {"sha256": _sha256_file(tar_dest), "size_bytes": tar_dest.stat().st_size,
                    "file_count": file_count},
        "app_version": settings.app_version,
        "encryption": {"enabled": False},
        # F2b: интроспекция копии (схема + финансовый снимок + счётчик версий)
        **_manifest_introspection(db_dest),
    }
    key = _resolve_backup_encryption_key(explicit_key=encryption_key)
    if key:
        # R-13-056: шифруем ПОСЛЕ подсчёта sha plaintext (в манифест попадает
        # sha шифртекста + sha расшифрованного содержимого для DR-верификации);
        # plaintext удаляется вместе с шифрованием.
        db_plain_sha = manifest["database"]["sha256"]
        tar_plain_sha = manifest["storage"]["sha256"]
        db_enc = _fernet_encrypt_file(db_dest, key)
        tar_enc = _fernet_encrypt_file(tar_dest, key)
        manifest["encryption"] = {"enabled": True, "algorithm": BACKUP_ENCRYPTION_ALGO}
        manifest["database"] = {"file": db_enc.name, "sha256": _sha256_file(db_enc),
                                "decrypted_sha256": db_plain_sha,
                                "size_bytes": db_enc.stat().st_size,
                                "integrity": integrity}
        manifest["storage"] = {"file": tar_enc.name, "sha256": _sha256_file(tar_enc),
                               "decrypted_sha256": tar_plain_sha,
                               "size_bytes": tar_enc.stat().st_size,
                               "file_count": file_count}
    (dest_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    result = {"dir": str(dest_dir), "db_bytes": manifest["database"]["size_bytes"],
              "storage_bytes": manifest["storage"]["size_bytes"],
              "file_count": file_count, "integrity": integrity, "reason": reason,
              "encrypted": bool(key)}
    logger.info("maintenance_full_backup_created", extra={"props": result})
    return result


def decrypt_full_backup(backup_dir: str | Path, target_dir: str | Path,
                        encryption_key: str | None = None) -> dict:
    """R-13-056/058: расшифровка full-backup в целевую директорию (restore-шаг DR).

    Для plaintext-бэкапов (encryption.enabled=False) — копия артефактов; для
    зашифрованных — Fernet-расшифровка database.db.enc/storage.tar.gz.enc с
    проверкой sha256 по манифесту. Ничего не пишет в живой контур: только target_dir.
    """
    bdir = Path(backup_dir)
    target = Path(target_dir)
    target.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((bdir / "manifest.json").read_text(encoding="utf-8"))
    enc = manifest.get("encryption") or {}
    out: dict = {"target": str(target), "encrypted": bool(enc.get("enabled")),
                 "verified": {}}
    key = _resolve_backup_encryption_key(explicit_key=encryption_key) if enc.get("enabled") else None
    db_name = (manifest.get("database") or {}).get("file") or "database.db"
    tar_name = (manifest.get("storage") or {}).get("file") or "storage.tar.gz"
    db_src, tar_src = bdir / db_name, bdir / tar_name
    db_dst, tar_dst = target / "database.db", target / "storage.tar.gz"
    if db_src.exists():
        if key:
            _fernet_decrypt_file(db_src, db_dst, key)
        else:
            shutil.copyfile(db_src, db_dst)
        expected_db = (manifest.get("database") or {}).get("decrypted_sha256") \
            or (manifest.get("database") or {}).get("sha256")
        out["verified"]["database"] = _sha256_file(db_dst) == expected_db
    if tar_src.exists():
        if key:
            _fernet_decrypt_file(tar_src, tar_dst, key)
        else:
            shutil.copyfile(tar_src, tar_dst)
        expected_tar = (manifest.get("storage") or {}).get("decrypted_sha256") \
            or (manifest.get("storage") or {}).get("sha256")
        out["verified"]["storage"] = _sha256_file(tar_dst) == expected_tar
    return out


def full_retention(keep: int | None = None, full_dir: str | Path | None = None,
                   min_size: int = backup_verifier.MIN_REASONABLE_SIZE) -> dict:
    """Ретенция полных бэкапов (DB+FILES): слоты keep заполняют ПРОВЕРЕННЫЕ копии.

    Правило (11.10.2026): keep-слоты занимают подтвержденные (sha+integrity+
    содержимое) копии — новейшие; всё вне keep-set удаляется (повреждённые —
    свободно); если проверенных нет — НИЧЕГО не удаляется (protected), чтобы
    не ухудшить ситуацию.
    """
    keep = keep or settings.keep_full_backups
    root = Path(full_dir) if full_dir else FULL_BACKUP_DIR
    storage_guard.assert_write_path(root, "full_retention")  # SIH-1: гард до удаления
    fulls = sorted(root.glob("modulcontrol-full-*"),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    verified: dict[str, bool] = {}
    for d in fulls:
        verified[d.name] = _full_backup_is_verified(d, min_size=min_size)
    removed: list[str] = []
    protected: list[str] = []
    verified_list = [d for d in fulls if verified[d.name]]
    if not verified_list:
        protected = [d.name for d in fulls]  # проверенных нет — ничего не удаляем
    else:
        keep_set = {d.name for d in verified_list[:keep]}
        if not keep_set:
            keep_set = {verified_list[0].name}
            protected.append(verified_list[0].name)
        for d in fulls:
            if d.name in keep_set:
                continue
            shutil.rmtree(d, ignore_errors=True)
            removed.append(d.name)
    if removed:
        logger.info("maintenance_full_retention", extra={"props": {"removed": removed}})
    return {"kept": len(fulls) - len(removed), "removed": removed,
            "protected": protected}


def _full_backup_is_verified(bdir: Path, min_size: int = backup_verifier.MIN_REASONABLE_SIZE) -> bool:
    """Быстрая проверка full backup: манифест-sha database.db + integrity + ядро данных.

    W14 Block G (R-13-056): зашифрованные бэкапы проверяются по sha256 ШИФРТЕКСТА
    (манифест фиксирует sha шифртекста); DB-integrity невозможна без расшифровки —
    она выполняется на restore-шаге (decrypt_full_backup → integrity_check).
    """
    try:
        manifest = json.loads((bdir / "manifest.json").read_text(encoding="utf-8"))
        enc = (manifest.get("encryption") or {}).get("enabled")
        db_file = bdir / ((manifest.get("database") or {}).get("file") or "database.db")
        if not db_file.exists():
            return False
        if manifest.get("database", {}).get("sha256") != _sha256_file(db_file):
            return False
        if enc:
            return True  # sha шифртекста сошёлся; integrity — на decrypt-шаге
        return backup_verifier.verify_sqlite_copy(db_file, min_size=min_size)["status"] == "BACKUP_OK"
    except (json.JSONDecodeError, OSError, KeyError):
        return False


def verify_full_backup(backup_dir: str | Path, live_db_path: str | Path | None = None) -> dict:
    """P1.6-4 Integrity: checksums по манифесту + DB integrity + DB/file references.

    Проверяет (по восстановленной копии БД, не по живой):
    - sha256 database.db и storage.tar.gz совпадают с manifest.json;
    - PRAGMA integrity_check = ok;
    - orphan FILES: файлы хранилища, на которые не ссылается ни одна document_version;
    - orphan DB RECORDS: document_version, указывающие на отсутствующий файл.
    Активные бизнес-документы не модифицируются — только чтение.
    """
    bdir = Path(backup_dir)
    manifest = json.loads((bdir / "manifest.json").read_text(encoding="utf-8"))
    problems: list[str] = []

    # W16-C: зашифрованные бэкапы (R-13-056) — расшифровка во временный каталог
    # перед сверкой (планировщик запускает verify в изолированном контексте).
    check_dir = bdir
    encryption = manifest.get("encryption") or {}
    if encryption.get("enabled"):
        import tempfile as _tempfile

        key = _resolve_backup_encryption_key()
        if not key:
            return {"db_sha256_ok": False, "tar_sha256_ok": False, "integrity": "unknown",
                    "file_count": 0, "orphan_files": [], "orphan_records": [],
                    "problems": ["encrypted backup: ключ шифрования недоступен (BACKUP_ENCRYPTION_KEY)"]}
        check_dir = Path(_tempfile.mkdtemp(prefix="mc-verify-dec-"))
        try:
            for src_name, meta in (("database.db", manifest["database"]),
                                   ("storage.tar.gz", manifest["storage"])):
                enc_name = meta.get("file") or src_name
                _fernet_decrypt_file(bdir / enc_name, check_dir / src_name, key)
        except Exception as exc:  # noqa: BLE001 — неверный ключ/битый шифртекст
            problems.append(f"decryption failed: {type(exc).__name__}")

    db_ok = _sha256_file(check_dir / "database.db") == manifest["database"].get(
        "decrypted_sha256", manifest["database"]["sha256"])
    tar_ok = _sha256_file(check_dir / "storage.tar.gz") == manifest["storage"].get(
        "decrypted_sha256", manifest["storage"]["sha256"])
    if not db_ok:
        problems.append("database.db sha256 mismatch")
    if not tar_ok:
        problems.append("storage.tar.gz sha256 mismatch")

    con = sqlite3.connect(str(check_dir / "database.db"))
    try:
        integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            problems.append(f"db integrity_check: {integrity}")
        referenced = {row[0] for row in con.execute(
            "SELECT storage_key FROM document_versions WHERE storage_key IS NOT NULL")}
    finally:
        con.close()

    # file list из tar (без распаковки)
    tar_files: set[str] = set()
    with tarfile.open(check_dir / "storage.tar.gz", "r:gz") as tar:
        for m in tar.getmembers():
            if m.isfile():
                tar_files.add(m.name)
    if len(tar_files) != manifest["storage"]["file_count"]:
        problems.append(f"file_count mismatch: tar={len(tar_files)} manifest={manifest['storage']['file_count']}")

    seed_prefix = "seed/"  # seed-файлы могут быть частью поставки; считаем их легальными
    orphan_files = sorted(f for f in tar_files
                          if f not in referenced and not f.startswith(seed_prefix))
    orphan_records = sorted(r for r in referenced
                            if r not in tar_files and not r.startswith("http") and not r.startswith("/"))
    return {"db_sha256_ok": db_ok, "tar_sha256_ok": tar_ok, "integrity": integrity,
            "file_count": len(tar_files), "orphan_files": orphan_files,
            "orphan_files_count": len(orphan_files),
            "orphan_db_records": orphan_records,
            "orphan_db_records_count": len(orphan_records),
            "problems": problems}


def restore_full_backup(backup_dir: str | Path, target_dir: str | Path) -> dict:
    """P1.6-4 Restore: ИЗОЛИРОВАННОЕ восстановление DB + FILES в target_dir.

    Никогда не трогает живые пути: DATABASE_URL/STORAGE_DIR остаются нетронуты.
    target_dir/database.db + target_dir/storage/<полное дерево хранилища>.
    Возвращает checksums восстановленных артефактов (для сравнения с манифестом).
    """
    bdir = Path(backup_dir)
    tgt = Path(target_dir)
    # SIH-1: цель restore — явный путь; гард разрешает нейтральные пути вне
    # live-sentinel'ов и отказывает до записи при попадании в живой контур.
    storage_guard.assert_write_path(tgt, "restore_full_backup")
    tgt.mkdir(parents=True, exist_ok=True)
    db_dest = tgt / "database.db"
    shutil.copy2(bdir / "database.db", db_dest)
    storage_dest = tgt / "storage"
    if storage_dest.exists():
        shutil.rmtree(storage_dest)
    storage_dest.mkdir(parents=True)
    with tarfile.open(bdir / "storage.tar.gz", "r:gz") as tar:
        tar.extractall(storage_dest)  # noqa: S202 — архив наш, создан create_full_backup
    integrity = sqlite3.connect(str(db_dest)).execute("PRAGMA integrity_check").fetchone()[0]
    result = {"target": str(tgt), "db": str(db_dest), "storage": str(storage_dest),
              "db_sha256": _sha256_file(db_dest), "integrity": integrity,
              "restored_files": sum(1 for f in storage_dest.rglob("*") if f.is_file())}
    logger.info("maintenance_full_restore", extra={"props": result})
    return result


def apply_retention(keep: int = KEEP_BACKUPS, backup_dir: str | Path | None = None,
                    min_size: int = backup_verifier.MIN_REASONABLE_SIZE) -> dict:
    """Ретенция root .db-бэкапов: слоты keep заполняют ПРОВЕРЕННЫЕ копии.

    11.10.2026: glob ловил произвольные modulcontrol-*.db (в т.ч.
    modulcontrol-fake-*.db от старых тестов), а свежий слот мог занять мусор.
    Теперь:
    - управляем только файлами штатного формата modulcontrol-YYYYMMDD-HHMMSS.db;
    - слоты keep занимают проверенные (содержимое) копии — новейшие;
    - всё вне keep-set удаляется; если проверенных нет — ничего не удаляем;
    - нестандартные имена игнорируются (остаются, "ignored_nonstandard").
    """
    root = Path(backup_dir) if backup_dir else BACKUP_DIR
    storage_guard.assert_write_path(root, "apply_retention")  # SIH-1: гард до удаления
    removed: list[str] = []
    protected: list[str] = []
    backups = sorted(root.glob("modulcontrol-*.db"),
                     key=lambda p: p.stat().st_mtime, reverse=True)
    standard = [p for p in backups if BACKUP_NAME_RE.match(p.name)]
    ignored = [p.name for p in backups if not BACKUP_NAME_RE.match(p.name)]
    is_verified: dict[str, bool] = {}
    for p in standard:
        try:
            is_verified[p.name] = backup_verifier.verify_sqlite_copy(
                p, min_size=min_size)["status"] == "BACKUP_OK"
        except sqlite3.Error:
            is_verified[p.name] = False
    verified_list = [p for p in standard if is_verified[p.name]]
    if not verified_list:
        protected = [p.name for p in standard]  # проверенных нет — ничего не удаляем
    else:
        keep_set = {p.name for p in verified_list[:keep]}
        if not keep_set:
            keep_set = {verified_list[0].name}
            protected.append(verified_list[0].name)
        for p in standard:
            if p.name in keep_set:
                continue
            p.unlink(missing_ok=True)
            removed.append(p.name)
    if removed:
        logger.info("maintenance_backup_retention", extra={"props": {"removed": removed}})
    return {"kept": len(standard) - len(removed), "removed": removed,
            "protected": protected, "ignored_nonstandard": ignored}


def copy_offsite(
    dest_dir: Path | None = None,
    keep: int = KEEP_OFFSITE,
    src_dir: str | Path | None = None,
    baseline_path: str | Path | None = None,
    max_age_hours: float = DEFAULT_OFFSITE_MAX_AGE_H,
    min_free_mb: int = DEFAULT_MIN_FREE_MB,
    min_size: int = backup_verifier.MIN_REASONABLE_SIZE,
    resolution=None,
) -> dict:
    """Offsite-копия последней ПРОВЕРЕННОЙ резервной копии + ретенция offsite
    с защитой последней пригодной копии. Явный статус BACKUP_OK/BACKUP_STALE/BACKUP_INVALID.

    PERSISTENCE R2 (Этап 2): целевой каталог берётся из durable-резолюции
    (app.core.offsite.resolve_offsite_dir): приоритет system_env → .env →
    durable-fallback → локальный запасной <data>/offsite-local. В запасном режиме
    копия выполняется (локальное резервирование безопасно), но итоговый статус —
    DURABLE_OFFSITE_UNAVAILABLE (не BACKUP_OK): отсутствие durable-носителя не
    маскируется. Резолюцию можно подать явно (resolution=) — изолированные тесты.

    Исправление 11.10.2026 (инцидент): раньше копировался «последний root .db
    по mtime» БЕЗ проверки содержимого — offsite получил schema-only пустую БД
    (124 таблицы, 0 строк, integrity ok). Теперь:
      1) источник — последний ПОЛНЫЙ бэкап (full/), прошедший проверку
         (sha по манифесту + integrity + непустое ядро данных, +базлайн);
         fallback — root .db, прошедший ту же проверку (schema-only отсеивается);
      2) проверка свободного места ДО копирования; нехватка → отказ без удаления;
      3) копирование атомарно (.partial → os.replace), копия проверяется
         (sha == источнику + содержимое); неудача → битая копия удаляется,
         ПРЕЖНИЕ offsite-файлы не трогаются;
      4) рядом пишется манифест *.manifest.json (sha, источник, статус, базлайн);
      5) ретенция не удаляет последнюю проверенную копию; нестандартные имена
         (modulcontrol-fake-*.db) игнорируются, но не удаляются молча.
    """
    if resolution is None:
        res = _OFFSITE_RESOLUTION
    else:
        res = resolution
    if dest_dir is not None:
        target_dir = Path(dest_dir)
    else:
        target_dir = Path(res["path"]) if isinstance(res, dict) else Path(res.path)
    backups_root = Path(src_dir) if src_dir else BACKUP_DIR
    full_dir = backups_root / "full"
    baseline = backup_verifier.load_baseline(baseline_path) if baseline_path else None

    # --- 0) свободное место: до ЛЮБЫХ изменений ничего не удаляем ---
    try:
        probe = target_dir
        while not probe.exists() and probe != probe.parent:
            probe = probe.parent  # первый существующий предок (target_dir может быть вложенным)
        free_mb = shutil.disk_usage(probe).free // (1024 * 1024)
    except OSError as e:
        return {"copied": None, "status": "BACKUP_INVALID",
                "note": f"не удалось оценить свободное место: {e}"}
    if min_free_mb and free_mb < min_free_mb:
        return {"copied": None, "status": "BACKUP_INVALID",
                "note": f"мало свободного места: {free_mb} МБ < {min_free_mb} МБ — копирование отменено, существующие копии не тронуты"}

    # --- 1) источник: последний ПРОВЕРЕННЫЙ full backup, иначе проверенный root .db ---
    source: Path | None = None
    source_kind = None
    invalid_candidates: list[dict] = []
    for bdir in sorted(full_dir.glob("modulcontrol-full-*"),
                       key=lambda p: p.stat().st_mtime, reverse=True):
        db_file = bdir / "database.db"
        if not db_file.exists():
            continue
        try:
            manifest = json.loads((bdir / "manifest.json").read_text(encoding="utf-8"))
            sha_ok = manifest.get("database", {}).get("sha256") == _sha256_file(db_file)
        except (json.JSONDecodeError, OSError):
            sha_ok = False
        ver = backup_verifier.verify_sqlite_copy(db_file, baseline=baseline, min_size=min_size)
        if sha_ok and ver["status"] == "BACKUP_OK":
            source, source_kind = db_file, "full_backup"
            break
        invalid_candidates.append({"candidate": str(db_file),
                                   "sha_ok": sha_ok, "status": ver["status"],
                                   "problems": ver["problems"][:2]})
    if source is None:
        for cand in sorted(backups_root.glob("modulcontrol-*.db"),
                           key=lambda p: p.stat().st_mtime, reverse=True):
            if not BACKUP_NAME_RE.match(cand.name):
                continue  # нестандартные имена (fake-*.db) не источник
            ver = backup_verifier.verify_sqlite_copy(cand, baseline=baseline, min_size=min_size)
            if ver["status"] == "BACKUP_OK":
                source, source_kind = cand, "root_db"
                break
            invalid_candidates.append({"candidate": str(cand), "sha_ok": None,
                                       "status": ver["status"], "problems": ver["problems"][:2]})
    if source is None:
        # НИЧЕГО не копируем и НЕ УДАЛЯЕМ: прежние offsite-копии остаются.
        logger.error("maintenance_offsite_no_valid_source",
                     extra={"props": {"invalid": invalid_candidates[:3]}})
        return {"copied": None, "status": "BACKUP_INVALID",
                "note": "нет пригодного источника (все кандидаты не прошли проверку содержимого)",
                "invalid_candidates": invalid_candidates}

    # --- 2) атомарное копирование + проверка копии ---
    # SIH-1: гард ДО первой записи в target_dir; ветка «нет пригодного источника»
    # выше завершается без отказа гарда (ничего не пишется и не удаляется).
    storage_guard.assert_write_path(target_dir, "copy_offsite")
    target_dir.mkdir(parents=True, exist_ok=True)
    if source_kind == "full_backup":
        # имя копии — timestamp полного бэкапа (источник называется database.db)
        m = re.match(r"^modulcontrol-full-(\d{8}-\d{6})$", source.parent.name)
        dest_name = f"modulcontrol-{m.group(1)}.db" if m else \
            f"modulcontrol-{datetime.now().strftime('%Y%m%d-%H%M%S')}.db"
    else:
        dest_name = source.name
    dest = target_dir / dest_name
    tmp = target_dir / (dest_name + ".partial")
    replaced_existing = False
    try:
        if dest.exists():
            # идемпотентность с проверкой: годная копия остаётся, битая — заменяется
            existing = backup_verifier.verify_sqlite_copy(dest, baseline=baseline, min_size=min_size)
            if existing["status"] == "BACKUP_OK":
                logger.info("maintenance_offsite_exists_ok", extra={"props": {"file": str(dest)}})
                copy_status = "BACKUP_OK"
            else:
                replaced_existing = True
                shutil.copy2(source, tmp)
                if _sha256_file(tmp) != _sha256_file(source):
                    tmp.unlink(missing_ok=True)
                    return {"copied": None, "status": "BACKUP_INVALID",
                            "note": "sha копии не совпал с источником; прежние offsite-файлы не тронуты"}
                os.replace(tmp, dest)
                copy_status = "BACKUP_OK"
        else:
            shutil.copy2(source, tmp)
            if _sha256_file(tmp) != _sha256_file(source):
                tmp.unlink(missing_ok=True)
                return {"copied": None, "status": "BACKUP_INVALID",
                        "note": "sha копии не совпал с источником; прежние offsite-файлы не тронуты"}
            os.replace(tmp, dest)
            copy_status = "BACKUP_OK"
    except OSError as e:
        tmp.unlink(missing_ok=True)
        return {"copied": None, "status": "BACKUP_INVALID",
                "note": f"ошибка копирования (прежние offsite-файлы не тронуты): {e}"}

    # манифест рядом с копией; glob modulcontrol-*.db его не затрагивает
    copy_ver = backup_verifier.verify_sqlite_copy(dest, baseline=baseline, min_size=min_size)
    manifest = {
        "copied_at": datetime.utcnow().isoformat() + "Z",
        "source": str(source),
        "source_kind": source_kind,
        "sha256": _sha256_file(dest),
        "size_bytes": dest.stat().st_size,
        "integrity": copy_ver.get("integrity"),
        "counts": copy_ver.get("counts"),
        "baseline_id": copy_ver.get("baseline_id"),
        "replaced_existing_invalid": replaced_existing,
        "status": copy_status,
    }
    (target_dir / f"{dest.name}.manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    # --- 3) ретенция offsite: слоты keep занимают ПРОВЕРЕННЫЕ копии ---
    removed: list[str] = []
    protected: list[str] = []
    ignored: list[str] = []
    offsite_all = sorted(target_dir.glob("modulcontrol-*.db"),
                         key=lambda p: p.stat().st_mtime, reverse=True)
    standard = [p for p in offsite_all if BACKUP_NAME_RE.match(p.name)]
    ignored = [p.name for p in offsite_all if not BACKUP_NAME_RE.match(p.name)]
    is_verified: dict[str, bool] = {}
    for p in standard:
        is_verified[p.name] = backup_verifier.verify_sqlite_copy(
            p, min_size=min_size)["status"] == "BACKUP_OK"
    verified_list = [p for p in standard if is_verified[p.name]]
    if not verified_list:
        protected = [p.name for p in standard]  # проверенных нет — ничего не удаляем
    else:
        keep_set = {p.name for p in verified_list[:keep]}
        if not keep_set:
            keep_set = {verified_list[0].name}
            protected.append(verified_list[0].name)
        for p in standard:
            if p.name in keep_set:
                continue
            p.unlink(missing_ok=True)
            (target_dir / f"{p.name}.manifest.json").unlink(missing_ok=True)
            removed.append(p.name)

    # --- 4) возраст/статус ---
    age_hours = round(max(0.0, (time.time() - dest.stat().st_mtime) / 3600.0), 2)
    status = "BACKUP_OK"
    if max_age_hours is not None and age_hours > max_age_hours:
        status = "BACKUP_STALE"
    # PERSISTENCE R2 (Этап 2): запасной режим не маскируется BACKUP_OK.
    res_obj = res if not isinstance(res, dict) else None
    res_dict = res if isinstance(res, dict) else {
        "path": res.path, "source": res.source,
        "durable_status": res.durable_status, "durable_available": res.durable_available,
        "durable_path": res.durable_path, "probe_error": res.probe_error}
    if (res_obj is None or getattr(res_obj, "source", None) == "local_fallback") \
            and status == "BACKUP_OK":
        # копия локально безопасна, но durable-носителя нет — статус явный
        status = STATUS_DURABLE_UNAVAILABLE
    logger.info("maintenance_offsite_copy",
                extra={"props": {"file": str(dest), "status": status,
                                 "source_kind": source_kind, "removed": removed}})
    return {"copied": str(dest), "status": status, "age_hours": age_hours,
            "source": str(source), "source_kind": source_kind,
            "replaced_existing_invalid": replaced_existing,
            "removed": removed, "protected": protected,
            "ignored_nonstandard": ignored,
            "free_mb": free_mb,
            "offsite_resolution": res_dict}


def rotate_logs(log_path: str = DEFAULT_LOG_PATH,
                max_bytes: int = MAX_LOG_BYTES, keep: int = KEEP_LOG_ARCHIVES) -> dict:
    """Ротация лога по размеру (copytruncate): gzip-архив + обнуление исходника.

    Открытые fd процесса остаются валидны (truncate) — перезапуск не нужен.
    """
    log = Path(log_path)
    if not log.exists() or log.stat().st_size < max_bytes:
        return {"rotated": False, "size_bytes": log.stat().st_size if log.exists() else 0}
    # SIH-1: гард до ротации/truncate (после no-op early-return малого лога).
    storage_guard.assert_write_path(log, "rotate_logs")
    archive_dir = log.parent / "log-archive"
    storage_guard.assert_write_path(archive_dir, "rotate_logs:archive")
    archive_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    archive = archive_dir / f"{log.name}.{ts}.gz"
    with open(log, "rb") as f_in, gzip.open(archive, "wb") as f_out:
        shutil.copyfileobj(f_in, f_out, length=1024 * 1024)
    with open(log, "r+b") as f:  # copytruncate
        f.truncate(0)
    archives = sorted(archive_dir.glob(f"{log.name}.*.gz"), key=lambda p: p.stat().st_mtime, reverse=True)
    removed = []
    for old in archives[keep:]:
        old.unlink(missing_ok=True)
        removed.append(old.name)
    logger.info("maintenance_log_rotated", extra={"props": {"archive": str(archive),
                                                           "removed": removed}})
    return {"rotated": True, "archive": str(archive), "removed": removed}


def run_daily_maintenance() -> dict:
    """Ежедневная задача воркера: full backup (DB+FILES) → проверка → retention →
    offsite (с проверкой содержимого, durable-резолюцией и статусом) →
    автоматический полный recovery-kit (PERSISTENCE R2 Этап 3; изолирован от
    остальных шагов) → log rotation."""
    backup = create_full_backup("daily")
    verification = verify_full_backup(backup["dir"])
    retention = full_retention()
    # F2 (24.10.2026): keep ретенции offsite официально конфигурируем
    # (MODULCONTROL_KEEP_OFFSITE / MC_KEEP_OFFSITE; settings.keep_offsite, дефолт 2
    # == прежняя константа KEEP_OFFSITE — обратно совместимо). Окно обслуживания
    # задаёт keep >= существующие offsite-файлы + 1, чтобы новый backup не удалял
    # ни один прежний артефакт (решение владельца F2 §2: сохранность прежних
    # offsite-копий при штатной сборке нового backup).
    offsite = copy_offsite(keep=int(getattr(settings, "keep_offsite", KEEP_OFFSITE)))
    # PERSISTENCE R2 (Этап 3 §5.2): авто-kit подключён к существующему расписанию.
    # Завершение DB-only backup НЕ считается успехом kit: статусы раздельны
    # (auto_kit.status в результате + system_status через daily_maintenance_scheduled).
    try:
        from app.services import kit_scheduler

        attached = kit_scheduler.attach_auto_kit_to_maintenance({})
        auto_kit = {"auto_kit": attached.get("auto_kit"),
                    "auto_kit_status": attached.get("auto_kit_status")}
    except Exception as exc:  # noqa: BLE001 — сбой kit не роняет обслуживание
        auto_kit = {"auto_kit": {"status": "KIT_FAILED", "reason": f"{type(exc).__name__}: {exc}"[:300]},
                    "auto_kit_status": None}
        logger.exception("auto_kit_stage_failed")
    # F2b/T4: отказ rotate_logs ИЗОЛИРОВАН — обслуживание не падает, честный
    # статус в результате (REFUSED_NO_LIVE_PERMISSION для гард-отказа; FAILED
    # для прочих ошибок — без маскировки). Остальные стадии не зависят от логов.
    try:
        logs = rotate_logs()
    except storage_guard.StorageIsolationViolation as exc:
        logs = {"rotated": False, "status": "REFUSED_NO_LIVE_PERMISSION",
                "reason": f"{type(exc).__name__}: {exc}"[:300]}
        logger.warning("maintenance_rotate_logs_refused",
                       extra={"props": {"reason": logs["reason"]}})
    except Exception as exc:  # noqa: BLE001 — сбой ротации не роняет обслуживание
        logs = {"rotated": False, "status": "FAILED",
                "reason": f"{type(exc).__name__}: {exc}"[:300]}
        logger.exception("maintenance_rotate_logs_failed")
    return {"backup": backup, "verification": verification, "retention": retention,
            "offsite": offsite, "logs": logs, **auto_kit,
            "offsite_resolution": offsite.get("offsite_resolution")}
