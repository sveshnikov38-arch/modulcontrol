"""Устойчивая (durable) резолюция каталога offsite-резервных копий — PERSISTENCE R2, Этап 2.

Проблема (R1→R2): путь offsite задавался только в `backend/.env` (BACKUP_OFFSITE_DIR),
а `.env` лежит внутри эфемерного workspace и исчезает при сбросе среды; кодовый дефолт
тоже указывает на эфемерный путь. После сброса резервные копии молча уходили в
эфемерный каталог со статусом BACKUP_OK — «успех» без durable-носителя.

Приоритет настроек (ЗАФИКСИРОВАН, Этап 2 ТЗ R2):

  1. Системное окружение: MODULCONTROL_BACKUP_OFFSITE_DIR / MC_BACKUP_OFFSITE_DIR /
     BACKUP_OFFSITE_DIR в os.environ — высший приоритет (явная конфигурация
     окружения/launcher'а; так run_isolated.py перенаправляет offsite тестов).
  2. Обычный параметр `.env`: поле backup_offsite_dir (pydantic env_file, BASE_DIR/.env) —
     учитывается, если отличается от кодового дефолта (т.е. .env действительно задал).
  3. Устойчивый platform-fallback: settings.durable_offsite_dir
     (дефолт /home/sync/modulcontrol-offsite) — ПРИМЕНЯЕТСЯ только если
     (а) п.1 не задан и (б) .env не задал собственное значение и (в) носитель
     прошёл контрольную запись+чтение (probe).
  4. Запасной режим: локальный <data>/offsite-local — только если durable носитель
     недоступен/не прошёл probe. Статус DURABLE_OFFSITE_UNAVAILABLE — ложного
     BACKUP_OK нет (health помечает BACKUP DEGRADED).

Правила безопасности:
  - путь резервирования НЕ секрет (в исходниках секретов нет);
  - probe: запись уникального файла + обратное чтение + сверка + удаление;
  - результат кэшируется на процесс (lru), есть force-пересчёт;
  - секреты/JWT/Fernet/права секретного хранилища/глобальное окружение не изменяются;
  - тестовые окружения задают MC_BACKUP_OFFSITE_DIR/MC_DURABLE_OFFSITE_DIR —
    приоритет п.1 делает их детерминированными без production-значений.
"""
from __future__ import annotations

import os
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

# Кодовый дефолт legacy-поля (app.core.config.Settings.backup_offsite_dir).
# Если backup_offsite_dir == этой константе, считается, что .env/окружение
# НЕ задавали значение (использован кодовый дефолт).
LEGACY_CODE_DEFAULT = "/home/z/my-project/offsite-backups"

DURABLE_PLATFORM_DEFAULT = "/home/sync/modulcontrol-offsite"

# Префиксы системного окружения для offsite-пути (порядок = приоритет).
SYSTEM_ENV_KEYS = (
    "MODULCONTROL_BACKUP_OFFSITE_DIR",
    "MC_BACKUP_OFFSITE_DIR",
    "BACKUP_OFFSITE_DIR",
)

SOURCE_SYSTEM_ENV = "system_env"
SOURCE_ENV_FILE = "env_file"
SOURCE_DURABLE_FALLBACK = "durable_fallback"
SOURCE_LOCAL_FALLBACK = "local_fallback"

STATUS_DURABLE_OK = "DURABLE_OK"
STATUS_DURABLE_UNAVAILABLE = "DURABLE_OFFSITE_UNAVAILABLE"


@dataclass
class OffsiteResolution:
    """Итог резолюции каталога offsite (иммутабельный снимок для статуса/health)."""

    path: str                       # фактический каталог для offsite-копий
    source: str                     # system_env | env_file | durable_fallback | local_fallback
    durable_path: str               # ожидаемый durable-носитель
    durable_available: bool         # probe write+read прошёл?
    durable_status: str             # DURABLE_OK | DURABLE_OFFSITE_UNAVAILABLE
    probe_error: str | None = None  # причина отказа durable (для диагностики)
    local_fallback_path: str = ""   # запасной каталог (заполняется при отказе durable)
    details: dict = field(default_factory=dict)

    @property
    def durable_confirmed(self) -> bool:
        """True, только когда offsite-копии фактически уходят на durable-носитель."""
        return self.durable_available and self.source in (
            SOURCE_SYSTEM_ENV, SOURCE_ENV_FILE, SOURCE_DURABLE_FALLBACK)


def probe_dir_writable(path: str | Path) -> tuple[bool, str | None]:
    """Контрольная запись+чтение+удаление в каталоге (создаёт каталог при необходимости).

    Возвращает (ok, error). Никаких данных не оставляет: сбой на любом шаге
    удаляет probe-файл, если он был создан.
    """
    p = Path(path)
    probe = p / f".offsite-probe-{uuid.uuid4().hex}.tmp"
    payload = b"modulcontrol-offsite-probe"
    try:
        p.mkdir(parents=True, exist_ok=True)
        probe.write_bytes(payload)
        if probe.read_bytes() != payload:
            return False, "probe read-back mismatch"
        return True, None
    except OSError as e:
        return False, f"{type(e).__name__}: {e}"
    finally:
        try:
            probe.unlink(missing_ok=True)
        except OSError:
            pass


def _first_system_env(environ: Mapping[str, str]) -> str | None:
    for key in SYSTEM_ENV_KEYS:
        val = environ.get(key, "").strip()
        if val:
            return val
    return None


def resolve_offsite_dir(settings, *, environ: Mapping[str, str] | None = None,
                        probe=None) -> OffsiteResolution:
    """Резолюция offsite-каталога по зафиксированному приоритету (см. docstring модуля).

    settings: app.core.config.Settings (или совместимый объект с полями
    backup_offsite_dir / durable_offsite_dir / storage_dir).
    environ: подмена os.environ для тестов (None = os.environ).
    probe: подмена probe-функции для тестов (None = probe_dir_writable).
    """
    env_map = dict(os.environ) if environ is None else dict(environ)
    probe_fn = probe or probe_dir_writable
    durable_path = (getattr(settings, "durable_offsite_dir", "") or DURABLE_PLATFORM_DEFAULT).strip()
    legacy_dir = (getattr(settings, "backup_offsite_dir", "") or LEGACY_CODE_DEFAULT).strip()
    # запасной локальный каталог — внутри data/ backend'а (не кодовый ephemeral-дефолт)
    storage_dir = Path(getattr(settings, "storage_dir", "") or ".")
    local_fallback = str(storage_dir.parent / "offsite-local")

    durable_ok, durable_err = probe_fn(durable_path)

    # 1) системное окружение — высший приоритет
    system_val = _first_system_env(env_map)
    if system_val:
        return OffsiteResolution(
            path=system_val, source=SOURCE_SYSTEM_ENV,
            durable_path=durable_path, durable_available=durable_ok,
            durable_status=STATUS_DURABLE_OK if durable_ok else STATUS_DURABLE_UNAVAILABLE,
            probe_error=durable_err, local_fallback_path=local_fallback,
            details={"system_env_key": next(k for k in SYSTEM_ENV_KEYS if env_map.get(k, "").strip())})

    # 2) .env (поле Settings отличается от кодового дефолта → .env реально задал)
    if legacy_dir and legacy_dir != LEGACY_CODE_DEFAULT:
        return OffsiteResolution(
            path=legacy_dir, source=SOURCE_ENV_FILE,
            durable_path=durable_path, durable_available=durable_ok,
            durable_status=STATUS_DURABLE_OK if durable_ok else STATUS_DURABLE_UNAVAILABLE,
            probe_error=durable_err, local_fallback_path=local_fallback,
            details={"env_file_value": legacy_dir})

    # 3) durable platform-fallback — только при прошедшем probe носителе
    if durable_ok:
        return OffsiteResolution(
            path=durable_path, source=SOURCE_DURABLE_FALLBACK,
            durable_path=durable_path, durable_available=True,
            durable_status=STATUS_DURABLE_OK,
            local_fallback_path=local_fallback,
            details={"env_file_value": legacy_dir if legacy_dir != LEGACY_CODE_DEFAULT else None})

    # 4) запасной режим: durable недоступен — явный статус, никакого ложного OK
    return OffsiteResolution(
        path=local_fallback, source=SOURCE_LOCAL_FALLBACK,
        durable_path=durable_path, durable_available=False,
        durable_status=STATUS_DURABLE_UNAVAILABLE, probe_error=durable_err,
        local_fallback_path=local_fallback,
        details={"env_file_value": legacy_dir if legacy_dir != LEGACY_CODE_DEFAULT else None})


_resolution_cache: OffsiteResolution | None = None


def get_offsite_resolution(settings=None, *, force: bool = False) -> OffsiteResolution:
    """Кэшированная резолюция для живого процесса (settings=None → app settings).

    Кэш переживает многократные вызовы (probe на FUSE не повторяется каждый тик);
    force=True пересчитывает (используется тестами и диагностированием).
    """
    global _resolution_cache
    if force or _resolution_cache is None:
        if settings is None:
            from app.core.config import settings as app_settings
            settings = app_settings
        _resolution_cache = resolve_offsite_dir(settings)
    return _resolution_cache


def reset_resolution_cache() -> None:
    """Сброс кэша (тесты/диагностика; в живом процессе не вызывается штатно)."""
    global _resolution_cache
    _resolution_cache = None
