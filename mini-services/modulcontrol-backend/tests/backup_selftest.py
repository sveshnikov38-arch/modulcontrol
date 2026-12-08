#!/usr/bin/env python3
"""Изолированные тесты backup/offsite-харденинга (11.10.2026).

ПРАВИЛА ИЗОЛЯЦИИ:
  - ВСЕ операции — во временном каталоге tempfile.mkdtemp(); по завершении удаляется;
  - ни одна функция не вызывается с путями к живой БД или реальным каталогам
    бэкапов (copy_offsite/apply_retention/full_retention вызываются ТОЛЬКО с
    явными src_dir/dest_dir/backup_dir/full_dir);
  - тест НЕ читает и НЕ пишет живую БД; самопроверка отсутствия ссылок на
    живую БД — тест S1 (читает собственный исходник).
  - fixtures — маленькие искусственные sqlite-БД (min_size=0), в проде
    порог MIN_REASONABLE_SIZE=10 МБ остаётся.

Запуск: /home/z/.venv/bin/python3 tests/backup_selftest.py
Код возврата: 0 = все сценарии пройдены.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(HERE))

# SIH-1 (15.10.2026): ОБЯЗАТЕЛЬНЫЙ гард изоляции — ДО импорта app-модулей.
# Корень изоляции = собственный временный каталог теста; MC_STORAGE_DIR /
# MC_BACKUP_OFFSITE_DIR перенаправляются внутрь корня; импорт-тайм гард
# maintenance-модулей и call-time гарды перепроверяют каждую операцию.
from storage_isolation import require_isolated_storage  # noqa: E402

# Собственный корень теста; MC_* задаются ДО require (перекрывают инъекцию
# харнесса), каноническая проверка — по целевым путям (SIH-1).
_TEST_ROOT = Path(tempfile.mkdtemp(prefix="mc-backup-iso-"))
os.environ["MC_STORAGE_DIR"] = str(_TEST_ROOT / "storage")
os.environ["MC_BACKUP_OFFSITE_DIR"] = str(_TEST_ROOT / "offsite")
require_isolated_storage(root=_TEST_ROOT, purpose="backup_selftest")

from app.services import backup_verifier as bv  # noqa: E402
from app.services import maintenance_service as ms  # noqa: E402

PASS = 0
FAIL = 0


def ok(desc: str) -> None:
    global PASS
    PASS += 1
    print(f"  [PASS] {desc}")


def bad(desc: str) -> None:
    global FAIL
    FAIL += 1
    print(f"  [FAIL] {desc}")


def check(cond: bool, desc: str) -> bool:
    if cond:
        ok(desc)
    else:
        bad(desc)
    return cond


def make_business_db(path: Path, orgs: int = 3, rows: bool = True) -> None:
    """Искусственная БД с ядром бизнес-таблиц MODULCONTROL (имена реальные)."""
    con = sqlite3.connect(str(path))
    for t in bv.REQUIRED_TABLES:
        con.execute(f"CREATE TABLE {t} (id INTEGER PRIMARY KEY, name TEXT, amount REAL)")
    if rows:
        for i in range(orgs):
            con.execute("INSERT INTO organizations VALUES (?,?,NULL)", (i + 1, f"org{i}"))
            con.execute("INSERT INTO users VALUES (?,?,NULL)", (i + 1, f"user{i}"))
            con.execute("INSERT INTO projects VALUES (?,?,NULL)", (i + 1, f"prj{i}"))
            con.execute("INSERT INTO purchase_orders VALUES (?,?,753340)", (i + 1, f"PO-{i}"))
        for t in ("quotes", "contracts", "purchase_order_items", "costs", "revenues", "acts"):
            con.execute(f"INSERT INTO {t} VALUES (1,'x',100)")
    con.commit()
    con.close()


def make_baseline(path: Path, db_path: Path, baseline_id: str = "test-baseline") -> None:
    con = bv.open_readonly(db_path)
    counts = bv.business_counts(con)
    con.close()
    path.write_text(json.dumps({"baseline_id": baseline_id, "generated_at": "test",
                                "tables": counts}), encoding="utf-8")


def make_full_backup_dir(root: Path, ts: str, db_path: Path, manifest_sha: str | None = None) -> Path:
    d = root / f"modulcontrol-full-{ts}"
    d.mkdir(parents=True)
    shutil.copy2(db_path, d / "database.db")
    import hashlib
    sha = manifest_sha if manifest_sha is not None else hashlib.sha256(
        (d / "database.db").read_bytes()).hexdigest()
    (d / "manifest.json").write_text(json.dumps({
        "database": {"sha256": sha, "size_bytes": (d / "database.db").stat().st_size,
                     "integrity": "ok"},
        "storage": {"sha256": "0" * 64, "size_bytes": 0, "file_count": 0},
    }), encoding="utf-8")
    return d


def main() -> int:
    tmp = _TEST_ROOT / "tests"
    tmp.mkdir(parents=True, exist_ok=True)
    print(f"=== backup_selftest: временный каталог {tmp} ===")
    try:
        run_all(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"=== ИТОГ: PASS={PASS} FAIL={FAIL} ===")
    return 0 if FAIL == 0 else 1


def run_all(tmp: Path) -> None:
    # --- S1: изоляция — в исходнике теста нет ссылок на живую БД ---
    # маркеры собираются по частям, чтобы полный литерал не встречался в исходнике
    m1 = "/".join(["mini-services", "modulcontrol-backend", "data", "modulcontrol.db"])
    m2 = "/".join(["home", "z", "my-project", "offsite-backups"])
    src = (HERE / "backup_selftest.py").read_text(encoding="utf-8")
    if check(m1 not in src and ("/" + m2) not in src,
             "S1 в тесте нет ссылок на живую БД / реальные каталоги бэкапов"):
        ok("S1 изоляция подтверждена (self-check)")

    good_db = tmp / "good.db"
    make_business_db(good_db, orgs=3)
    baseline_file = tmp / "baseline.json"
    make_baseline(baseline_file, good_db)
    baseline = json.loads(baseline_file.read_text(encoding="utf-8"))

    # --- B1: корректная полная копия → BACKUP_OK ---
    v = bv.verify_sqlite_copy(good_db, baseline=baseline, min_size=0)
    check(v["status"] == "BACKUP_OK", "B1 корректная копия → BACKUP_OK")
    check(v["integrity"] == "ok" and v["counts"]["organizations"] == 3,
          "B1 integrity ok, счетчики совпадают с базлайном")

    # --- B2: усечённый sqlite-файл → BACKUP_INVALID ---
    truncated = tmp / "truncated.db"
    data = good_db.read_bytes()
    truncated.write_bytes(data[:4096] + b"\x00" * 100)
    v = bv.verify_sqlite_copy(truncated, min_size=0)
    check(v["status"] == "BACKUP_INVALID" and v["integrity"] != "ok",
          "B2 усечённый файл → BACKUP_INVALID (integrity != ok)")

    # --- B3: schema-only пустая БД (инцидент 07:56) → BACKUP_INVALID ---
    empty = tmp / "schema-only.db"
    make_business_db(empty, rows=False)
    v = bv.verify_sqlite_copy(empty, min_size=0)
    check(v["status"] == "BACKUP_INVALID" and any("пустое ядро" in p for p in v["problems"]),
          "B3 schema-only БД (124 пустые таблицы) → BACKUP_INVALID, несмотря на integrity ok")
    check(bv.verify_sqlite_copy(empty)["status"] == "BACKUP_INVALID",
          "B3b schema-only отсекается и порогом размера в проде (min 10 МБ)")

    # --- B4: неверный манифест (sha mismatch) → full отбракован → fallback на root ---
    src_root = tmp / "srcB4"
    src_root.mkdir()
    make_full_backup_dir(src_root / "full", "20261011-010000", good_db,
                         manifest_sha="0" * 64)  # полный с битым sha в манифесте
    root_good = src_root / "modulcontrol-20261011-015000.db"
    shutil.copy2(good_db, root_good)  # валидный root .db (старее full по mtime)
    os.utime(root_good, (time.time() - 7200,) * 2)
    root_bad = src_root / "modulcontrol-20261011-020000.db"
    shutil.copy2(empty, root_bad)  # schema-only с НОВЫМ mtime — тоже отбраковка
    res = ms.copy_offsite(dest_dir=tmp / "offB4", src_dir=src_root,
                          baseline_path=baseline_file, min_free_mb=0, min_size=0)
    check(res["status"] == "BACKUP_OK" and res["source_kind"] == "root_db",
          "B4 full-бэкап с битым sha отбракован → fallback на проверенный root .db")
    check(Path(res["copied"]).name == root_good.name,
          "B4 скопирован именно валидный root .db (не schema-only, не битый full)")

    # --- B5: устаревшая offsite-копия → BACKUP_STALE ---
    stale = tmp / "stale.db"
    shutil.copy2(good_db, stale)
    old = time.time() - 100 * 3600
    os.utime(stale, (old, old))
    v = bv.verify_backup_file(stale, baseline=baseline, max_age_hours=48, min_size=0)
    check(v["status"] == "BACKUP_STALE",
          "B5 содержимо-годная, но старая копия → BACKUP_STALE (age guard)")

    # --- B6: offsite-каталог отсутствует → создаётся, копия OK ---
    src_root6 = tmp / "srcB6"
    src_root6.mkdir()
    make_full_backup_dir(src_root6 / "full", "20261011-030000", good_db)
    res = ms.copy_offsite(dest_dir=tmp / "offB6" / "nested", src_dir=src_root6,
                          baseline_path=baseline_file, min_free_mb=0, min_size=0)
    check(res["status"] == "BACKUP_OK" and res["source_kind"] == "full_backup"
          and (tmp / "offB6" / "nested" / "modulcontrol-20261011-030000.db").exists(),
          "B6 отсутствующий offsite-каталог создан, копия из проверенного full backup")
    check((tmp / "offB6" / "nested" / "modulcontrol-20261011-030000.db.manifest.json").exists(),
          "B6 манифест offsite-копии записан рядом")

    # --- B14 (ключевой регресс инцидента): полный свежий НЕ-пустой full backup
    #        старше schema-only root .db → выбирается FULL BACKUP, а не «новейший по mtime»
    src_root14 = tmp / "srcB14"
    (src_root14 / "full").mkdir(parents=True)
    make_full_backup_dir(src_root14 / "full", "20261011-040000", good_db)
    root_empty = src_root14 / "modulcontrol-20261011-050000.db"
    shutil.copy2(empty, root_empty)  # schema-only НОВЕЕ full backup
    os.utime(root_empty, (time.time(), time.time()))
    os.utime(src_root14 / "full" / "modulcontrol-full-20261011-040000", (time.time() - 3600,) * 2)
    res = ms.copy_offsite(dest_dir=tmp / "offB14", src_dir=src_root14,
                          baseline_path=baseline_file, min_free_mb=0, min_size=0)
    check(res["status"] == "BACKUP_OK" and res["source_kind"] == "full_backup",
          "B14 РЕГРЕСС 07:56: schema-only root .db новее — но источник = проверенный full backup")

    # --- B7: нехватка свободного места → отказ БЕЗ изменений ---
    offdir7 = tmp / "offB7"
    offdir7.mkdir()
    keep_file = offdir7 / "modulcontrol-20260101-000000.db"
    shutil.copy2(good_db, keep_file)
    before = (keep_file.stat().st_mtime, keep_file.stat().st_size)
    res = ms.copy_offsite(dest_dir=offdir7, src_dir=src_root14,
                          baseline_path=baseline_file, min_free_mb=10**9, min_size=0)
    check(res["status"] == "BACKUP_INVALID" and "мало свободного места" in res["note"],
          "B7 нехватка места → BACKUP_INVALID с ясной диагностикой")
    after = (keep_file.stat().st_mtime, keep_file.stat().st_size)
    check(before == after, "B7 при отказе существующие offsite-копии не тронуты")

    # --- B8: сбой источника (все кандидаты нечитаемы) → прежние копии целы ---
    src_root8 = tmp / "srcB8"
    src_root8.mkdir()
    b8db = src_root8 / "modulcontrol-20261011-060000.db"
    shutil.copy2(good_db, b8db)
    os.chmod(b8db, 0o000)  # нечитаем для владельца
    res = ms.copy_offsite(dest_dir=tmp / "offB8", src_dir=src_root8,
                          baseline_path=baseline_file, min_free_mb=0, min_size=0)
    os.chmod(b8db, 0o644)
    check(res["status"] == "BACKUP_INVALID" and "нет пригодного источника" in res["note"],
          "B8 источник нечитаем → BACKUP_INVALID, без имитации успеха")
    check(res.get("copied") is None, "B8 при сбое ничего не скопировано")

    # --- B9: ротация: слот keep занимает проверенная копия, мусор удаляется ---
    bdir9 = tmp / "retB9"
    bdir9.mkdir()
    v1 = bdir9 / "modulcontrol-20260101-000000.db"
    v2 = bdir9 / "modulcontrol-20260102-000000.db"
    shutil.copy2(good_db, v1)
    shutil.copy2(empty, v2)  # schema-only = непроверяемая
    os.utime(v2, (time.time() + 10, time.time() + 10))  # v2 «новее»
    res = ms.apply_retention(keep=1, backup_dir=bdir9, min_size=0)
    check(v1.exists() and not v2.exists(),
          "B9 слот keep заняла проверенная копия (не мусор-новее); schema-only удалена")
    check(res["protected"] == [],
          "B9 защита не понадобилась (есть проверенные; keep_set заполнен ими)")

    # --- B10: обычная ротация 3→2 → удаляется старейшая проверенная ---
    bdir10 = tmp / "retB10"
    bdir10.mkdir()
    names = ["modulcontrol-20260101-000000.db", "modulcontrol-20260102-000000.db",
             "modulcontrol-20260103-000000.db"]
    for i, n in enumerate(names):
        shutil.copy2(good_db, bdir10 / n)
        mt = time.time() - (3 - i) * 3600  # детерминированные mtime: names[0] старейшая
        os.utime(bdir10 / n, (mt, mt))
    res = ms.apply_retention(keep=2, backup_dir=bdir10, min_size=0)
    check((bdir10 / names[0]).exists() is False and (bdir10 / names[1]).exists()
          and (bdir10 / names[2]).exists(),
          "B10 ротация удаляет старейшую проверенную сверх keep (2 новейших остаются)")

    # --- B13: fake-файлы игнорируются и НЕ удаляются ---
    fake = bdir10 / "modulcontrol-fake-8.db"
    fake.write_bytes(b"junk")
    res = ms.apply_retention(keep=2, backup_dir=bdir10, min_size=0)
    check(fake.exists() and "modulcontrol-fake-8.db" in res["ignored_nonstandard"],
          "B13 нестандартные имена (fake-*.db) игнорируются ротацией, но не удаляются молча")

    # --- B11: проверка «восстановленной» временной БД с бизнес-данными ---
    restored = tmp / "restore" / "database.db"
    restored.parent.mkdir(parents=True)
    shutil.copy2(bdir10 / names[2], restored)
    con = bv.open_readonly(restored)
    counts = bv.business_counts(con)
    con.close()
    check(counts == json.loads(baseline_file.read_text())["tables"],
          "B11 восстановленная копия: бизнес-данные сверены с базлайном")

    # --- B12: offsite-ретенция не удаляет последнюю проверенную ---
    off12 = tmp / "offB12"
    off12.mkdir()
    src12 = tmp / "srcB12"
    src12.mkdir()
    make_full_backup_dir(src12 / "full", "20261011-070000", good_db)
    old_valid = off12 / "modulcontrol-20260101-000000.db"
    shutil.copy2(good_db, old_valid)
    old_mtime = time.time() - 7200
    os.utime(old_valid, (old_mtime, old_mtime))
    junk = off12 / "modulcontrol-20260102-000000.db"
    shutil.copy2(empty, junk)
    os.utime(junk, (time.time() - 3600,) * 2)
    res = ms.copy_offsite(dest_dir=off12, src_dir=src12, baseline_path=baseline_file,
                          keep=2, min_free_mb=0, min_size=0)
    check(old_valid.exists(), "B12 прежняя проверенная offsite-копия осталась в keep-set (2)")
    check(not junk.exists(), "B12 непроверяемый junk в offsite удалён (вне keep-set)")
    check(Path(res["copied"]).exists(), "B12 новая offsite-копия на месте")


if __name__ == "__main__":
    sys.exit(main())
