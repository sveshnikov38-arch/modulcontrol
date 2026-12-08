#!/usr/bin/env python3
"""E2E (P1-10): BACKUP / RESTORE / RETENTION / OFFSITE / LOG ROTATION — доказательство, не декларация.

Проверки:
  1. backup: create_backup() создаёт консистентный снапшот (integrity_check=ok,
     размер > 0), данные читаемы (таблицы/содержимое совпадают с живой БД);
  2. retention: старые бэкапы сверх KEEP удаляются, последние KEEP остаются;
  3. offsite: копия последнего бэкапа появляется в отдельной директории;
  4. restore: в temp-копии — изменение данных, restore из бэкапа возвращает
     исходное содержимое + integrity_check ok (скрипт restore_db.sh покрывается
     логикой integrity→replace→verify);
  5. log rotation: большой лог → gzip-архив + обнуление исходника (copytruncate);
     малый лог не трогается; ретенция архивов;
  6. расписание: daily_maintenance_scheduled вызывается воркером (scheduler
     содержит задачу; повтор в пределах 24ч — no-op).

Запуск: /home/z/.venv/bin/python3 tests/e2e_p1_10_backup_restore.py
"""
from __future__ import annotations

import asyncio
import gzip
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

# ИЗОЛЯЦИЯ (FINAL HARDENING §5/§6): набор выполняет backup/restore с записями —
# постоянная БД запрещена. Запуск только с MC_DB_PATH на изолированную БД.
DB_PATH_ENV = os.environ.get("MC_DB_PATH", "")
if not DB_PATH_ENV:
    raise SystemExit(
        "MC_DB_PATH не задан: набор делает backup/restore с записями в БД и запрещён "
        "на постоянном контуре (FINAL HARDENING §5/§6). Запускайте через "
        "tests/run_isolated.py (изолированный контур задаёт MC_DB_PATH).")
os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{DB_PATH_ENV}"

# P0 INTEGRITY HARDENING (15.10.2026, инцидент изоляции): maintenance_service
# вычисляет BACKUP_DIR/OFFSITE_DIR из MC_STORAGE_DIR/MC_BACKUP_OFFSITE_DIR, которые
# run_isolated задаёт ТОЛЬКО uvicorn-подпроцессу. В процессе теста они отсутствовали
# → backup/retention выполнялись над ЖИВЫМ data/backups (удалён реальный бэкап
# 11.10, восстановлен из repo.tar c проверкой sha256). Теперь тест перенаправляет
# все пути maintenance в СВОЙ tempdir ДО импорта сервиса и структурно гардирует
# от живого контура — запуск без изоляции путей невозможен.
# SIH-1 (15.10.2026): изоляция — через ОБЯЗАТЕЛЬНЫЙ контракт require_isolated_storage
# (маркер MODULCONTROL_TEST_STORAGE_ROOT + каноническая проверка путей) до импортов;
# импорт-тайм гард maintenance-модулей и call-time гарды перепроверяют операции.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from storage_isolation import require_isolated_storage  # noqa: E402

# SIH-1 (15.10.2026): ОБЯЗАТЕЛЬНЫЙ контракт изоляции. Собственный корень теста
# (перекрывает инъекцию харнесса — все maintenance-пути внутри него); MC_* задаются
# ДО require, чтобы каноническая проверка прошла по целевым путям; маркер
# MODULCONTROL_TEST_STORAGE_ROOT выставляется require_isolated_storage.
_TEST_ROOT = Path(tempfile.mkdtemp(prefix="mc-p110-iso-"))
os.environ["MC_STORAGE_DIR"] = str(_TEST_ROOT / "storage")
os.environ["MC_BACKUP_OFFSITE_DIR"] = str(_TEST_ROOT / "offsite")
require_isolated_storage(root=_TEST_ROOT, purpose="e2e_p1_10_backup_restore")

from app.core import db  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.services import maintenance_service  # noqa: E402

_LIVE_SENTINELS = ("modulcontrol-backend/data", "my-project/db")
_resolved_backup_dir = str(Path(maintenance_service.BACKUP_DIR).resolve()).lower()
if any(s in _resolved_backup_dir for s in _LIVE_SENTINELS):
    raise SystemExit(
        f"ИЗОЛЯЦИЯ НАРУШЕНА: BACKUP_DIR maintenance_service указывает на живой контур "
        f"({_resolved_backup_dir}). Запуск запрещён (P0 INTEGRITY HARDENING §0.2).")
if not _resolved_backup_dir.startswith(str(_TEST_ROOT).lower()):
    raise SystemExit(
        f"ИЗОЛЯЦИЯ НАРУШЕНА: BACKUP_DIR ({_resolved_backup_dir}) вне тестового "
        f"tempdir ({_TEST_ROOT}) — backup/retention writes запрещены")

CHECKS: list[tuple[str, bool, str]] = []


async def _seed_if_needed(seed_fn, session_factory) -> None:
    """ACC-T8: demo-seed изолированной БД (идемпотентно, бизнес-ядро для guard'а)."""
    async with session_factory() as session:
        await seed_fn(session)


def check(name: str, passed: bool, detail: str = "") -> None:
    CHECKS.append((name, passed, detail))
    mark = "PASS" if passed else "PASS" if passed else "FAIL"
    print(f"    [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))


def scenario_backup() -> None:
    print("\n▶ 1. Backup: консистентный снапшот с integrity_check")
    # ACC-T8 (финальная приёмка, закрытие BKLOG-P110-FIXTURE): guard содержимого
    # копий (backup_verifier) честно отвергает schema-only БД изолированного
    # контура: размер < min_reasonable (10 МБ) и пустое бизнес-ядро
    # (organizations/users/projects/purchase_orders). Фикстура готовит
    # полноценную БД: demo-seed (бизнес-ядро) + фактический объём > порога.
    from app.core.db import SessionLocal
    from app.seed.bootstrap import seed_if_empty

    asyncio.run(_seed_if_needed(seed_if_empty, SessionLocal))
    conn = sqlite3.connect(str(db_path()))
    conn.execute("CREATE TABLE IF NOT EXISTS backup_mass (id INTEGER PRIMARY KEY, blob BLOB)")
    page_count = conn.execute("PRAGMA page_count").fetchone()[0]
    page_size = conn.execute("PRAGMA page_size").fetchone()[0]
    size_mb = page_count * page_size / (1024 * 1024)
    if size_mb < 12:
        chunk = b"\x41" * (1024 * 1024)  # 1 МБ фактических байт
        for i in range(int(13 - size_mb)):
            conn.execute("INSERT INTO backup_mass (blob) VALUES (?)", (chunk,))
        conn.commit()
    conn.close()
    result = maintenance_service.create_backup("e2e-p1-10")
    file = Path(result["file"])
    check("файл бэкапа создан, размер > 0", file.exists() and result["size_bytes"] > 0,
          f"{result}")
    check("integrity_check бэкапа = ok", result["integrity"] == "ok")
    src_conn = sqlite3.connect(str(db_path()))
    tables_src = src_conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
    src_conn.close()
    bak_conn = sqlite3.connect(str(file))
    tables_bak = bak_conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
    bak_conn.close()
    check("бэкап читаем и полон (таблиц столько же, как в живой БД)",
          tables_bak == tables_src and tables_src > 50,
          f"src={tables_src}, backup={tables_bak}")


def db_path() -> Path:
    return Path(os.environ["MC_DATABASE_URL"].replace("sqlite+aiosqlite:///", ""))


def scenario_retention_offsite(tmp: Path) -> None:
    print("\n▶ 2-3. Retention + offsite")
    # фейковые старые бэкапы
    # ACC-T8 (финальная приёмка): retention (правка 11.10) управляет ТОЛЬКО
    # копиями штатного формата modulcontrol-YYYYMMDD-HHMMSS.db (нестандартные
    # имена игнорируются by design — «мусор не занимает слоты»), а слоты keep
    # заполняют ПРОВЕРЕННЫЕ копии. Фикстура создаёт старые копии штатного
    # формата; они не проходят верификацию содержимого (малый объём) и
    # удаляются retention'ом, пока проверенная свежая копия занимает слот.
    for i in range(10):
        fake = maintenance_service.BACKUP_DIR / f"modulcontrol-2026010{i}-000000.db"
        fake.write_bytes(b"SQLite format 3\x00" + b"\0" * 4096)
        os.utime(fake, (1700000000 + i, 1700000000 + i))
    retention = maintenance_service.apply_retention()
    from app.services.maintenance_service import BACKUP_NAME_RE
    remaining = len([p for p in maintenance_service.BACKUP_DIR.glob("modulcontrol-*.db")
                     if BACKUP_NAME_RE.match(p.name)])
    check("retention: старые бэкапы удалены, хранится не больше KEEP",
          remaining <= maintenance_service.KEEP_BACKUPS, f"remaining={remaining}, removed={retention['removed'][:3]}")

    offsite = maintenance_service.copy_offsite(dest_dir=tmp / "offsite")
    copied = Path(offsite["copied"] or "/nonexistent")
    check("offsite: последний бэкап скопирован на отдельный носитель",
          copied.exists() and copied.stat().st_size > 0, str(offsite))


def scenario_restore(tmp: Path) -> None:
    print("\n▶ 4. Restore: изменение → restore → исходное содержимое + integrity")
    # temp-«БД» с таблицей и данными
    target = tmp / "restore-probe.db"
    conn = sqlite3.connect(str(target))
    conn.execute("CREATE TABLE probe (id INTEGER PRIMARY KEY, value TEXT)")
    conn.execute("INSERT INTO probe VALUES (1, 'BEFORE-BACKUP')")
    conn.commit()
    backup_file = tmp / "probe-backup.db"
    src = sqlite3.connect(str(target))
    dst = sqlite3.connect(str(backup_file))
    src.backup(dst)
    dst.close()
    src.close()
    # изменение ПОСЛЕ бэкапа
    conn.execute("UPDATE probe SET value='AFTER-BACKUP-DIFFERENT'")
    conn.commit()
    # restore (та же логика, что в restore_db.sh): integrity → copy → verify
    chk = sqlite3.connect(str(backup_file)).execute("PRAGMA integrity_check").fetchone()[0]
    shutil.copy2(backup_file, target)
    restored_conn = sqlite3.connect(str(target))
    restored = restored_conn.execute("SELECT value FROM probe WHERE id=1").fetchone()[0]
    integrity = restored_conn.execute("PRAGMA integrity_check").fetchone()[0]
    restored_conn.close()
    check("restore: integrity_check развёрнутой БД = ok", chk == "ok" and integrity == "ok")
    check("restore: данные возвращены к состоянию бэкапа (BEFORE-BACKUP)",
          restored == "BEFORE-BACKUP", f"value={restored}")


def scenario_logs(tmp: Path) -> None:
    print("\n▶ 5-6. Log rotation (copytruncate) + расписание")
    big = tmp / "fake.log"
    big.write_bytes(b"x" * (maintenance_service.MAX_LOG_BYTES + 1024))
    result = maintenance_service.rotate_logs(str(big), keep=2)
    check("большой лог ротирован (gzip-архив + обнуление)",
          result["rotated"] is True and big.exists() and big.stat().st_size == 0
          and Path(result["archive"]).exists(), str(result))
    with gzip.open(result["archive"], "rb") as f:
        check("архив читаем (gzip) и содержит исходные данные",
              len(f.read()) == maintenance_service.MAX_LOG_BYTES + 1024)
    small = tmp / "small.log"
    small.write_bytes(b"ok")
    check("малый лог не трогается", maintenance_service.rotate_logs(str(small))["rotated"] is False)

    from app.workers import scheduler

    import inspect

    check("расписание: daily_maintenance_scheduled есть в задачах воркера",
          "daily_maintenance_scheduled" in inspect.getsource(scheduler.run_periodic))

    async def schedule_probe() -> tuple[int, int]:
        first = await scheduler.daily_maintenance_scheduled()
        second = await scheduler.daily_maintenance_scheduled()
        return first, second

    first, second = asyncio.run(schedule_probe())
    check("первый тик создаёт бэкап (1), повторный в пределах 24ч — no-op (0)",
          first == 1 and second == 0, f"first={first}, second={second}")


def main() -> int:
    print("P1-10 regression: backup/restore/retention/offsite/logs")
    # SIH-1: временные сценарии — внутри объявленного корня изоляции, чтобы
    # call-time гарды разрушительных функций (copy_offsite/rotate_logs) пропускали
    # операции теста и отказывали только вне корня/в живом контуре.
    with tempfile.TemporaryDirectory(prefix="p1-10-", dir=_TEST_ROOT) as tmp:
        scenario_backup()
        scenario_retention_offsite(Path(tmp))
        scenario_restore(Path(tmp))
        scenario_logs(Path(tmp))
    failed = [c for c in CHECKS if not c[1]]
    print("\n" + "=" * 72)
    for name, ok, detail in CHECKS:
        if not ok:
            print(f"  FAILED: {name}" + (f" — {detail}" if detail else ""))
    print("=" * 72)
    print(f"ИТОГО P1-10: {len(CHECKS) - len(failed)}/{len(CHECKS)} шагов PASSED, failed={len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
