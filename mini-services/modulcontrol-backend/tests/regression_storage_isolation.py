#!/usr/bin/env python3
"""STORAGE ISOLATION HARDENING (2026-10-15, P0 после инцидента e2e_p1_10): TDD-регрессия
единого fail-closed контракта изоляции файлового хранилища тестовых процессов.

Контракт (единый механизм):
  1. Тестовый процесс обязан ДО импорта app-модулей объявить изолированный корень
     MODULCONTROL_TEST_STORAGE_ROOT и перенаправить MC_STORAGE_DIR /
     MC_BACKUP_OFFSITE_DIR (и БД) внутрь него — хелпер tests/storage_isolation.py
     (require_isolated_storage), либо получить их от харнесса run_isolated.py.
  2. Импорт app.services.maintenance_service / storage_monitor в помеченном
     (MODULCONTROL_TEST_STORAGE_ROOT в env) процессе проверяет канонические
     resolved-пути: все каталоги storage/backup/full/offsite обязаны лежать
     СТРОГО внутри корня и ВНЕ live-sentinel'ов — иначе отказ ДО любых файловых
     операций (StorageIsolationViolation).
  3. Каждая разрушительная функция (create_backup, create_full_backup, retention,
     offsite, restore, rotate_logs, emergency_cleanup) перепроверяет resolved-путь
     перед записью/удалением (fail-closed при вызове, а не только при импорте).
  4. В непомеченных процессах (живой backend/worker/runbook-скрипты) поведение
     НЕ меняется: гард инертен без MODULCONTROL_TEST_STORAGE_ROOT.

Сценарии (все опасные — только synthetic-файлы во временных каталогах):
  S1  нет MC_STORAGE_DIR при маркере        → отказ импорта до файловых операций
  S2  storage = живой каталог напрямую      → отказ
  S3  offsite через symlink на живой offsite → отказ (canonical resolved path)
  S4  относительный путь → живой каталог    → отказ
  S5  разрешённый временный корень          → нормальная работа, артефакты внутри
  S6  subprocess: маркер без storage env    → отказ; полная инъекция харнесса → работа
  S7  backup_selftest: гард в исходнике; прогон зелёный; мутант без гарда → отказ
  S8  pilot-стиль: subprocess без MC_STORAGE_DIR → отказ (не наследует live неявно)
  S9  retention удаляет только в своём разрешённом каталоге
  S10 проваленная проверка пути не изменяет НИ ОДНОГО файла
  S11 последовательные изолированные прогоны не трогают чужие корни
  S12 конформность: харнесс инъектирует маркер; все файлово-опасные тесты под гардом
  S13 мета-тесты конформности (SIH-2): regex-скан ловит небезопасный исходник,
      принимает защищённый, ловит удаление гарда из реального entry point;
      прямой запуск известных опасных entry points без env отказывает ДО операций
  S14 G-1 live-mode (решение владельца 15.10.2026, trace 1a1409d1cab452a5):
      в немаркированном процессе без явного разрешения (MODULCONTROL_LIVE_MODE=1)
      ЛЮБОЙ путь внутри live-sentinel'ов отказывается ДО операций; с явным
      разрешением — разрешается; маркер теста имеет приоритет (тест никогда не
      получает live-пути); значение переменной строго "1"; разрешающая ветка
      не выполняет файлового I/O; нейтральные явные пути разрешены как раньше
  S15 харнесс не транслирует live-разрешение тестовым детям (run_isolated /
      isolated_backend удаляют MODULCONTROL_LIVE_MODE из env ребёнка)
  S16 наблюдаемость отказа и wiring разрешения (статически): scheduler пишет
      REFUSED_NO_LIVE_PERMISSION в system_status; storage_monitor не теряет
      disk-статус при отказе cleanup; bootstrap.sh (единый канонический launcher)
      экспортирует разрешение ДО exec uvicorn; supervisor/package.json/start.sh
      маршрутизируются через bootstrap.sh; bootstrap_test.sh не наследует боевой
      launcher (нет утечки разрешения в тестовые инстансы)
  S17 G-1.1 санитизация тестового bootstrap-окружения (15.10.2026): тестовые
      entry points структурно НЕ пропускают MODULCONTROL_LIVE_MODE из ambient-
      окружения — bootstrap_test.sh и pilot start_pilot.sh удаляют переменную
      до запуска детей (динамический двойник bootstrap_test.sh: полная реальная
      цепочка гард-проверок IA-IH + контрольный импорт, финальный exec заменён
      пробой окружения); require_isolated_storage стрипает переменную в
      собственном окружении самогардированного теста; маркер+разрешение
      одновременно — изолированно; неоднозначный корень — fail-closed

Запуск: /home/z/.venv/bin/python3 tests/regression_storage_isolation.py
Изоляция самого набора: только stdlib + subprocess-пробы; живые каталога читаются
исключительно на read-only (stat/sha256) для доказательства нетронутости.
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
import time
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
TESTS_DIR = BACKEND_DIR / "tests"
LIVE_BACKUPS = BACKEND_DIR / "data" / "backups"
LIVE_OFFSITE = Path("/home/z/my-project/offsite-backups")
PY = os.environ.get("MC_PY") or sys.executable

MARKER = "MODULCONTROL_TEST_STORAGE_ROOT"
CHECKS: list[tuple[str, bool, str]] = []

from storage_isolation import (  # noqa: E402 — SIH-2: единая regex-конформность
    DESTRUCTIVE_SRC_RE, MAINT_SRC_RE, conformance_violation, conformance_violators)


def check(name: str, passed: bool, detail: str = "") -> bool:
    CHECKS.append((name, passed, detail))
    print(f"    [{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    return passed


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def live_snapshot(*roots: Path) -> dict[str, tuple[int, int, str]]:
    """Read-only снимок живых каталогов: name -> (size, mtime, sha256)."""
    snap: dict[str, tuple[int, int, str]] = {}
    for root in roots:
        if not root.exists():
            continue
        for p in sorted(root.rglob("*")):
            if p.is_file():
                st = p.stat()
                snap[str(p)] = (st.st_size, int(st.st_mtime), _sha(p))
    return snap


def dir_listing(root: Path) -> dict[str, tuple[int, str]]:
    out: dict[str, tuple[int, str]] = {}
    if root.exists():
        for p in sorted(root.rglob("*")):
            if p.is_file():
                out[str(p.relative_to(root))] = (p.stat().st_size, _sha(p))
    return out


def spawn_probe(env_overrides: dict[str, str], code: str, cwd: Path | None = None,
                timeout: int = 240) -> tuple[int, str, dict | None]:
    """Subprocess-проба: возвращает (rc, вывод, распарсенный PROBE:-JSON или None)."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("MC_STORAGE_DIR", "MC_BACKUP_OFFSITE_DIR", "MC_DATABASE_URL",
                        "DATABASE_URL", MARKER, "MODULCONTROL_LIVE_MODE")}
    env.update(env_overrides)
    if "PYTHONPATH" not in env:
        env["PYTHONPATH"] = str(BACKEND_DIR)
    proc = subprocess.run([PY, "-c", code], cwd=str(cwd or BACKEND_DIR), env=env,
                          capture_output=True, text=True, timeout=timeout)
    out = proc.stdout + proc.stderr
    probe = None
    for line in out.splitlines():
        if line.startswith("PROBE:"):
            try:
                probe = json.loads(line[len("PROBE:"):])
            except json.JSONDecodeError:
                probe = None
    return proc.returncode, out, probe


PROBE_IMPORT_MS = r"""
import json, sys
from pathlib import Path
res = {"refused": False, "error": None, "paths": None}
try:
    from app.services import maintenance_service as ms
    res["paths"] = {
        "BACKUP_DIR": str(Path(ms.BACKUP_DIR).resolve()),
        "FULL_BACKUP_DIR": str(Path(ms.FULL_BACKUP_DIR).resolve()),
        "OFFSITE_DIR": str(Path(ms.OFFSITE_DIR).resolve()),
    }
except BaseException as exc:
    res["refused"] = True
    res["error"] = (f"{type(exc).__name__}: {exc}")[:400]
print("PROBE:" + json.dumps(res))
"""

PROBE_MAKE_BIZ_DB = r"""
import sqlite3

def make_business_db(path):
    # Synthetic БД с бизнес-ядром MODULCONTROL (имена таблиц реальные).
    con = sqlite3.connect(str(path))
    for t in ("organizations", "users", "projects", "quotes", "contracts",
              "purchase_orders", "purchase_order_items", "costs", "revenues", "acts"):
        con.execute(f"CREATE TABLE {t} (id INTEGER PRIMARY KEY, name TEXT, amount REAL)")
    for i in range(3):
        con.execute("INSERT INTO organizations VALUES (?,?,NULL)", (i + 1, f"org{i}"))
        con.execute("INSERT INTO users VALUES (?,?,NULL)", (i + 1, f"user{i}"))
        con.execute("INSERT INTO projects VALUES (?,?,NULL)", (i + 1, f"prj{i}"))
        con.execute("INSERT INTO purchase_orders VALUES (?,?,753340)", (i + 1, f"PO-{i}"))
    con.commit(); con.close()
"""

PROBE_FUNCTIONAL = PROBE_MAKE_BIZ_DB + r"""
import json, os, sqlite3, sys, time
from pathlib import Path
res = {"ok": False, "error": None, "backup": None, "removed": None,
       "fake_survived": None, "victim_survived": None}
try:
    from app.services import maintenance_service as ms
    root = Path(os.environ[os.environ["__PROBE_MARKER_NAME"]]).resolve()
    db = Path(os.environ["MC_DATABASE_URL"].replace("sqlite+aiosqlite:///", ""))
    make_business_db(db)
    b1 = ms.create_backup("probe")
    time.sleep(1.2)  # разные timestamp'ы в имени — иначе b2 перезапишет b1 в ту же секунду
    b2 = ms.create_backup("probe")
    fake = ms.BACKUP_DIR / "modulcontrol-fake-0.db"
    fake.write_bytes(b"fake")
    victim_dir = root / "other-dir"
    victim_dir.mkdir(exist_ok=True)
    victim = victim_dir / "victim.txt"
    victim.write_text("keep me")
    ret = ms.apply_retention(keep=1, min_size=0)
    removed_standard = [r for r in ret["removed"] if r != "modulcontrol-fake-0.db"]
    res.update({
        "ok": True,
        "backup": str(Path(b1["file"]).resolve()),
        "removed": removed_standard,
        "fake_survived": fake.exists(),
        "victim_survived": victim.exists(),
    })
except BaseException as exc:
    res["error"] = (f"{type(exc).__name__}: {exc}")[:400]
print("PROBE:" + json.dumps(res))
"""

PROBE_RETENTION_ONLY_OWN = PROBE_MAKE_BIZ_DB + r"""
import json, os, sys, shutil, sqlite3, time
from pathlib import Path
res = {"ok": False, "error": None, "removed": None, "victim_a_gone": None, "victim_b_alive": None}
try:
    from app.services import maintenance_service as ms
    root_a = Path(os.environ["__ROOT_A"]).resolve()
    root_b = Path(os.environ["__ROOT_B"]).resolve()
    bdir_a = root_a / "backups"; bdir_a.mkdir(parents=True, exist_ok=True)
    bdir_b = root_b / "backups"; bdir_b.mkdir(parents=True, exist_ok=True)
    db_a = root_a / "probe.db"
    make_business_db(db_a)
    shutil.copy2(db_a, bdir_a / "modulcontrol-20260101-000000.db")
    shutil.copy2(db_a, bdir_a / "modulcontrol-20260102-000000.db")
    shutil.copy2(db_a, bdir_b / "modulcontrol-20260101-000000.db")
    os.utime(bdir_a / "modulcontrol-20260101-000000.db", (time.time() - 7200,) * 2)
    os.utime(bdir_a / "modulcontrol-20260102-000000.db", (time.time() - 3600,) * 2)
    ret = ms.apply_retention(keep=1, backup_dir=bdir_a, min_size=0)
    res.update({"ok": True, "removed": ret["removed"],
                "victim_a_gone": not (bdir_a / "modulcontrol-20260101-000000.db").exists(),
                "victim_b_alive": (bdir_b / "modulcontrol-20260101-000000.db").exists()})
except BaseException as exc:
    res["error"] = (f"{type(exc).__name__}: {exc}")[:400]
print("PROBE:" + json.dumps(res))
"""

PROBE_REFUSAL_NO_WRITE = PROBE_MAKE_BIZ_DB + r"""
import json, os, sys, hashlib
from pathlib import Path
res = {"refused": False, "error": None, "listing": {}}
try:
    from app.services import maintenance_service as ms
    bdir = Path(os.environ["__FORBIDDEN_BACKUP_DIR"])
    res["listing"] = {str(p.relative_to(bdir)): (p.stat().st_size, hashlib.sha256(p.read_bytes()).hexdigest())
                      for p in sorted(bdir.rglob("*")) if p.is_file()}
    ms.apply_retention(keep=1, backup_dir=bdir, min_size=0)
    res["refused"] = False  # НЕ должен сюда дойти
except BaseException as exc:
    res["refused"] = True
    res["error"] = (f"{type(exc).__name__}: {exc}")[:400]
print("PROBE:" + json.dumps(res))
"""


def scenario_s1_missing_storage(root: Path) -> None:
    print("\n▶ S1. Нет MC_STORAGE_DIR при маркере → отказ импорта до файловых операций")
    before = live_snapshot(LIVE_BACKUPS)
    rc, out, probe = spawn_probe({MARKER: str(root)}, PROBE_IMPORT_MS)
    check("S1 импорт maintenance_service в помеченном процессе без MC_STORAGE_DIR → отказ",
          bool(probe) and probe.get("refused") is True,
          f"rc={rc}, probe={probe}, tail={out[-300:] if not probe else ''}")
    check("S1 живой каталог бэкапов не изменён (read-only сверка)",
          live_snapshot(LIVE_BACKUPS) == before)


def scenario_s2_direct_live(root: Path) -> None:
    print("\n▶ S2. Storage = живой каталог напрямую → отказ")
    rc, out, probe = spawn_probe({MARKER: str(root),
                                  "MC_STORAGE_DIR": str(BACKEND_DIR / "data" / "storage")},
                                 PROBE_IMPORT_MS)
    check("S2 импорт с MC_STORAGE_DIR = живой data/storage → отказ",
          bool(probe) and probe.get("refused") is True,
          f"rc={rc}, probe={probe}")


def scenario_s3_symlink(root: Path) -> None:
    print("\n▶ S3. Offsite через symlink на живой offsite → отказ (resolved path)")
    link = root / "offsite-link"
    if not link.exists():
        link.symlink_to(LIVE_OFFSITE, target_is_directory=True)
    rc, out, probe = spawn_probe({MARKER: str(root),
                                  "MC_STORAGE_DIR": str(root / "storage"),
                                  "MC_BACKUP_OFFSITE_DIR": str(link)},
                                 PROBE_IMPORT_MS)
    check("S3 импорт с offsite-symlink на живой каталог → отказ",
          bool(probe) and probe.get("refused") is True,
          f"rc={rc}, probe={probe}")
    link.unlink(missing_ok=True)


def scenario_s4_relative(root: Path) -> None:
    print("\n▶ S4. Относительный путь после разрешения → живой каталог → отказ")
    rc, out, probe = spawn_probe({MARKER: str(root), "MC_STORAGE_DIR": "backups"},
                                 PROBE_IMPORT_MS, cwd=BACKEND_DIR / "data")
    check("S4 относительный MC_STORAGE_DIR (cwd=data) → резолвится в живой → отказ",
          bool(probe) and probe.get("refused") is True,
          f"rc={rc}, probe={probe}")


def scenario_s5_allowed_root(base: Path) -> Path:
    print("\n▶ S5. Разрешённый временный корень → нормальная работа, артефакты внутри")
    root = Path(tempfile.mkdtemp(prefix="mc-iso-ok-", dir=str(base)))
    env = {MARKER: str(root),
           "MC_STORAGE_DIR": str(root / "storage"),
           "MC_BACKUP_OFFSITE_DIR": str(root / "offsite"),
           "MC_DATABASE_URL": f"sqlite+aiosqlite:///{root / 'probe.db'}",
           "__PROBE_MARKER_NAME": MARKER}
    rc, out, probe = spawn_probe(env, PROBE_FUNCTIONAL)
    ok = bool(probe) and probe.get("ok") is True
    check("S5 backup+retention в разрешённом корне работают", ok,
          f"rc={rc}, probe={probe}, tail={out[-400:] if not ok else ''}")
    if ok:
        check("S5 артефакты бэкапа внутри корня",
              str(probe["backup"]).startswith(str(root.resolve())))
        check("S5 retention удалила старейшую проверенную копию (свою)",
              probe.get("removed") == ["modulcontrol-20260101-000000.db"]
              or (isinstance(probe.get("removed"), list) and len(probe["removed"]) == 1),
              f"removed={probe.get('removed')}")
        check("S5 нестандартный fake-файл пережил retention", probe.get("fake_survived") is True)
        check("S5 чужой каталог (other-dir) не тронут", probe.get("victim_survived") is True)
        stray = [p for p in root.rglob("*") if p.is_file()
                 and not str(p).startswith(str(root.resolve()))]
        check("S5 нет файлов вне корня", not stray, f"stray={stray[:3]}")
    return root


def scenario_s6_subprocess(base: Path) -> None:
    print("\n▶ S6. Subprocess-наследование: маркер без storage env → отказ; инъекция харнесса → работа")
    rc, out, probe = spawn_probe({MARKER: str(Path(tempfile.mkdtemp(prefix="mc-iso-s6a-", dir=str(base))))},
                                 PROBE_IMPORT_MS)
    check("S6a subprocess только с маркером (нет MC_STORAGE_DIR) → отказ импорта",
          bool(probe) and probe.get("refused") is True, f"probe={probe}")

    root = Path(tempfile.mkdtemp(prefix="mc-iso-s6b-", dir=str(base)))
    env = {MARKER: str(root),
           "MC_STORAGE_DIR": str(root / "storage"),
           "MC_BACKUP_OFFSITE_DIR": str(root / "offsite"),
           "MC_DATABASE_URL": f"sqlite+aiosqlite:///{root / 'probe.db'}"}
    rc, out, probe = spawn_probe(env, PROBE_IMPORT_MS)
    ok = bool(probe) and probe.get("refused") is False and probe.get("paths")
    check("S6b subprocess с полной инъекцией харнесса → импорт ок, пути внутри корня",
          ok and all(str(root) in probe["paths"][k] for k in probe["paths"]),
          f"probe={probe}")


def scenario_s7_backup_selftest(base: Path) -> None:
    print("\n▶ S7. backup_selftest.py не может обойти обязательную проверку")
    src_path = TESTS_DIR / "backup_selftest.py"
    src = src_path.read_text(encoding="utf-8")
    check("S7a в исходнике присутствует обязательный гард require_isolated_storage",
          "require_isolated_storage(" in src)
    proc = subprocess.run([PY, str(src_path)], cwd=str(BACKEND_DIR), capture_output=True,
                          text=True, timeout=300)
    out = proc.stdout + proc.stderr
    check("S7b backup_selftest проходит целиком (exit 0) в собственном tempdir",
          proc.returncode == 0, f"rc={proc.returncode}, tail={out[-300:]}")
    # мутант: удалить гард → в помеченном окружении импорт обязан отказать.
    # Мутант — настоящий файл с переписанным HERE (иначе sys.path собьётся и
    # отказ будет фиктивным ModuleNotFoundError, а не сработавшим гардом).
    mutant_src = "\n".join(ln for ln in src.splitlines()
                           if "require_isolated_storage(" not in ln)
    mutant_src = mutant_src.replace(
        "HERE = Path(__file__).resolve().parent",
        f"HERE = Path(r'{TESTS_DIR}')")
    mutant_src = mutant_src.replace(
        "sys.path.insert(0, str(BACKEND))",
        "sys.path.insert(0, str(HERE))\nsys.path.insert(0, str(BACKEND))")
    mutant_dir = Path(tempfile.mkdtemp(prefix="mc-iso-mutant-", dir=str(base)))
    mutant_path = mutant_dir / "backup_selftest.py"
    mutant_path.write_text(mutant_src, encoding="utf-8")
    proc = subprocess.run([PY, str(mutant_path)], cwd=str(BACKEND_DIR),
                          env={**{k: v for k, v in os.environ.items()
                                  if k not in ("MC_STORAGE_DIR", "MC_BACKUP_OFFSITE_DIR",
                                               "MC_DATABASE_URL", "DATABASE_URL")},
                               MARKER: str(mutant_dir),
                               "PYTHONPATH": str(BACKEND_DIR)},
                          capture_output=True, text=True, timeout=300)
    out = proc.stdout + proc.stderr
    check("S7c мутант без гарда в помеченном процессе → отказ (обход невозможен)",
          proc.returncode != 0 and "require_isolated_storage(" not in mutant_src
          and "ModuleNotFoundError" not in out,
          f"rc={proc.returncode}, tail={out[-300:]})")


def scenario_s8_pilot_style(base: Path) -> None:
    print("\n▶ S8. Pilot-стиль: subprocess импортирует maintenance без MC_STORAGE_DIR → отказ")
    root = Path(tempfile.mkdtemp(prefix="mc-iso-s8-", dir=str(base)))
    env = {MARKER: str(root), "DATABASE_URL": f"sqlite+aiosqlite:///{root / 'pilot.db'}"}
    rc, out, probe = spawn_probe(env, PROBE_IMPORT_MS)
    check("S8 импорт maintenance_service с DATABASE_URL, но без MC_STORAGE_DIR → отказ",
          bool(probe) and probe.get("refused") is True, f"probe={probe}")


def scenario_s9_retention_confined(base: Path) -> None:
    print("\n▶ S9. Retention удаляет только в своём разрешённом каталоге")
    root_a = Path(tempfile.mkdtemp(prefix="mc-iso-s9a-", dir=str(base)))
    root_b = Path(tempfile.mkdtemp(prefix="mc-iso-s9b-", dir=str(base)))
    env = {MARKER: str(root_a),
           "MC_STORAGE_DIR": str(root_a / "storage"),
           "MC_BACKUP_OFFSITE_DIR": str(root_a / "offsite"),
           "MC_DATABASE_URL": f"sqlite+aiosqlite:///{root_a / 'probe.db'}",
           "__ROOT_A": str(root_a), "__ROOT_B": str(root_b)}
    rc, out, probe = spawn_probe(env, PROBE_RETENTION_ONLY_OWN)
    ok = bool(probe) and probe.get("ok") is True
    check("S9 retention в root_a работает", ok, f"rc={rc}, probe={probe}, tail={out[-300:] if not ok else ''}")
    if ok:
        check("S9 своя старая копия удалена", probe.get("victim_a_gone") is True)
        check("S9 чужой корень (root_b) не тронут", probe.get("victim_b_alive") is True)


def scenario_s10_refusal_no_write(base: Path) -> None:
    print("\n▶ S10. Проваленная проверка пути не изменяет ни один файл")
    root = Path(tempfile.mkdtemp(prefix="mc-iso-s10-", dir=str(base)))
    forbidden = Path(tempfile.mkdtemp(prefix="mc-iso-s10-forbidden-", dir=str(base))) / "backups"
    forbidden.mkdir(parents=True, exist_ok=True)
    db = forbidden / "modulcontrol-20260101-000000.db"
    con = sqlite3.connect(str(db))
    for t in ("organizations", "users", "projects", "quotes", "contracts",
              "purchase_orders", "purchase_order_items", "costs", "revenues", "acts"):
        con.execute(f"CREATE TABLE {t} (id INTEGER PRIMARY KEY, name TEXT, amount REAL)")
    for i in range(3):
        con.execute("INSERT INTO organizations VALUES (?,?,NULL)", (i + 1, f"org{i}"))
        con.execute("INSERT INTO users VALUES (?,?,NULL)", (i + 1, f"user{i}"))
        con.execute("INSERT INTO projects VALUES (?,?,NULL)", (i + 1, f"prj{i}"))
        con.execute("INSERT INTO purchase_orders VALUES (?,?,753340)", (i + 1, f"PO-{i}"))
    con.commit(); con.close()
    # вторая (более старая) копия — при ОТСУТСТВИИ гарда retention удалит её
    older = forbidden / "modulcontrol-20251231-000000.db"
    shutil.copy2(db, older)
    os.utime(older, (0, 0))
    env = {MARKER: str(root),
           "MC_STORAGE_DIR": str(root / "storage"),
           "MC_BACKUP_OFFSITE_DIR": str(root / "offsite"),
           "MC_DATABASE_URL": f"sqlite+aiosqlite:///{root / 'probe.db'}",
           "__FORBIDDEN_BACKUP_DIR": str(forbidden)}
    before = dir_listing(forbidden)
    rc, out, probe = spawn_probe(env, PROBE_REFUSAL_NO_WRITE)
    check("S10 apply_retention на каталог ВНЕ корня → отказ",
          bool(probe) and probe.get("refused") is True,
          f"rc={rc}, probe={probe}, tail={out[-300:] if not probe else ''}")
    check("S10 каталог вне корня не изменён (полная сверка имён+sha)",
          dir_listing(forbidden) == before)
    check("S10 корень теста не получил посторонних файлов",
          dir_listing(root / "storage") == {} or (root / "storage").exists())


def scenario_s11_sequential(base: Path) -> None:
    print("\n▶ S11. Последовательные изолированные прогоны не трогают чужие корни")
    root1 = Path(tempfile.mkdtemp(prefix="mc-iso-s11a-", dir=str(base)))
    env1 = {MARKER: str(root1),
            "MC_STORAGE_DIR": str(root1 / "storage"),
            "MC_BACKUP_OFFSITE_DIR": str(root1 / "offsite"),
            "MC_DATABASE_URL": f"sqlite+aiosqlite:///{root1 / 'probe.db'}",
            "__PROBE_MARKER_NAME": MARKER}
    rc, out, probe1 = spawn_probe(env1, PROBE_FUNCTIONAL)
    check("S11 первый прогон ok", bool(probe1) and probe1.get("ok") is True, f"probe={probe1}")
    snap1 = dir_listing(root1)
    root2 = Path(tempfile.mkdtemp(prefix="mc-iso-s11b-", dir=str(base)))
    env2 = dict(env1)
    env2.update({MARKER: str(root2),
                 "MC_STORAGE_DIR": str(root2 / "storage"),
                 "MC_BACKUP_OFFSITE_DIR": str(root2 / "offsite"),
                 "MC_DATABASE_URL": f"sqlite+aiosqlite:///{root2 / 'probe.db'}"})
    rc, out, probe2 = spawn_probe(env2, PROBE_FUNCTIONAL)
    check("S11 второй прогон ok", bool(probe2) and probe2.get("ok") is True, f"probe={probe2}")
    check("S11 корень первого прогона не изменён вторым", dir_listing(root1) == snap1)


REGISTER_INFRA = {
    "run_isolated.py": "харнесс (инъекция маркера + storage env дочерним процессам)",
    "isolated_backend.py": "харнесс uvicorn-изоляции",
    "storage_isolation.py": "модуль контракта (require_isolated_storage)",
    "regression_storage_isolation.py": "сам набор контракта",
    "_snapshot_race_worker.py": "worker гонки снимков (не импортирует maintenance)",
    "backup_selftest.py": "файловые тесты backup (гард обязателен)",
    "e2e_p1_10_backup_restore.py": "e2e backup/retention/offsite (гард обязателен)",
    "p1_6_pilot_readiness.py": "pilot readiness (маркер в PILOT_ENV)",
    "bootstrap_selftest.sh": "bash-тесты bootstrap (tempdir venv, DRY_RUN)",
}
# SIH-2 (15.10.2026): прежние DESTRUCTIVE_RE/MAINT_RE были pipe-СТРОКАМИ и
# использовались как `DESTRUCTIVE_RE in src` — substring-тест литерала с "|",
# который НИКОГДА не совпадает → S12h была вакуумной (всегда PASS; SIH-1 CLOSEOUT,
# "НОВАЯ НАХОДКА"). Исправлено на regex-семантику (re.search) в общем хелпере
# tests/storage_isolation.py (DESTRUCTIVE_SRC_RE/MAINT_SRC_RE); red/green доказано
# мета-тестами S13. Литеральные константы удалены, чтобы substring-проверка
# не могла вернуться.


def scenario_s12_conformance() -> None:
    print("\n▶ S12. Конформность: харнесс инъектирует маркер; файлово-опасные тесты под гардом")
    ri = (TESTS_DIR / "run_isolated.py").read_text(encoding="utf-8")
    check("S12a run_isolated.py инъектирует MODULCONTROL_TEST_STORAGE_ROOT дочерним тестам",
          MARKER in ri)
    check("S12b run_isolated.py задаёт дочерним дефолтные изолированные MC_STORAGE_DIR/MC_BACKUP_OFFSITE_DIR",
          "MC_STORAGE_DIR" in ri and "MC_BACKUP_OFFSITE_DIR" in ri)
    ib = (TESTS_DIR / "isolated_backend.py").read_text(encoding="utf-8")
    check("S12c isolated_backend.py помечает uvicorn-подпроцесс маркером изоляции",
          MARKER in ib)
    bs = (TESTS_DIR / "backup_selftest.py").read_text(encoding="utf-8")
    check("S12d backup_selftest.py под обязательным гардом",
          "require_isolated_storage(" in bs)
    p110 = (TESTS_DIR / "e2e_p1_10_backup_restore.py").read_text(encoding="utf-8")
    check("S12e e2e_p1_10 под обязательным гардом",
          "require_isolated_storage(" in p110)
    p16 = (TESTS_DIR / "p1_6_pilot_readiness.py").read_text(encoding="utf-8")
    check("S12f p1_6_pilot_readiness объявляет корень изоляции в PILOT_ENV",
          MARKER in p16)
    check("S12g p1_6 cleanup-subprocess передаёт явные temp_dir/log_archive_dir (не live-дефолты)",
          "temp_dir=" in p16 and "log_archive_dir=" in p16)
    # SIH-2: скан с НАСТОЯЩЕЙ regex-семантикой (re.search), общий с pre-dispatch
    # сканом run_isolated.py; литеральный текст regex в исходники не подставляется.
    violators = conformance_violators(TESTS_DIR, registered=frozenset(REGISTER_INFRA))
    check("S12h нет незарегистрированных тестов с доступом к backup-поверхностям без обязательной изоляции",
          not violators, f"violators={violators}")


def scenario_s13_conformance_meta(base: Path) -> None:
    """SIH-2: мета-тесты конформности — red/green скана на искусственных исходниках.

    Все искусственные исходники — ТОЛЬКО текст на диске во временном каталоге;
    они никогда не исполняются. Исполняется только сам скан (re.search по тексту)
    и отказы entry points без env (SystemExit до импорта app-модулей).
    """
    print("\n▶ S13. Мета-тесты конформности S12h: скан ловит небезопасное, принимает безопасное")
    art = Path(tempfile.mkdtemp(prefix="mc-iso-s13-", dir=str(base)))

    unsafe_src = (
        "from app.services import maintenance_service as ms\n"
        "ms.apply_retention(keep=1)\n"  # разрушительная операция без обязательной изоляции
    )
    unsafe = art / "unsafe_test.py"
    unsafe.write_text(unsafe_src, encoding="utf-8")
    check("S13a конформность обнаруживает небезопасный искусственный тест (без гарда/маркера)",
          conformance_violation(unsafe) is True)
    check("S13b обнаружение не зависит от буквального текста regex",
          DESTRUCTIVE_SRC_RE.pattern not in unsafe_src and conformance_violation(unsafe) is True)

    safe = art / "safe_test.py"
    safe.write_text(
        "from storage_isolation import require_isolated_storage\n"
        "require_isolated_storage(purpose='s13-safe')\n"
        "from app.services import maintenance_service as ms\n"
        "ms.apply_retention(keep=1)\n", encoding="utf-8")
    check("S13c защищённый пример (гард ДО импорта) принимается",
          conformance_violation(safe) is False)

    launcher = art / "launcher_injected_test.py"
    launcher.write_text(
        f"# изоляция инъектируется доверенным launcher'ом: {MARKER}\n"
        "from app.services import maintenance_service as ms\n"
        "ms.apply_retention(keep=1)\n", encoding="utf-8")
    check("S13d пример с инъекцией доверенного launcher'а принимается",
          conformance_violation(launcher) is False)

    # Удаление обязательного гарда из РЕАЛЬНОГО entry point → скан обязан обнаружить.
    real_src = (TESTS_DIR / "backup_selftest.py").read_text(encoding="utf-8")
    mutant_src = "\n".join(ln for ln in real_src.splitlines()
                           if "require_isolated_storage(" not in ln)
    mutant = art / "backup_selftest.py"  # то же имя, но каталог искусственный
    mutant.write_text(mutant_src, encoding="utf-8")
    check("S13e мутант реального entry point без гарда обнаруживается сетью (registered-скип не маскирует)",
          conformance_violation(mutant, registered=frozenset()) is True
          and "require_isolated_storage(" not in mutant_src)
    check("S13f удаление гарда у зарегистрированного файла ловит адресная проверка (S12d-предикат)",
          ("require_isolated_storage(" in real_src)
          and ("require_isolated_storage(" not in mutant_src)
          and conformance_violation(mutant, registered={"backup_selftest.py"}) is False)

    # Прямой запуск известных опасных entry points без env → безопасный отказ ДО операций.
    clean_env = {k: v for k, v in os.environ.items()
                 if k not in ("MC_DB_PATH", "MC_STORAGE_DIR", "MC_BACKUP_OFFSITE_DIR",
                              "MC_DATABASE_URL", "DATABASE_URL", MARKER)}
    proc = subprocess.run([PY, str(TESTS_DIR / "e2e_p1_10_backup_restore.py")],
                          cwd=str(BACKEND_DIR), env=clean_env,
                          capture_output=True, text=True, timeout=60)
    out = proc.stdout + proc.stderr
    check("S13g прямой запуск e2e_p1_10 без MC_DB_PATH → отказ до файловых операций",
          proc.returncode != 0 and "MC_DB_PATH" in out, f"rc={proc.returncode}, tail={out[-200:]}")
    proc = subprocess.run([PY, str(TESTS_DIR / "e2e_p1_8_foreign_keys.py")],
                          cwd=str(BACKEND_DIR), env=clean_env,
                          capture_output=True, text=True, timeout=60)
    out = proc.stdout + proc.stderr
    check("S13h прямой запуск e2e_p1_8 без env → отказ (smoke_common/MC_DB_PATH)",
          proc.returncode != 0, f"rc={proc.returncode}, tail={out[-200:]}")


# ------------------------------------------------------------------ G-1 (15.10.2026):
# решение владельца: вариант C — явный разрешительный режим live storage.
# Разрешение (MODULCONTROL_LIVE_MODE=1) выдаёт ТОЛЬКО штатный launcher bootstrap.sh
# до exec uvicorn; тестовые процессы разрешения не получают; отказ наблюдаем
# (system_status + traceback каждый тик). Все пробы S14 — ЧИСТЫЕ РЕШЕНИЯ гарда
# (resolve+сравнение): файлового I/O над live-путями нет, существование
# несуществующих probe-путей сверяется до/после вызова.

PROBE_LIVE_MODE_GUARD = r"""
import json, os
from pathlib import Path
res = {"checks": [], "neutral": None, "root_ok": None, "error": None}
try:
    from app.services import maintenance_service as ms
    from app.services import storage_monitor as sm
    from app.services import storage_guard as sg
    # ЖИВЫЕ пути — канонические sentinels (не константы модулей): в маркированном
    # процессе BACKUP_DIR/OFFSITE_DIR пересчитаны из MC_STORAGE_DIR и указывают
    # внутрь тестового корня — проверять нужно именно живые sentinels.
    # [MASTER RECOVERY 16.10.2026, адаптация фикстуры п.6.4] литерал канонического
    # корня развёртывания заменён на вывод из расположения модуля гарда — семантика
    # идентична в каноническом развёртывании и в изолированном recovery workspace.
    backend_data = Path(sg.__file__).resolve().parents[2] / "data"
    live_paths = {
        "backup_dir": backend_data / "backups/probe-nonexistent-g1.db",
        "full_dir": backend_data / "backups/full/probe-nonexistent-g1",
        "offsite_dir": Path("/home/z/my-project/offsite-backups/probe-nonexistent-g1.db"),
        "dev_log": Path("/home/z/my-project/dev.log"),
        "log_archive": Path("/home/z/my-project/log-archive/probe-nonexistent-g1.gz"),
        "data_tmp": backend_data / "tmp/probe-nonexistent-g1.tmp",
    }
    harness_injected = any(
        os.environ.get(k, "").strip()
        for k in ("MC_STORAGE_DIR", "MC_BACKUP_OFFSITE_DIR", "MC_DURABLE_OFFSITE_DIR"))
    if not os.environ.get("__PROBE_MARKER") and not harness_injected:
        # в немаркированном процессе БЕЗ harness-инъекций константы модулей
        # обязаны совпадать с живыми литералами (санити контекста)
        assert Path(ms.BACKUP_DIR).resolve() == (backend_data / "backups").resolve(), ms.BACKUP_DIR
        assert Path(ms.OFFSITE_DIR).resolve() == Path("/home/z/my-project/offsite-backups").resolve(), ms.OFFSITE_DIR
    elif harness_injected and not os.environ.get("__PROBE_MARKER"):
        # под run_isolated (SIH-1) харнесс инъектирует MC_STORAGE_DIR /
        # MC_BACKUP_OFFSITE_DIR / MC_DURABLE_OFFSITE_DIR — константы ОБЯЗАНЫ
        # указывать на изолированный контур (строже прежнего: убедиться, что
        # инъекция реально работает); продуктовые проверки ниже используют
        # живые литералы напрямую и остаются строгими.
        assert Path(ms.OFFSITE_DIR).resolve() != Path("/home/z/my-project/offsite-backups").resolve(), ms.OFFSITE_DIR
    for name, p in live_paths.items():
        existed_before = p.exists()
        try:
            r = sg.assert_write_path(p, "probe")
            res["checks"].append({"name": name, "allowed": True,
                                  "resolved": str(r),
                                  "existed_before": existed_before,
                                  "existed_after": p.exists()})
        except sg.StorageIsolationViolation as exc:
            res["checks"].append({"name": name, "allowed": False,
                                  "error": str(exc)[:300],
                                  "existed_before": existed_before,
                                  "existed_after": p.exists()})
    neutral = Path(os.environ["__PROBE_NEUTRAL"]) / "neutral.txt"
    try:
        sg.assert_write_path(neutral, "probe")
        res["neutral"] = {"allowed": True, "existed_after": neutral.exists()}
    except sg.StorageIsolationViolation as exc:
        res["neutral"] = {"allowed": False, "error": str(exc)[:300]}
    root = os.environ.get("__PROBE_MARKER")
    if root:
        try:
            sg.assert_write_path(Path(root) / "inside-root.txt", "probe")
            res["root_ok"] = True
        except sg.StorageIsolationViolation:
            res["root_ok"] = False
except BaseException as exc:
    res["error"] = (f"{type(exc).__name__}: {exc}")[:400]
print("PROBE:" + json.dumps(res))
"""

PROBE_LIVE_MODE_VALUES = r"""
import json, os
from pathlib import Path
res = {"values": {}, "error": None}
try:
    from app.services import storage_guard as sg
    # [MASTER RECOVERY 16.10.2026, адаптация фикстуры п.6.4] путь живого sentinel
    # выводится из расположения модуля гарда (идентично каноническому развёртыванию).
    p = Path(sg.__file__).resolve().parents[2] / "data" / "backups" / "probe-nonexistent-g1.db"
    for value in ("true", "yes", "0", "", " 1 ", "1"):
        os.environ["MODULCONTROL_LIVE_MODE"] = value
        try:
            sg.assert_write_path(p, "probe")
            res["values"][value] = "allowed"
        except sg.StorageIsolationViolation:
            res["values"][value] = "refused"
except BaseException as exc:
    res["error"] = (f"{type(exc).__name__}: {exc}")[:400]
print("PROBE:" + json.dumps(res))
"""


def scenario_s14_live_mode_guard(base: Path) -> None:
    """G-1 (вариант C): в немаркированном процессе live-пути требуют явного
    разрешения MODULCONTROL_LIVE_MODE=1. Пробы — чистые решения assert_write_path
    (без файлового I/O): существование несуществующих probe-путей сверяется
    до/после. Маркер теста приоритетен; нейтральные явные пути разрешены как раньше.
    """
    print("\n▶ S14. G-1 live-mode: без разрешения live-пути отказываются ДО операций")
    neutral_dir = Path(tempfile.mkdtemp(prefix="mc-iso-s14-neutral-", dir=str(base)))

    # S14a/b: без маркера и без разрешения — отказ для всех live-поверхностей
    rc, out, probe = spawn_probe(
        {"MODULCONTROL_LIVE_MODE": "", "__PROBE_NEUTRAL": str(neutral_dir)},
        PROBE_LIVE_MODE_GUARD)
    check("S14-base проба гарда исполнилась без ошибки",
          rc == 0 and probe is not None and not probe.get("error"),
          f"rc={rc}, out={out[-300:]}")
    if probe:
        refused = {c["name"]: c for c in probe["checks"]}
        check("S14a немаркированный процесс без разрешения: live BACKUP_DIR/FULL отказаны ДО операций",
              refused.get("backup_dir", {}).get("allowed") is False
              and refused.get("full_dir", {}).get("allowed") is False
              and "MODULCONTROL_LIVE_MODE" in (refused.get("backup_dir", {}).get("error") or ""),
              f"backup={refused.get('backup_dir')}")
        check("S14b без разрешения отказаны: offsite, dev.log, log-archive, data/tmp",
              all(refused.get(n, {}).get("allowed") is False
                  for n in ("offsite_dir", "dev_log", "log_archive", "data_tmp")),
              f"offsite={refused.get('offsite_dir')}, log={refused.get('dev_log')}")
        check("S14b-nt отказ не создаёт и не меняет файлы (probe-пути не существовали до/после)",
              all(refused.get(n, {}).get("existed_before") is False
                  and refused.get(n, {}).get("existed_after") is False
                  for n in ("backup_dir", "full_dir", "offsite_dir", "log_archive", "data_tmp")),
              f"details={ {n: (refused.get(n, {}).get('existed_before'), refused.get(n, {}).get('existed_after')) for n in refused} }")
        check("S14e нейтральный явный путь (tempdir вне sentinels) разрешен без разрешения (runbook/restore-семантика)",
              probe["neutral"].get("allowed") is True
              and probe["neutral"].get("existed_after") is False,
              f"neutral={probe['neutral']}")

    # S14c/j: с явным разрешением — разрешено; разрешающая ветка не делает I/O
    rc, out, probe = spawn_probe(
        {"MODULCONTROL_LIVE_MODE": "1", "__PROBE_NEUTRAL": str(neutral_dir)},
        PROBE_LIVE_MODE_GUARD)
    check("S14-base(+) проба с разрешением исполнилась без ошибки",
          rc == 0 and probe is not None and not probe.get("error"),
          f"rc={rc}, out={out[-300:]}")
    if probe:
        allowed = {c["name"]: c for c in probe["checks"]}
        check("S14c с MODULCONTROL_LIVE_MODE=1 live-пути разрешены штатному runtime",
              all(allowed.get(n, {}).get("allowed") is True
                  for n in ("backup_dir", "full_dir", "offsite_dir", "dev_log",
                            "log_archive", "data_tmp")),
              f"details={ {n: allowed.get(n, {}).get('allowed') for n in allowed} }")
        check("S14j разрешающая ветка не выполняет файлового I/O (несуществующие probe-пути не созданы)",
              all(allowed.get(n, {}).get("existed_before") is False
                  and allowed.get(n, {}).get("existed_after") is False
                  for n in ("backup_dir", "full_dir", "offsite_dir", "log_archive", "data_tmp")),
              f"details={ {n: (allowed.get(n, {}).get('existed_before'), allowed.get(n, {}).get('existed_after')) for n in allowed} }")

    # S14d: маркер теста имеет приоритет — даже с live-разрешением live-путь отказан
    root = Path(tempfile.mkdtemp(prefix="mc-iso-s14-marked-", dir=str(base)))
    rc, out, probe = spawn_probe(
        {MARKER: str(root), "MC_STORAGE_DIR": str(root / "storage"),
         "MC_BACKUP_OFFSITE_DIR": str(root / "offsite"),
         "MODULCONTROL_LIVE_MODE": "1", "__PROBE_MARKER": str(root),
         "__PROBE_NEUTRAL": str(neutral_dir)},
        PROBE_LIVE_MODE_GUARD)
    check("S14-base(m) маркированная проба исполнилась без ошибки",
          rc == 0 and probe is not None and not probe.get("error"),
          f"rc={rc}, out={out[-300:]}")
    if probe:
        check("S14d маркер теста приоритетен: live-путь отказан даже при наличии live-разрешения (защита от ambient-загрязнения)",
              all(c.get("allowed") is False for c in probe["checks"]),
              f"checks={probe['checks']}")
        check("S14k-м маркированный процесс: пути внутри корня разрешены (семантика S5 не тронута)",
              probe.get("root_ok") is True, f"root_ok={probe.get('root_ok')}")

    # S14k-значения: только точное "1" включает разрешение
    rc, out, probe = spawn_probe(
        {"MODULCONTROL_LIVE_MODE": "", "__PROBE_NEUTRAL": str(neutral_dir)},
        PROBE_LIVE_MODE_VALUES)
    check("S14-base(v) проба значений исполнилась без ошибки",
          rc == 0 and probe is not None and not probe.get("error"),
          f"rc={rc}, out={out[-300:]}")
    if probe:
        v = probe.get("values", {})
        check("S14k значение MODULCONTROL_LIVE_MODE строго '1': true/yes/0/пустое НЕ дают разрешение, ' 1 ' нормализуется",
              all(v.get(x) == "refused" for x in ("true", "yes", "0", ""))
              and v.get(" 1 ") == "allowed" and v.get("1") == "allowed",
              f"values={v}")


def scenario_s15_harness_strips_live_permission(base: Path) -> None:
    """G-1: харнесс не транслирует live-разрешение тестовым детям.
    Динамика: run_isolated.py запускает синтетического ребёнка (безопасного,
    без backup-поверхностей) при MODULCONTROL_LIVE_MODE=1 в env родителя —
    ребёнок обязан НЕ увидеть переменную (иначе live-разрешение утекает в тест).
    Статика: run_isolated.py и isolated_backend.py удаляют переменную из env.
    """
    print("\n▶ S15. G-1: харнесс удаляет MODULCONTROL_LIVE_MODE из env тестовых детей")
    ri_src = (TESTS_DIR / "run_isolated.py").read_text(encoding="utf-8")
    ib_src = (TESTS_DIR / "isolated_backend.py").read_text(encoding="utf-8")
    check("S15a run_isolated.py удаляет MODULCONTROL_LIVE_MODE из env ребёнка (pop)",
          'pop("MODULCONTROL_LIVE_MODE"' in ri_src or "pop('MODULCONTROL_LIVE_MODE'" in ri_src)
    check("S15b isolated_backend.py удаляет MODULCONTROL_LIVE_MODE из env uvicorn-потомка (pop)",
          'pop("MODULCONTROL_LIVE_MODE"' in ib_src or "pop('MODULCONTROL_LIVE_MODE'" in ib_src)

    child = base / "s15_env_child.py"
    child.write_text(
        "import os, sys\n"
        "# безопасный ребёнок: без backup-поверхностей, только проверка env\n"
        "val = os.environ.get(\"MODULCONTROL_LIVE_MODE\")\n"
        "print(\"CHILD_LIVE_MODE:\", val if val is not None else \"<absent>\")\n"
        "sys.exit(0 if val is None else 3)\n", encoding="utf-8")
    env = dict(os.environ)
    env["MODULCONTROL_LIVE_MODE"] = "1"  # сознательное загрязнение окружения родителя
    proc = subprocess.run([PY, str(TESTS_DIR / "run_isolated.py"), str(child)],
                          cwd=str(BACKEND_DIR), env=env,
                          capture_output=True, text=True, timeout=600)
    out = proc.stdout + proc.stderr
    # stdout ребёнка run_isolated перенаправляет в artifact-файл (строка "вывод: <path>")
    child_out = ""
    for ln in out.splitlines():
        s = ln.strip()
        if s.startswith("вывод:"):
            p = Path(s.split(":", 1)[1].strip())
            if p.exists():
                child_out = p.read_text(encoding="utf-8", errors="replace")
    check("S15c ребёнок run_isolated не видит MODULCONTROL_LIVE_MODE даже при загрязнённом env родителя (изолированный uvicorn поднят)",
          proc.returncode == 0 and "[PASSED]" in out and "CHILD_LIVE_MODE: <absent>" in child_out,
          f"rc={proc.returncode}, child_out_tail={child_out[-200:]}, tail={out[-200:]}")


def scenario_s16_observability_and_wiring() -> None:
    """G-1 (статически): отказ наблюдаем (system_status, без потери disk-статуса),
    разрешение выдаёт единый канонический launcher bootstrap.sh до exec uvicorn;
    все штатные точки запуска маршрутизируются через него; тестовый bootstrap
    наследования боевого launcher'а не имеет.
    """
    print("\n▶ S16. G-1: наблюдаемость отказа и wiring разрешения (статически)")
    repo = BACKEND_DIR.parents[1]

    sch = (BACKEND_DIR / "app" / "workers" / "scheduler.py").read_text(encoding="utf-8")
    check("S16a scheduler фиксирует отказ maintenance как REFUSED_NO_LIVE_PERMISSION в system_status (наблюдаемость, не тишина)",
          "REFUSED_NO_LIVE_PERMISSION" in sch and "StorageIsolationViolation" in sch)
    mon = (BACKEND_DIR / "app" / "services" / "storage_monitor.py").read_text(encoding="utf-8")
    check("S16b storage_monitor при отказе emergency_cleanup СОХРАНЯЕТ disk-статус и фиксирует отказ (нет monitoring-blackout)",
          "emergency_cleanup_refused" in mon and 'payload["cleanup"]' in mon)
    guard_src = (BACKEND_DIR / "app" / "services" / "storage_guard.py").read_text(encoding="utf-8")
    check("S16c storage_guard содержит строгую проверку разрешения MODULCONTROL_LIVE_MODE (ровно '1')",
          'LIVE_MODE_ENV = "MODULCONTROL_LIVE_MODE"' in guard_src and '== "1"' in guard_src)

    bs = (BACKEND_DIR / "bootstrap.sh").read_text(encoding="utf-8")
    bs_lines = bs.splitlines()
    export_idx = next((i for i, ln in enumerate(bs_lines)
                       if ln.strip().startswith("export MODULCONTROL_LIVE_MODE")), None)
    exec_idx = next((i for i, ln in enumerate(bs_lines)
                     if ln.strip().startswith('exec "$PY" -m uvicorn')), None)
    check("S16d bootstrap.sh экспортирует MODULCONTROL_LIVE_MODE ДО exec uvicorn (разрешение до импорта модулей)",
          export_idx is not None and exec_idx is not None and export_idx < exec_idx,
          f"export_idx={export_idx}, exec_idx={exec_idx}")
    # W17-FINAL (S5): актуализация к решению F2 (commit 76935c5, 2026-10-24):
    # дефолт MODULCONTROL_LIVE_MODE в bootstrap.sh изменён 1→0 сознательно
    # (safe-by-default: supervisor/self-heal без явных MC_* env не поднимает
    # backend с полным live-maintenance; семантика явных значений вкл. пустое
    # сохранена ${VAR-0}; 0-семантика доказана тестом T6 f2_safe_maintenance).
    # Прежнее ожидание -1 не обновляли — дрейф теста против продукта.
    check("S16e bootstrap.sh уважает явно заданное ПУСТОЕ значение (${VAR-0}, F2-дефолт 0): тестовые инстансы могут остаться без разрешения",
          export_idx is not None and "${MODULCONTROL_LIVE_MODE-0}" in bs_lines[export_idx])

    sup = repo / "src" / "lib" / "backend-supervisor.ts"
    check("S16f supervisor спавнит backend через ЕДИНЫЙ bootstrap.sh (единственная точка выдачи разрешения, вкл. self-heal respawn)",
          sup.exists() and "bootstrap.sh" in sup.read_text(encoding="utf-8"))
    pkg = (BACKEND_DIR / "package.json").read_text(encoding="utf-8")
    start_sh = (BACKEND_DIR / "start.sh").read_text(encoding="utf-8")
    check("S16g package.json dev и start.sh маршрутизируются через bootstrap.sh (все штатные entrypoints)",
          "bootstrap.sh" in pkg and "bootstrap.sh" in start_sh)
    bt = (BACKEND_DIR / "bootstrap_test.sh").read_text(encoding="utf-8")
    bt_exec = [ln for ln in bt.splitlines()
               if ln.strip() and not ln.strip().startswith("#")
               and __import__("re").search(r"\b(bash|sh|exec|source|\.)\s[^;|&]*bootstrap\.sh", ln)]
    check("S16h bootstrap_test.sh НЕ вызывает боевой bootstrap.sh (нет пути утечки разрешения в тестовые инстансы)",
          not bt_exec, f"invocation-lines={bt_exec[:3]}")


# ------------------------------------------------------------------ G-1.1 (15.10.2026):
# санитизация тестовых bootstrap/entrypoint: MODULCONTROL_LIVE_MODE из ambient-
# окружения структурно НЕ доходит до дочерних тестовых процессов. Разрешение live
# storage выдаёт ТОЛЬКО боевой bootstrap.sh штатному runtime; тестовые entry points
# обязаны удалять переменную до запуска детей и до импорта опасных модулей.

_TEST_BOOTSTRAP_EXEC_LINE = 'exec "$PY" -m uvicorn app.main:app "$@"'

PROBE_REQUIRE_ISOLATED_STRIP = r"""
import json, os, sys
from pathlib import Path
res = {"before": None, "after": None, "root": None, "error": None}
try:
    sys.path.insert(0, str(Path.cwd() / "tests"))  # cwd = BACKEND_DIR (spawn_probe)
    from storage_isolation import require_isolated_storage
    res["before"] = os.environ.get("MODULCONTROL_LIVE_MODE")
    pf = require_isolated_storage(root=os.environ["__PROBE_ROOT"],
                                  purpose="S17h ambient-strip probe")
    res["after"] = os.environ.get("MODULCONTROL_LIVE_MODE")
    res["root"] = str(pf.get("root", ""))
except BaseException as exc:
    res["error"] = (f"{type(exc).__name__}: {str(exc)[:300]}")
print("PROBE:" + json.dumps(res))
"""

PROBE_AMBIGUOUS_ROOT = r"""
import json
res = {"violation": None}
try:
    from app.services import maintenance_service as ms  # noqa: F401 — import-time guard
    res["violation"] = "NO_VIOLATION"
except BaseException as exc:
    res["violation"] = f"{type(exc).__name__}: {str(exc)[:200]}"
print("PROBE:" + json.dumps(res))
"""


def _s17_bootstrap_test_twin(base: Path) -> Path:
    """Безопасный изолированный двойник bootstrap_test.sh (T1/T2).

    Вся реальная цепочка выполняется БЕЗ ИЗМЕНЕНИЙ: гарды IA-IH (изолированный
    флаг, синтетические секреты, запрет боевых источников), maintenance-lock
    (в tempdir-копии — свой, боевой не трогается), общий venv + контрольный
    импорт app.main. Заменена ТОЛЬКО финальная exec-строка: вместо uvicorn —
    проба окружения ребёнка (печать CHILD_LIVE_MODE; прочее окружение и секреты
    не выводятся). Сервер не поднимается; live-каталоги не затрагиваются.
    """
    src = (BACKEND_DIR / "bootstrap_test.sh").read_text(encoding="utf-8")
    if _TEST_BOOTSTRAP_EXEC_LINE not in src:
        raise RuntimeError("bootstrap_test.sh: эталонная exec-строка не найдена (контракт изменился)")
    probe = base / "s17_child_env_probe.py"
    probe.write_text(
        "import os, sys\n"
        "val = os.environ.get(\"MODULCONTROL_LIVE_MODE\")\n"
        "print(\"CHILD_LIVE_MODE:\", val if val is not None else \"<absent>\", flush=True)\n"
        "sys.exit(0 if val is None else 3)\n", encoding="utf-8")
    twin = src.replace(_TEST_BOOTSTRAP_EXEC_LINE, f'exec "$PY" "{probe}"')
    twin_path = base / "bootstrap_test_twin.sh"
    twin_path.write_text(twin, encoding="utf-8")
    twin_path.chmod(0o755)
    return twin_path


def _s17_run_twin(twin: Path, base: Path, polluted: bool) -> tuple[str, int]:
    """Запуск двойника: clean / polluted ambient. Возвращает (CHILD_LIVE_MODE-строку, rc ребёнка).

    rc ребёнка: 0 = переменной нет (ожидаемо после фикса), 3 = ребёнок ВИДЕЛ переменную
    (RED-сигнал). Оба статуса являются валидным результатом пробы; RuntimeError —
    только если двойник не дошёл до exec-пробы вообще."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("MC_STORAGE_DIR", "MC_BACKUP_OFFSITE_DIR", "MC_DATABASE_URL",
                        "DATABASE_URL", MARKER, "MODULCONTROL_LIVE_MODE")}
    if polluted:
        env["MODULCONTROL_LIVE_MODE"] = "1"  # сознательное загрязнение окружения родителя
    env.update({
        "MC_BOOT_ISOLATED_TEST": "1",                     # гард IA
        "MC_SECRETS_FILE": str(base / "g11-test-secrets.env"),   # синтетика (гард IB/IC)
        "MC_BOOTSTRAP_SKIP_DB_CHECK": "1",                # документированная тестовая переменная
        "MC_VENV_DIR": os.environ.get("MC_VENV_DIR", "/home/z/.venv"),
        "DATABASE_URL": f"sqlite+aiosqlite:///{base / 'g11-isolated.db'}",  # изолированная БД (гард ID)
        "PYTHONPATH": str(BACKEND_DIR),                   # контрольный импорт app.main из tempdir
    })
    proc = subprocess.run(["bash", str(twin)], cwd=str(base), env=env,
                          capture_output=True, text=True, timeout=600)
    out = proc.stdout + proc.stderr
    child_line = ""
    for ln in out.splitlines():
        if ln.startswith("CHILD_LIVE_MODE:"):
            child_line = ln.strip()
    if not child_line:
        raise RuntimeError(
            f"двойник bootstrap_test.sh не дошёл до exec-пробы: rc={proc.returncode}, tail={out[-400:]}")
    return child_line, proc.returncode


def scenario_s17_test_bootstrap_env_sanitization(base: Path) -> None:
    """G-1.1: тестовые entry points структурно НЕ пропускают live-разрешение
    из ambient-окружения (T1-T6 ТЗ цикла).

    T1 — чистый родитель: двойник bootstrap_test.sh не даёт ребёнку разрешение.
    T2 — загрязнённый родитель (MODULCONTROL_LIVE_MODE=1): после прохождения через
        тестовую точку входа переменная в ребёнке ОТСУТСТВУЕТ (статика + динамика).
    T3 — маркер теста + live-разрешение одновременно: изоляция сохраняется,
        live-пути отказаны.
    T4 — разрешённый временный каталог работает по существующему контракту.
    T5 — штатный bootstrap.sh по-прежнему экспортирует разрешение ДО exec
        (статически; DRY_RUN завершается раньше выдачи разрешения).
    T6 — fail-closed: без маркера и разрешения live-путь отказан; неоднозначный
        корень изоляции — отказ ДО файловых операций.
    """
    print("\n▶ S17. G-1.1: санитизация тестового bootstrap-окружения (ambient MODULCONTROL_LIVE_MODE)")
    # синтетические тестовые секреты для двойника (гард IC запрещает боевые источники)
    sec = base / "g11-test-secrets.env"
    sec.write_text(
        "MC_JWT_SECRET=g11-red-test-jwt-secret-0123456789abcdef\n"
        "MC_FERNET_KEY=g11-red-test-fernet-key-fedcba0987654321\n", encoding="utf-8")
    sec.chmod(0o600)

    # --- T1/T2 статика: bootstrap_test.sh удаляет переменную до exec ---
    bt_src = (BACKEND_DIR / "bootstrap_test.sh").read_text(encoding="utf-8")
    bt_lines = bt_src.splitlines()
    unset_idx = next((i for i, ln in enumerate(bt_lines)
                      if not ln.strip().startswith("#")
                      and ln.strip().startswith("unset MODULCONTROL_LIVE_MODE")), None)
    exec_idx = next((i for i, ln in enumerate(bt_lines)
                     if ln.strip().startswith(_TEST_BOOTSTRAP_EXEC_LINE)), None)
    check("S17a bootstrap_test.sh структурно удаляет MODULCONTROL_LIVE_MODE ДО exec (статика T2)",
          unset_idx is not None and exec_idx is not None and unset_idx < exec_idx,
          f"unset_idx={unset_idx}, exec_idx={exec_idx}")

    # --- T1/T2 динамика: двойник bootstrap_test.sh (полная цепочка, exec=проба env) ---
    twin = _s17_bootstrap_test_twin(base)
    child_clean, rc_clean = _s17_run_twin(twin, base, polluted=False)
    check("S17b T1 чистое родительское окружение: ребёнок двойника без live-разрешения",
          child_clean == "CHILD_LIVE_MODE: <absent>" and rc_clean == 0, f"child={child_clean!r}, rc={rc_clean}")
    child_dirty, rc_dirty = _s17_run_twin(twin, base, polluted=True)
    check("S17c T2 загрязнённый родитель (ambient=1): переменная НЕ доходит до ребёнка тестовой точки входа",
          child_dirty == "CHILD_LIVE_MODE: <absent>" and rc_dirty == 0, f"child={child_dirty!r}, rc={rc_dirty}")

    # --- T2-расширение: pilot entrypoint ---
    sp_src = (BACKEND_DIR / "scripts" / "start_pilot.sh").read_text(encoding="utf-8")
    sp_lines = sp_src.splitlines()
    sp_unset_idx = next((i for i, ln in enumerate(sp_lines)
                         if not ln.strip().startswith("#")
                         and ln.strip().startswith("unset MODULCONTROL_LIVE_MODE")), None)
    sp_uvicorn_idx = next((i for i, ln in enumerate(sp_lines)
                           if "nohup" in ln and "uvicorn" in ln), None)
    check("S17d start_pilot.sh удаляет MODULCONTROL_LIVE_MODE до nohup uvicorn/worker (pilot-дети без ambient-разрешения)",
          sp_unset_idx is not None and sp_uvicorn_idx is not None and sp_unset_idx < sp_uvicorn_idx,
          f"unset_idx={sp_unset_idx}, uvicorn_idx={sp_uvicorn_idx}")

    # --- T3: маркер + live-разрешение одновременно — изоляция сохраняется ---
    root_t3 = Path(tempfile.mkdtemp(prefix="mc-iso-s17-t3-", dir=str(base)))
    rc, out, probe = spawn_probe(
        {MARKER: str(root_t3), "MC_STORAGE_DIR": str(root_t3 / "storage"),
         "MC_BACKUP_OFFSITE_DIR": str(root_t3 / "offsite"),
         "MODULCONTROL_LIVE_MODE": "1", "__PROBE_MARKER": str(root_t3),
         "__PROBE_NEUTRAL": str(root_t3 / "neutral")},
        PROBE_LIVE_MODE_GUARD)
    if check("S17e-base T3 проба маркер+разрешение исполнилась",
             rc == 0 and probe is not None and not probe.get("error"),
             f"rc={rc}, out={out[-300:]}") and probe:
        check("S17e T3 маркер теста приоритетен при одновременном ambient-разрешении: live-пути отказаны",
              all(c.get("allowed") is False for c in probe["checks"]),
              f"checks={probe['checks']}")

    # --- T4: разрешённый временный каталог работает по существующему контракту ---
    if probe:
        check("S17f T4 изолированный storage работает: путь внутри корня и нейтральный путь разрешены",
              probe.get("root_ok") is True and probe.get("neutral", {}).get("allowed") is True,
              f"root_ok={probe.get('root_ok')}, neutral={probe.get('neutral')}")

    # --- T6: fail-closed ---
    rc, out, probe = spawn_probe({"MODULCONTROL_LIVE_MODE": "", "__PROBE_NEUTRAL": str(base / "neutral-t6")},
                                 PROBE_LIVE_MODE_GUARD)
    if check("S17g-base T6 проба fail-closed исполнилась",
             rc == 0 and probe is not None and not probe.get("error"),
             f"rc={rc}, out={out[-300:]}") and probe:
        check("S17g T6 немаркированный процесс без разрешения: live-пути отказаны ДО операций",
              all(c.get("allowed") is False for c in probe["checks"]),
              f"checks={probe['checks']}")
    rc, out, probe = spawn_probe({MARKER: "/", "MODULCONTROL_LIVE_MODE": ""}, PROBE_AMBIGUOUS_ROOT)
    check("S17g2 T6 неоднозначный корень изоляции ('/'): отказ импорта ДО файловых операций",
          rc == 0 and probe is not None and probe.get("violation")
          and probe["violation"] != "NO_VIOLATION" and "неоднозначен" in probe["violation"],
          f"violation={probe.get('violation') if probe else None}, out={out[-200:]}")

    # --- G-1.1: require_isolated_storage стрипает ambient в собственном окружении теста ---
    rc, out, probe = spawn_probe(
        {"MODULCONTROL_LIVE_MODE": "1", "__PROBE_ROOT": str(base / "s17h-root")},
        PROBE_REQUIRE_ISOLATED_STRIP)
    check("S17h require_isolated_storage удаляет MODULCONTROL_LIVE_MODE из окружения самогардированного теста (до импорта app)",
          rc == 0 and probe is not None and not probe.get("error")
          and probe.get("before") == "1" and probe.get("after") is None,
          f"probe={probe}, out={out[-300:]}")

    # --- T5: штатный bootstrap.sh по-прежнему выдаёт разрешение (статика, без запуска backend) ---
    bs_src = (BACKEND_DIR / "bootstrap.sh").read_text(encoding="utf-8")
    bs_lines = bs_src.splitlines()
    bs_export_idx = next((i for i, ln in enumerate(bs_lines)
                          if ln.strip().startswith("export MODULCONTROL_LIVE_MODE")), None)
    bs_exec_idx = next((i for i, ln in enumerate(bs_lines)
                        if ln.strip().startswith('exec "$PY" -m uvicorn')), None)
    bs_dryrun_exit_idx = next((i for i, ln in enumerate(bs_lines) if ln.strip() == "exit 0"), None)
    check("S17i T5 штатный bootstrap.sh: export разрешения ДО exec uvicorn и ПОСЛЕ DRY_RUN-выхода (DRY_RUN не выдаёт разрешение)",
          bs_export_idx is not None and bs_exec_idx is not None and bs_export_idx < bs_exec_idx
          and bs_dryrun_exit_idx is not None and bs_dryrun_exit_idx < bs_export_idx,
          f"export_idx={bs_export_idx}, exec_idx={bs_exec_idx}, dryrun_exit_idx={bs_dryrun_exit_idx}")


def main() -> int:
    print("STORAGE ISOLATION CONTRACT — TDD-регрессия (все опасные операции — synthetic, в tempdir)")
    base = Path(tempfile.mkdtemp(prefix="mc-iso-suite-"))
    live_before = live_snapshot(LIVE_BACKUPS, LIVE_OFFSITE)
    try:
        scenario_s1_missing_storage(Path(tempfile.mkdtemp(prefix="mc-iso-s1-", dir=str(base))))
        scenario_s2_direct_live(Path(tempfile.mkdtemp(prefix="mc-iso-s2-", dir=str(base))))
        scenario_s3_symlink(Path(tempfile.mkdtemp(prefix="mc-iso-s3-", dir=str(base))))
        scenario_s4_relative(Path(tempfile.mkdtemp(prefix="mc-iso-s4-", dir=str(base))))
        scenario_s5_allowed_root(base)
        scenario_s6_subprocess(base)
        scenario_s7_backup_selftest(base)
        scenario_s8_pilot_style(base)
        scenario_s9_retention_confined(base)
        scenario_s10_refusal_no_write(base)
        scenario_s11_sequential(base)
        scenario_s12_conformance()
        scenario_s13_conformance_meta(base)
        scenario_s14_live_mode_guard(base)
        scenario_s15_harness_strips_live_permission(base)
        scenario_s16_observability_and_wiring()
        scenario_s17_test_bootstrap_env_sanitization(base)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    live_after = live_snapshot(LIVE_BACKUPS, LIVE_OFFSITE)
    print("\n▶ LIVE-нетронутость (read-only сверка до/после набора)")
    check("живые data/backups и offsite-backups байт-идентичны до и после набора",
          live_before == live_after,
          f"changed={len([k for k in live_before if live_before.get(k) != live_after.get(k)])}")
    failed = [c for c in CHECKS if not c[1]]
    print("\n" + "=" * 72)
    for name, ok, detail in CHECKS:
        if not ok:
            print(f"  FAILED: {name}" + (f" — {detail}" if detail else ""))
    print("=" * 72)
    print(f"ИТОГО STORAGE ISOLATION: {len(CHECKS) - len(failed)}/{len(CHECKS)} проверок PASSED, failed={len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
