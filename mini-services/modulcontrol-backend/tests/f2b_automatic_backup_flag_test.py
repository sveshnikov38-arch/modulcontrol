#!/usr/bin/env python3
"""MODULCONTROL — F2b (28.10.2026): MC_AUTOMATIC_BACKUP_ENABLED — ограниченное
разрешение автоматического резервного копирования.

Фон (задание «BACKUP RECOVERY AND SAFE AUTOMATION»): живой контур работает с
MODULCONTROL_LIVE_MODE=0 (наследие фазы lockdown) → storage_guard отказывает
create_full_backup → daily_maintenance = REFUSED_NO_LIVE_PERMISSION →
/health BACKUP: DEGRADED. Полное LIVE_MODE=1 расширяет права фоновых операций
сверх необходимого (log rotation, restore, legacy root-цепочка). Внедрён
ограниченный флаг MC_AUTOMATIC_BACKUP_ENABLED (строго "1", fail-closed),
разрешающий ТОЛЬКО операции штатной цепочки резервного копирования.

Сценарии:
  T1  parse-семантика: строго "1"; "true"/""/мусор/отсутствие — НЕ разрешение.
  T2  guard-семантика: НЕмаркированный subprocess (чистая проверка
      assert_write_path БЕЗ файловых операций): флаг разрешает цепочку backup
      на live-sentinel; rotate_logs/restore_full_backup — отказ даже с флагом;
      мусорное значение — отказ; нейтральные пути разрешены как раньше
      (runbook не меняется); в ПОМЕЧЕННОМ процессе флаг инертен (маркер приоритетен).
  T3  функционально (изолированный корень): create_full_backup создаёт manifest
      с schema_revision + financial_snapshot + sha256; verify_full_backup — без
      проблем; full_retention держит keep слотов по ПРОВЕРЕННЫМ копиям;
      copy_offsite копирует проверенный источник с манифестом.
  T4  run_daily_maintenance: отказ rotate_logs ИЗОЛИРОВАН — обслуживание не
      падает, backup-стадии успешны, logs.rotated=False со статусом
      REFUSED_NO_LIVE_PERMISSION (честный результат, не FAILED, не маскировка).
  T5  restore_full_backup в изолированную цель: integrity ok, содержимое
      хранилища совпадает, живые пути не тронуты.

Только изолированные фикстуры во временных каталогах; живые пути, живой backend,
рабочая БД и production-данные не используются (subprocess-пробы T2 выполняют
только разрешение путей guard'ом — ни одной записи/удаления). Запуск:
    /home/z/.venv/bin/python3 tests/run_isolated.py tests/f2b_automatic_backup_flag_test.py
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
sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from storage_isolation import MARKER, require_isolated_storage  # noqa: E402 — ОБЯЗАТЕЛЬНО до app.*

PROOF = require_isolated_storage(root=os.environ.get(MARKER) or None,
                                 purpose="f2b_automatic_backup_flag_test")
TEST_ROOT = Path(PROOF["root"])

# Изолированная БД ДО импорта app-модулей (как в e2e_p1_10). Собственный файл
# (не MC_DB_PATH харнесса — тот уже засеян схемой изолированного backend'а).
DB_PATH = TEST_ROOT / "f2b-minimal.db"
os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{DB_PATH}"
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

from app.core.config import settings  # noqa: E402 — после маркера изоляции
from app.core.offsite import OffsiteResolution  # noqa: E402
from app.services import maintenance_service, storage_guard  # noqa: E402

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


# ---------------------------------------------------------------- T2: subprocess-пробы guard

GUARD_PROBE = r"""
import sys
sys.path.insert(0, sys.argv[3])
from app.services import storage_guard
try:
    storage_guard.assert_write_path(sys.argv[2], sys.argv[1])
    print("ALLOWED")
except storage_guard.StorageIsolationViolation:
    print("REFUSED")
"""


def probe(op: str, path: str, env_extra: dict | None = None,
          marked: bool = False) -> str:
    """Чистая проба assert_write_path в subprocess: разрешение пути, БЕЗ операций."""
    env = {k: v for k, v in os.environ.items()
           if k not in (MARKER, "MODULCONTROL_LIVE_MODE", storage_guard.AUTOMATIC_BACKUP_ENV)}
    env.update(env_extra or {})
    if marked:
        env[MARKER] = str(TEST_ROOT)
    r = subprocess.run([sys.executable, "-c", GUARD_PROBE, op, path, str(BACKEND_DIR)],
                       env=env, capture_output=True, text=True, timeout=120)
    out = (r.stdout or "").strip().splitlines()
    if out and out[-1] in ("ALLOWED", "REFUSED"):
        return out[-1]
    raise RuntimeError(f"probe failed: rc={r.returncode} err={r.stderr[-400:]}")


# ---------------------------------------------------------------- фикстуры T3-T5

def make_iso_db(path: Path) -> None:
    """Валидная копия по критериям backup_verifier: все REQUIRED_TABLES, непустое
    ядро, размер >= MIN_REASONABLE_SIZE (10МБ), + alembic_version/document_versions
    и финансовые колонки для manifest-снимка."""
    con = sqlite3.connect(path)
    if path.exists():
        con.close()
        path.unlink()
        con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY);
        INSERT INTO alembic_version VALUES ('f2btest0001');
        CREATE TABLE organizations (id TEXT PRIMARY KEY, name TEXT);
        CREATE TABLE users (id TEXT PRIMARY KEY, email TEXT, organization_id TEXT);
        CREATE TABLE projects (id TEXT PRIMARY KEY, name TEXT, organization_id TEXT);
        CREATE TABLE quotes (id TEXT PRIMARY KEY, project_id TEXT, total REAL);
        CREATE TABLE contracts (id TEXT PRIMARY KEY, project_id TEXT, name TEXT);
        CREATE TABLE purchase_orders (id TEXT PRIMARY KEY, number TEXT, status TEXT, total REAL, organization_id TEXT);
        CREATE TABLE purchase_order_items (id TEXT PRIMARY KEY, purchase_order_id TEXT, quantity REAL, unit_price REAL);
        CREATE TABLE costs (id TEXT PRIMARY KEY, category TEXT, amount REAL);
        CREATE TABLE revenues (id TEXT PRIMARY KEY, amount REAL);
        CREATE TABLE acts (id TEXT PRIMARY KEY, number TEXT, status TEXT, amount REAL);
        CREATE TABLE document_versions (id TEXT PRIMARY KEY, storage_key TEXT);
        INSERT INTO organizations VALUES ('o1', 'Org');
        INSERT INTO users VALUES ('u1', 'a@b.c', 'o1');
        INSERT INTO projects VALUES ('p1', 'Project', 'o1');
        INSERT INTO quotes VALUES ('q1', 'p1', 100.0), ('q2', 'p1', 250.5);
        INSERT INTO contracts VALUES ('c1', 'p1', 'Contract');
        INSERT INTO purchase_orders VALUES ('po1', 'PO-1', 'APPROVED', 753340.0, 'o1');
        INSERT INTO purchase_order_items VALUES ('poi1', 'po1', 6, 125556.67);
        INSERT INTO costs VALUES ('k1', 'EQUIPMENT', 753340.0), ('k2', 'LOGISTICS', 52000.0);
        INSERT INTO revenues VALUES ('r1', 502250.0);
        INSERT INTO acts VALUES ('a1', 'ACT-1', 'APPROVED', 502250.0);
        INSERT INTO document_versions VALUES ('dv1', 'docs/doc1.bin'), ('dv2', 'docs/doc2.bin');
    """)
    # pad до >10МБ (MIN_REASONABLE_SIZE): schema-only копия ≈2.7МБ отсеивается
    con.execute("CREATE TABLE padding (id INTEGER PRIMARY KEY, blob BLOB)")
    for i in range(4):
        con.execute("INSERT INTO padding VALUES (?, ?)", (i, b"\x00" * (3 * 1024 * 1024)))
    con.commit()
    con.close()


def make_iso_storage(storage_dir: Path) -> None:
    """Файловое хранилище: ровно файлы, на которые ссылаются document_versions
    (+ seed/ легален) — orphan-проверки verify_full_backup должны быть пусты."""
    (storage_dir / "docs").mkdir(parents=True, exist_ok=True)
    (storage_dir / "seed").mkdir(parents=True, exist_ok=True)
    (storage_dir / "docs" / "doc1.bin").write_bytes(b"DOC1" * 1024)
    (storage_dir / "docs" / "doc2.bin").write_bytes(b"DOC2" * 1024)
    (storage_dir / "seed" / "readme.txt").write_text("seed", encoding="utf-8")


def iso_offsite_resolution() -> OffsiteResolution:
    target = TEST_ROOT / "offsite"
    return OffsiteResolution(
        path=str(target), source="durable_fallback",
        durable_path=str(target), durable_available=True,
        durable_status="DURABLE_OK", local_fallback_path=str(target))


def main() -> int:
    print("=== F2b: MC_AUTOMATIC_BACKUP_ENABLED (изолированный контур) ===")
    print(f"  root={TEST_ROOT}")

    # ---------------- T1: parse-семантика (строго "1")
    print("T1: parse-семантика флага (fail-closed)")
    env_name = storage_guard.AUTOMATIC_BACKUP_ENV
    saved = os.environ.pop(env_name, None)
    try:
        check("T1a отсутствие флага = не разрешение",
              storage_guard.automatic_backup_enabled() is False)
        for val in ("1", " 1 ", "1\t"):
            os.environ[env_name] = val
            check(f"T1b значение {val!r} = разрешение",
                  storage_guard.automatic_backup_enabled() is True)
        for val in ("true", "yes", "0", "", "  ", "garbage"):
            os.environ[env_name] = val
            check(f"T1c значение {val!r} = НЕ разрешение (fail-closed)",
                  storage_guard.automatic_backup_enabled() is False)
    finally:
        os.environ.pop(env_name, None)
        if saved is not None:
            os.environ[env_name] = saved

    # ---------------- T2: guard-семантика (subprocess, чистые пробы без записей)
    print("T2: guard-семантика в немаркированном/маркированном subprocess (без файловых операций)")
    sentinel_backup = str(BACKEND_DIR / "data" / "backups" / "full" / "probe-x")
    flag1 = {storage_guard.AUTOMATIC_BACKUP_ENV: "1"}
    check("T2a флаг=1 + create_full_backup на live-sentinel → разрешено",
          probe("create_full_backup", sentinel_backup, flag1) == "ALLOWED")
    check("T2b без флага create_full_backup на live-sentinel → отказ",
          probe("create_full_backup", sentinel_backup) == "REFUSED")
    check("T2c флаг=1 + rotate_logs на живом dev.log → отказ (log rotation вне флага)",
          probe("rotate_logs", "/home/z/my-project/dev.log", flag1) == "REFUSED")
    check("T2d флаг=1 + restore_full_backup в живой data → отказ (restore вне флага)",
          probe("restore_full_backup", str(BACKEND_DIR / "data"), flag1) == "REFUSED")
    check("T2e флаг=1 + copy_offsite в durable /home/sync → разрешено (цепочка backup)",
          probe("copy_offsite", "/home/sync/modulcontrol-offsite", flag1) == "ALLOWED")
    check("T2f мусорное значение флага ('true') → отказ (строго '1')",
          probe("create_full_backup", sentinel_backup,
                {storage_guard.AUTOMATIC_BACKUP_ENV: "true"}) == "REFUSED")
    check("T2g нейтральный путь (вне sentinels) разрешён и без флага — runbook не меняется",
          probe("restore_full_backup", str(Path(tempfile.gettempdir()) / "f2b-neutral-tgt")) == "ALLOWED")
    check("T2h в помеченном (тестовом) процессе флаг инертен — маркер приоритетен",
          probe("create_full_backup", sentinel_backup, flag1, marked=True) == "REFUSED")

    # ---------------- T3: функциональная цепочка backup в изоляции
    print("T3: create_full_backup + manifest (schema_revision/финансы) + verify + retention + offsite")
    make_iso_db(DB_PATH)
    storage_dir = Path(settings.storage_dir)
    shutil.rmtree(storage_dir, ignore_errors=True)
    make_iso_storage(storage_dir)

    b1 = maintenance_service.create_full_backup("f2b-t3")
    manifest = json.loads((Path(b1["dir"]) / "manifest.json").read_text(encoding="utf-8"))
    check("T3a backup integrity ok", b1["integrity"] == "ok")
    check("T3b manifest.schema_revision = ревизия КОПИИ",
          manifest.get("schema_revision") == ["f2btest0001"], str(manifest.get("schema_revision")))
    fin = manifest.get("financial", {})
    check("T3c manifest.financial: quotes count/sum",
          fin.get("quotes") == {"count": 2, "sum_total": 350.5}, str(fin.get("quotes")))
    check("T3d manifest.financial: purchase_orders sum",
          fin.get("purchase_orders", {}).get("sum_total") == 753340.0)
    check("T3e manifest.financial: acts sum + revenues sum (колонка amount → sum_amount)",
          fin.get("acts", {}).get("sum_amount") == 502250.0
          and fin.get("revenues", {}).get("sum_amount") == 502250.0,
          f"acts={fin.get('acts')} revenues={fin.get('revenues')}")
    check("T3f manifest.financial: contracts без total → честный missing_column",
          fin.get("contracts") == {"missing_column": "total"}, str(fin.get("contracts")))
    check("T3g manifest.document_versions_count = 2",
          manifest.get("document_versions_count") == 2)
    check("T3h manifest.database.sha256 совпадает с файлом",
          manifest["database"]["sha256"] == sha256_file(Path(b1["dir"]) / "database.db"))

    v1 = maintenance_service.verify_full_backup(b1["dir"])
    check("T3i verify_full_backup: sha ok + integrity ok + без orphan'ов",
          v1["db_sha256_ok"] and v1["tar_sha256_ok"] and v1["integrity"] == "ok"
          and v1["orphan_files_count"] == 0 and v1["orphan_db_records_count"] == 0
          and not v1["problems"], str(v1["problems"]))

    b2 = maintenance_service.create_full_backup("f2b-t3-second")
    ret = maintenance_service.full_retention(keep=1, min_size=0)
    check("T3j retention keep=1: оставлена ПОСЛЕДНЯЯ проверенная, прежняя удалена",
          ret["removed"] == [Path(b1["dir"]).name]
          and (Path(b2["dir"]) / "manifest.json").exists(), str(ret))
    check("T3k retention не трогает проверенные вне keep-set при отсутствии таковых — "
          "политика verified-slot",
          ret["kept"] == 1 and not ret["protected"])

    off = maintenance_service.copy_offsite(
        dest_dir=TEST_ROOT / "offsite-test", src_dir=maintenance_service.BACKUP_DIR,
        resolution=iso_offsite_resolution(), min_size=0)
    off_copy = Path(off["copied"]) if off.get("copied") else None
    check("T3l offsite: скопирован проверенный источник, status BACKUP_OK",
          off.get("status") == "BACKUP_OK" and off_copy is not None and off_copy.exists()
          and off.get("source_kind") == "full_backup", str(off.get("note", "")))
    off_manifest = json.loads(
        (TEST_ROOT / "offsite-test" / f"{off_copy.name}.manifest.json").read_text(encoding="utf-8"))
    check("T3m offsite: манифест с sha256 копии == sha источника",
          off_manifest["sha256"] == sha256_file(off_copy))

    # ---------------- T4: run_daily_maintenance — изоляция отказа rotate_logs
    print("T4: run_daily_maintenance — отказ rotate_logs изолирован, backup-стадии успешны")
    real_rotate = maintenance_service.rotate_logs

    def refusing_rotate(*a, **kw):
        # Точная имитация живого поведения: guard отказывает rotate_logs на
        # live-sentinel (/home/z/my-project/dev.log) при LIVE_MODE=0 и флаге,
        # который log rotation не разрешает (доказано пробой T2c).
        raise storage_guard.StorageIsolationViolation(
            "[storage-isolation] rotate_logs: live-хранилище /home/z/my-project/dev.log "
            "недоступно без явного разрешения")

    maintenance_service.rotate_logs = refusing_rotate
    try:
        maintenance_service._OFFSITE_RESOLUTION = iso_offsite_resolution()
        daily = maintenance_service.run_daily_maintenance()
    finally:
        maintenance_service.rotate_logs = real_rotate
    check("T4a обслуживание завершилось БЕЗ исключения при отказе rotate_logs", True)
    check("T4b backup-стадия успешна (integrity ok)",
          daily["backup"]["integrity"] == "ok")
    check("T4c verification без проблем",
          not daily["verification"]["problems"], str(daily["verification"]["problems"]))
    check("T4d offsite-стадия BACKUP_OK (durable-носитель изолирован)",
          daily["offsite"]["status"] == "BACKUP_OK")
    check("T4e logs: rotated=False + статус REFUSED_NO_LIVE_PERMISSION (честный результат)",
          daily["logs"].get("rotated") is False
          and daily["logs"].get("status") == "REFUSED_NO_LIVE_PERMISSION",
          str(daily["logs"]))
    check("T4f kit остаётся выключен (MC_KIT_AUTO_ENABLED не задан) — KIT_DISABLED",
          (daily.get("auto_kit") or {}).get("status") == "KIT_DISABLED",
          str((daily.get("auto_kit") or {}).get("status")))

    # ---------------- T5: восстановление в изолированную цель
    print("T5: restore_full_backup — целостность и содержимое")
    kept_dirs = sorted((maintenance_service.FULL_BACKUP_DIR).glob("modulcontrol-full-*"),
                       key=lambda p: p.stat().st_mtime, reverse=True)
    restore_src = kept_dirs[0]
    tgt = TEST_ROOT / "restore-target"
    r = maintenance_service.restore_full_backup(restore_src, tgt)
    check("T5a restore: integrity ok", r["integrity"] == "ok")
    check("T5b restore: sha БД совпадает с манифестом источника",
          r["db_sha256"] == json.loads((restore_src / "manifest.json").read_text(encoding="utf-8"))["database"]["sha256"])
    restored_docs = sorted(p.name for p in (tgt / "storage" / "docs").glob("*"))
    check("T5c restore: файлы хранилища восстановлены",
          restored_docs == ["doc1.bin", "doc2.bin"] and r["restored_files"] >= 3,
          str(restored_docs))
    con = sqlite3.connect(f"file:{tgt / 'database.db'}?mode=ro", uri=True)
    try:
        po = con.execute("SELECT total FROM purchase_orders WHERE id='po1'").fetchone()[0]
        rev = con.execute("SELECT version_num FROM alembic_version").fetchall()
    finally:
        con.close()
    check("T5d восстановленная БД читаема: PO-сумма и ревизия схемы",
          po == 753340.0 and rev == [("f2btest0001",)])

    # ---------------- сводка
    failed = [r for r in RESULTS if r[1] != "PASS"]
    print(f"\n=== ИТОГ: {len(RESULTS) - len(failed)}/{len(RESULTS)} PASS ===")
    for name, status, detail in failed:
        print(f"  FAIL: {name} {detail}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
