"""Fail-closed guard of file-storage isolation for TEST processes (P0 2026-10-15).

Инцидент e2e_p1_10 (15.10.2026): тестовый процесс вычислил BACKUP_DIR/OFFSITE_DIR
из дефолтов (MC_STORAGE_DIR не задан в процессе теста) и retention удалил реальный
файл в живом data/backups. Харденинг предыдущего цикла закрыл ОДИН тест явным
env-перенаправлением; этот модуль делает изоляцию ОБЯЗАТЕЛЬНЫМ контрактом для
ЛЮБОГО тестового процесса, не меняя поведение живого контура.

Контракт:
  - Тестовый процесс помечает себя переменной MODULCONTROL_TEST_STORAGE_ROOT
    (канонический корень изолированного временного каталога), выставляемой ДО
    импорта app-модулей (хелпер tests/storage_isolation.require_isolated_storage
    либо инъекция tests/run_isolated.py / tests/isolated_backend.py).
  - В помеченном процессе импорт maintenance-модулей и КАЖДАЯ разрушительная
    файловая операция (backup/retention/offsite/restore/log-rotation/cleanup)
    обязаны доказать, что канонический resolved-путь (symlink/относительный путь
    разворачиваются) лежит СТРОГО внутри корня и ВНЕ live-sentinel'ов — иначе
    StorageIsolationViolation ДО любого обращения к файлам.
  - В немаркированных процессах (живой backend/worker, runbook-скрипты) гард
    инертен: поведение не меняется ни на строку.

G-1 (решение владельца 15.10.2026, вариант C — явный разрешительный режим):
  - В немаркированном процессе ЛЮБОЙ путь внутри live-sentinel'ов (живые
    data/, offsite, log-archive, dev.log, /home/sync) отказывается ДО операций,
    ПОКА не задано явное разрешение MODULCONTROL_LIVE_MODE=1.
  - Разрешение выдаёт ТОЛЬКО штатный launcher bootstrap.sh (экспорт до exec
    uvicorn — доступно ДО импорта модулей); все штатные точки запуска
    (supervisor/self-heal, package.json dev, start.sh) маршрутизируются через него.
  - Тестовые процессы разрешения не получают: маркер имеет приоритет, а харнесс
    (run_isolated/isolated_backend) удаляет MODULCONTROL_LIVE_MODE из env детей.
  - Нейтральные явные пути (вне sentinels — например цель restore_full_backup)
    разрешены без какого-либо режима (семантика runbook не меняется).
  - Отказ наблюдаем: StorageIsolationViolation с явным текстом; scheduler пишет
    persistent-статус REFUSED_NO_LIVE_PERMISSION в system_status; storage_monitor
    сохраняет disk-статус при отказе cleanup.

Модуль только stdlib и без side-effect'ов: НЕ импортирует app.core.config,
ничего не создаёт и не пишет.
"""
from __future__ import annotations

import os
from pathlib import Path

TEST_ROOT_ENV = "MODULCONTROL_TEST_STORAGE_ROOT"
# G-1 (решение владельца 15.10.2026, вариант C): явный разрешительный режим
# live storage. Значение строго "1" (strip): true/yes/0/пустое разрешением НЕ являются.
LIVE_MODE_ENV = "MODULCONTROL_LIVE_MODE"
# F2b (28.10.2026): ОГРАНИЧЕННОЕ разрешение автоматического резервного
# копирования. Фон: живой контур с LIVE_MODE=0 → daily_maintenance = REFUSED →
# /health BACKUP: DEGRADED. Полный LIVE_MODE=1 расширяет права фоновых операций
# сверх необходимого (log rotation, restore, legacy-цепочка). Флаг разрешает
# ТОЛЬКО штатную цепочку резервного копирования (create_full_backup,
# full_retention, copy_offsite); rotate_logs/restore_full_backup и прочие
# операции НЕ разрешаются даже с флагом. Значение строго "1" (fail-closed).
AUTOMATIC_BACKUP_ENV = "MC_AUTOMATIC_BACKUP_ENABLED"
# Операции штатной цепочки резервного копирования (F2b allowlist)
_BACKUP_CHAIN_OPS = frozenset({"create_full_backup", "full_retention", "copy_offsite"})

# Live-контуры, запись/удаление в которые запрещены тестовым процессам даже при
# ошибочно объявленном корне. Проверка — по resolved-пути (symlink/..).
_LIVE_FIXED_ROOTS = (
    "/home/z/my-project/offsite-backups",
    "/home/z/my-project/db",
    "/home/z/my-project/log-archive",
    "/home/z/my-project/dev.log",
    "/home/sync",
)


class StorageIsolationViolation(RuntimeError):
    """Тестовый процесс пытался выполнить файловую операцию вне изоляции."""


def live_sentinels(backend_data_dir: str | Path | None = None) -> list[Path]:
    """Канонические живые корни: <backend>/data + фиксированные каталоги песочницы."""
    backend = Path(__file__).resolve().parents[2]  # app/services/ → backend/
    data_dir = Path(backend_data_dir) if backend_data_dir else backend / "data"
    return [data_dir.resolve(), *(Path(p).resolve() for p in _LIVE_FIXED_ROOTS)]


def test_root() -> Path | None:
    """Объявленный корень изоляции тестового процесса (None = живой режим, гард инертен)."""
    raw = os.environ.get(TEST_ROOT_ENV, "").strip()
    if not raw:
        return None
    return Path(raw).resolve()


def live_mode_enabled() -> bool:
    """G-1: явное разрешение live storage в немаркированном процессе.

    Строго "1" (после strip): true/yes/0/пустое разрешением НЕ являются
    (защита от ambient-загрязнения «удобными» значениями). Разрешение выдаёт
    ТОЛЬКО штатный launcher bootstrap.sh — экспорт до exec uvicorn, т.е. до
    импорта модулей; тестовые харнессы удаляют переменную из env детей.
    """
    return os.environ.get(LIVE_MODE_ENV, "").strip() == "1"


def automatic_backup_enabled() -> bool:
    """F2b: ограниченное разрешение цепочки резервного копирования.

    Строго "1" (после strip): true/yes/0/пустое/мусор разрешением НЕ являются
    (fail-closed). В помеченном (тестовом) процессе флаг ИНЕРТЕН — маркер
    приоритетен: тест обязан работать внутри корня изоляции. Разрешает ТОЛЬКО
    операции _BACKUP_CHAIN_OPS (см. assert_write_path).
    """
    return os.environ.get(AUTOMATIC_BACKUP_ENV, "").strip() == "1"


def _problems(path: str | Path, root: Path, sentinels: list[Path]) -> list[str]:
    resolved = Path(path).expanduser().resolve()
    found: list[str] = []
    if resolved != root and root not in resolved.parents:
        found.append(f"{resolved} вне тестового корня {root}")
    for s in sentinels:
        if resolved == s or s in resolved.parents:
            found.append(f"{resolved} внутри живого контура ({s})")
    return found


def assert_write_path(path: str | Path, what: str,
                      root: Path | None = None) -> Path:
    """Call-time guard разрушительных операций.

    С маркером (тестовый процесс) — отказ ДО записи/удаления при выходе за
    корень или попадании в живой контур (в т.ч. через symlink/относительный
    путь). Маркер имеет приоритет: даже при наличии live-разрешения в окружении
    тест обязан работать внутри корня (защита от ambient-загрязнения).

    Без маркера — G-1 (вариант C): live-хранилище требует явного разрешения
    MODULCONTROL_LIVE_MODE=1; без него ЛЮБОЙ путь внутри live-sentinel'ов
    отказывается ДО операций (по умолчанию безопасно). Нейтральные явные пути
    (вне sentinels) разрешены без режима — семантика runbook/restore не меняется.
    """
    declared = root or test_root()
    if declared is None:
        resolved = Path(path).expanduser().resolve()
        if live_mode_enabled():
            return resolved
        # F2b: ограниченное разрешение — только операции штатной цепочки
        # резервного копирования; в помеченном процессе ветка недостижима
        # (маркер приоритетен), т.е. флаг инертен для тестов.
        if automatic_backup_enabled() and what in _BACKUP_CHAIN_OPS:
            return resolved
        for s in live_sentinels():
            if resolved == s or s in resolved.parents:
                raise StorageIsolationViolation(
                    f"[storage-isolation] {what}: live-хранилище {resolved} недоступно "
                    f"без явного разрешения — задайте " + LIVE_MODE_ENV + "=1 (штатный "
                    f"launcher bootstrap.sh задаёт его до импорта модулей). "
                    f"Тестовые процессы обязаны использовать " + TEST_ROOT_ENV + ". "
                    f"(live-sentinel: {s})")
        return resolved
    problems = _problems(path, declared, live_sentinels())
    if problems:
        raise StorageIsolationViolation(
            f"[storage-isolation] {what}: операция запрещена — " + "; ".join(problems))
    return Path(path).expanduser().resolve()


def enforce_module_paths(storage_dir: str | Path, offsite_dir: str | Path,
                         backend_data_dir: str | Path | None = None) -> dict | None:
    """Import-time guard maintenance-модулей.

    Вызывается на уровне модуля maintenance_service (и повторно — тестами после
    импорта). Без маркера возвращает None (живой режим). С маркером проверяет
    ВСЕ производные каталоги (storage, backups, backups/full, offsite) и при
    нарушении поднимает StorageIsolationViolation — ДО любых файловых операций.
    """
    root = test_root()
    if root is None:
        return None
    if str(root) in ("/", ""):
        raise StorageIsolationViolation(
            f"[storage-isolation] корень изоляции неоднозначен: {root!r}")
    sentinels = live_sentinels(backend_data_dir)
    for s in sentinels:
        if root == s or s in root.parents:
            raise StorageIsolationViolation(
                f"[storage-isolation] корень изоляции {root} сам находится в "
                f"живом контуре ({s})")
    storage = Path(storage_dir)
    backup = storage.parent / "backups"
    checks = {
        "storage_dir": storage,
        "backup_dir": backup,
        "full_backup_dir": backup / "full",
        "offsite_dir": Path(offsite_dir),
    }
    proof: dict = {"root": str(root), "mode": "test-isolated"}
    problems: list[str] = []
    for name, value in checks.items():
        proof[name] = str(value.expanduser().resolve())
        problems.extend(f"{name}: {p}" for p in _problems(value, root, sentinels))
    if problems:
        raise StorageIsolationViolation(
            "[storage-isolation] импорт maintenance-модулей в тестовом процессе с "
            "небезопасными путями (задайте " + TEST_ROOT_ENV + " и перенаправьте "
            "MC_STORAGE_DIR/MC_BACKUP_OFFSITE_DIR внутрь корня ДО импорта): "
            + "; ".join(problems))
    return proof
