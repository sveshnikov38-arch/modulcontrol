"""Единый контракт изоляции файлового хранилища тестовых процессов (P0 2026-10-15).

Инцидент e2e_p1_10: тестовый процесс без MC_STORAGE_DIR вычислил BACKUP_DIR из
дефолтов и retention удалил реальный бэкап в живом data/backups. Дисциплина
автора теста — недостаточная защита. Этот модуль делает изоляцию ОБЯЗАТЕЛЬНОЙ:

  1. Любой тест/скрипт, способный создавать/удалять/очищать файлы хранилищ,
     ПЕРВЫМ действием (до импорта app.*) вызывает require_isolated_storage().
  2. Без объявленного корня (MODULCONTROL_TEST_STORAGE_ROOT) или с корнем,
     пересекающимся с живым контуром, — безопасный отказ (SystemExit) ДО любых
     файловых операций.
  3. Повторная проверка канонических resolved-путей модулей после импорта —
     assert_module_paths_isolated() (symlink/относительные пути разворачиваются).

Харнесс run_isolated.py инъектирует маркер и дефолтные изолированные
MC_STORAGE_DIR/MC_BACKUP_OFFSITE_DIR каждому дочернему тесту; isolated_backend.py
помечает uvicorn-подпроцесс. Живой контур маркер не выставляет — гард инертен.

Модуль импортирует ТОЛЬКО stdlib и app.services.storage_guard (тоже stdlib-only,
без app.core.config) — безопасен ДО перенаправления env.
"""
from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services import storage_guard  # noqa: E402 — stdlib-only, без config

MARKER = storage_guard.TEST_ROOT_ENV
StorageIsolationViolation = storage_guard.StorageIsolationViolation


def require_isolated_storage(root: str | Path | None = None, *,
                             db_path: str | Path | None = None,
                             purpose: str = "",
                             cleanup_on_exit: bool = False) -> dict:
    """ОБЯЗАТЕЛЬНЫЙ первый вызов файлово-опасного теста — ДО импорта app.*.

    - root=None → создаётся новый временный корень mkdtemp(prefix="mc-iso-")
      (cleanup_on_exit=True → удаляется при выходе процесса);
    - выставляет MODULCONTROL_TEST_STORAGE_ROOT;
    - дополняет MC_STORAGE_DIR/MC_BACKUP_OFFSITE_DIR (<root>/storage, <root>/offsite),
      если они ещё не заданы самим тестом;
    - опционально фиксирует MC_DATABASE_URL на изолированную БД;
    - проверяет корень и все пути канонически (resolve): строго внутри корня и
      вне живого контура — иначе SystemExit ДО любых файловых операций.

    Возвращает proof-словарь (пути без секретов) для диагностической сводки.
    """
    if root is None:
        root = Path(tempfile.mkdtemp(prefix="mc-iso-"))
        if cleanup_on_exit:
            import atexit

            atexit.register(shutil.rmtree, root, True)
    # G-1.1 (15.10.2026): самогардированный тестовый процесс структурно НЕ
    # наследует live-разрешение — удаляем MODULCONTROL_LIVE_MODE из собственного
    # окружения ДО импорта app-модулей и запуска детей. Маркер теста приоритетен;
    # ambient-разрешение в тестовом процессе недопустимо (защита от загрязнённого
    # окружения родителя). Разрешение live storage выдаёт ТОЛЬКО боевой bootstrap.sh.
    os.environ.pop("MODULCONTROL_LIVE_MODE", None)
    root = Path(root).expanduser().resolve()
    os.environ[MARKER] = str(root)
    os.environ.setdefault("MC_STORAGE_DIR", str(root / "storage"))
    os.environ.setdefault("MC_BACKUP_OFFSITE_DIR", str(root / "offsite"))
    # PERSISTENCE R2 (Этап 2): durable-fallback изолируется тем же контрактом
    # (см. MC_DURABLE_OFFSITE_DIR в run_isolated.py) — production-носитель не трогается.
    os.environ.setdefault("MC_DURABLE_OFFSITE_DIR", str(root / "durable-offsite"))
    if db_path:
        os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{Path(db_path)}"

    sentinels = storage_guard.live_sentinels()
    problems: list[str] = []
    declared = storage_guard.test_root()
    if declared is None or str(declared) in ("/", ""):
        problems.append("корень изоляции не задан или неоднозначен")
    else:
        for s in sentinels:
            if declared == s or s in declared.parents:
                problems.append(f"корень {declared} внутри живого контура ({s})")
    for var in ("MC_STORAGE_DIR", "MC_BACKUP_OFFSITE_DIR"):
        p = Path(os.environ[var]).expanduser().resolve()
        if declared is not None and p != declared and declared not in p.parents:
            problems.append(f"{var}={p} вне корня {declared}")
        for s in sentinels:
            if p == s or s in p.parents:
                problems.append(f"{var}={p} указывает в живой контур ({s})")
    if db_path:
        p = Path(os.environ["MC_DATABASE_URL"].replace("sqlite+aiosqlite:///", "")).resolve()
        if declared is not None and p != declared and declared not in p.parents:
            problems.append(f"MC_DATABASE_URL={p} вне корня {declared}")
    if problems:
        raise SystemExit(
            "[storage-isolation] отказ запуска ДО файловых операций: "
            + "; ".join(problems) + (f" — {purpose}" if purpose else ""))
    return proof(root=root, storage=os.environ["MC_STORAGE_DIR"],
                 offsite=os.environ["MC_BACKUP_OFFSITE_DIR"],
                 db=os.environ.get("MC_DATABASE_URL", ""), purpose=purpose)


def proof(**kw) -> dict:
    return kw


def assert_module_paths_isolated(storage_dir: str | Path,
                                 offsite_dir: str | Path) -> dict | None:
    """Повторная (после импорта app-модулей) проверка канонических путей модулей.

    Санкционирует, что фактические константы maintenance-модулей (BACKUP_DIR,
    FULL_BACKUP_DIR, OFFSITE_DIR, STORAGE_DIR) лежат внутри объявленного корня.
    В живом режиме (без маркера) возвращает None — no-op.
    """
    return storage_guard.enforce_module_paths(
        storage_dir=Path(storage_dir), offsite_dir=Path(offsite_dir))


# ---------------------------------------------------------------- SIH-2 (15.10.2026):
# конформность тестовых entry points. Дефект S12h (SIH-1 CLOSEOUT): проверка была
# реализована как `DESTRUCTIVE_RE in src` — substring-тест литерала с "|", который
# НИКОГДА не совпадает → сеть конформности была вакуумной. Здесь — НАСТОЯЩАЯ
# regex-семантика (re.search) и единый хелпер для S12h и pre-dispatch скана
# run_isolated.py. Скан — детектор (компенсирующий контроль); runtime-барьеры —
# сам гард (импорт-тайм + call-time) и инъекция харнесса.

DESTRUCTIVE_SRC_RE = re.compile(
    r"apply_retention|copy_offsite|full_retention|create_full_backup|"
    r"create_backup|rotate_logs|run_daily_maintenance|restore_full_backup|"
    r"emergency_cleanup|daily_maintenance_scheduled")
MAINT_SRC_RE = re.compile(
    r"maintenance_service|storage_monitor|app\.workers\.scheduler|"
    r"from app\.workers import scheduler")
GUARD_CALL = "require_isolated_storage("


def touches_storage_surface(src: str) -> bool:
    """Исходник затрагивает backup/maintenance-поверхности (regex-семантика)."""
    return bool(DESTRUCTIVE_SRC_RE.search(src) or MAINT_SRC_RE.search(src))


def has_mandatory_isolation(src: str, marker: str = MARKER) -> bool:
    """Источник объявляет обязательную изоляцию: явный гард или маркер доверенного launcher'а."""
    return GUARD_CALL in src or marker in src


def conformance_violation(path: str | Path, registered: frozenset[str] | set[str] | None = None,
                          marker: str = MARKER) -> bool:
    """Один файл — конформность: опасные поверхности без обязательной изоляции.

    registered=None → файл проверяется всегда; set имён → файлы, защищённые
    адресными проверками S12a-g, сетью S12h пропускаются.
    """
    path = Path(path)
    if registered is not None and path.name in registered:
        return False
    src = path.read_text(encoding="utf-8", errors="replace")
    return touches_storage_surface(src) and not has_mandatory_isolation(src, marker)


def conformance_violators(tests_dir: str | Path, *,
                          smoke_subdir: str = "smoke",
                          registered: frozenset[str] | set[str] = frozenset(),
                          marker: str = MARKER) -> list[str]:
    """Каталог тестов → список НЕконформных файлов (опасно и без обязательной изоляции)."""
    tests_dir = Path(tests_dir)
    out: list[str] = []
    paths = sorted(tests_dir.glob("*.py")) + sorted((tests_dir / smoke_subdir).glob("*.py"))
    for p in paths:
        rel = p.name if p.parent == tests_dir else f"{smoke_subdir}/{p.name}"
        if rel in registered:
            continue
        if conformance_violation(p, registered=None, marker=marker):
            out.append(rel)
    return out
