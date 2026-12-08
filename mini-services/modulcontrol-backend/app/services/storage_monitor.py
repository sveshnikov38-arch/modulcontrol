"""P1.6-5: Disk / Storage Protection — не допустить повторения инцидента «disk 100% → crash».

Классы хранилищ (location, retention, рост, cleanup-политика):

| Класс          | Location                          | Retention            | Cleanup                          |
|----------------|-----------------------------------|----------------------|----------------------------------|
| database       | data/modulcontrol.db              | live                 | VACUUM (ручной, runbook)         |
| uploads        | data/storage/ (org-*/doc-*/vN-*)  | активные бизнес-доки | ЗАПРЕЩЕНО удалять автоматически  |
| backups        | data/backups/ (db + full/)        | KEEP_BACKUPS=3 / full=2 | apply_retention / full-ретенция |
| offsite        | MC_BACKUP_OFFSITE_DIR             | KEEP_OFFSITE=2       | copy_offsite retention           |
| logs           | dev.log + log-archive/            | 5 архивов по 100 МБ  | rotate_logs                      |
| temporary      | data/tmp/                         | 7 дней               | emergency_cleanup (safe-list)    |

Пороги (config, % использования ФС с data/): WARNING 80 → DEGRADED,
CRITICAL 90 → CRITICAL, EMERGENCY 95 → CRITICAL + безопасная очистка.
Очистка в EMERGENCY затрагивает ТОЛЬКО safe-list (tmp, log-архивы сверх
ретенции, бэкапы сверх ретенции) и НИКОГДА — активные бизнес-документы
(data/storage). Orphan-файлы только репортятся, не удаляются.
"""
from __future__ import annotations

import logging
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path

from app.core.config import DATA_DIR, STORAGE_DIR, settings
from app.services import storage_guard  # noqa: E402 — stdlib-only, без config (SIH-1)

logger = logging.getLogger("modulcontrol.storage_monitor")

# Safe-list очистки в EMERGENCY: только эти корни трогаются автоматически
TEMP_DIR = DATA_DIR / "tmp"


def disk_usage_pct(path: Path | None = None) -> float:
    """Заполнение ФС, содержащей path (по умолчанию — хранилище данных)."""
    target = path or DATA_DIR
    target.mkdir(parents=True, exist_ok=True)
    total, _used, _free = shutil.disk_usage(target)
    return round((total - _free) / total * 100, 1) if total else 0.0


def storage_classes() -> list[dict]:
    """Классы хранилищ: location, размер, retention, cleanup-политика."""
    from app.services import maintenance_service

    def _dir_size(p: Path) -> int:
        if not p.exists():
            return 0
        return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())

    db_path = Path(settings.database_url.replace("sqlite+aiosqlite:///", ""))
    return [
        {"name": "database", "location": str(db_path), "bytes": db_path.stat().st_size if db_path.exists() else 0,
         "retention": "live", "cleanup": "VACUUM (manual, runbook)"},
        {"name": "uploads", "location": str(STORAGE_DIR), "bytes": _dir_size(STORAGE_DIR),
         "retention": "active business documents", "cleanup": "NEVER auto-delete"},
        {"name": "backups", "location": str(maintenance_service.BACKUP_DIR),
         "bytes": _dir_size(maintenance_service.BACKUP_DIR),
         "retention": f"db={maintenance_service.KEEP_BACKUPS}, full={settings.keep_full_backups}",
         "cleanup": "apply_retention / full_retention"},
        {"name": "offsite", "location": str(maintenance_service.OFFSITE_DIR),
         "bytes": _dir_size(maintenance_service.OFFSITE_DIR),
         "retention": f"keep={maintenance_service.KEEP_OFFSITE}", "cleanup": "copy_offsite retention"},
        {"name": "logs", "location": "/home/z/my-project/dev.log + log-archive/",
         "bytes": _dir_size(Path("/home/z/my-project/log-archive")),
         "retention": f"{maintenance_service.KEEP_LOG_ARCHIVES} archives x {maintenance_service.MAX_LOG_BYTES // (1024 * 1024)}MB",
         "cleanup": "rotate_logs"},
        {"name": "temporary", "location": str(TEMP_DIR), "bytes": _dir_size(TEMP_DIR),
         "retention": "7 days", "cleanup": "emergency_cleanup (safe-list only)"},
    ]


def classify(pct: float) -> str:
    """Пороговая функция (чистая — тестируется напрямую)."""
    if pct >= settings.disk_emergency_pct:
        return "EMERGENCY"
    if pct >= settings.disk_critical_pct:
        return "CRITICAL"
    if pct >= settings.disk_warning_pct:
        return "WARNING"
    return "OK"


def emergency_cleanup(temp_dir: Path | None = None,
                      log_archive_dir: Path | None = None) -> dict:
    """Безопасная очистка при EMERGENCY: ТОЛЬКО safe-list, бизнес-документы не трогаются.

    SIH-1 (15.10.2026): каждая разрушительная операция гардируется call-time
    проверкой assert_write_path ДО удаления (fail-closed при попадании в живой
    контур из помеченного тестового процесса). Явные temp_dir/log_archive_dir
    позволяют изолированным стендам (p1_6 pilot) передавать собственные
    safe-list каталоги вместо живых дефолтов.
    """
    removed: dict[str, list[str]] = {"tmp": [], "log_archives": [], "old_backups": []}
    cutoff = time.time() - 7 * 24 * 3600
    tmp_root = Path(temp_dir) if temp_dir else TEMP_DIR
    archive_root = Path(log_archive_dir) if log_archive_dir \
        else Path("/home/z/my-project/log-archive")
    storage_guard.assert_write_path(tmp_root, "emergency_cleanup:tmp")  # SIH-1
    if tmp_root.exists():
        for f in tmp_root.rglob("*"):
            if f.is_file() and f.stat().st_mtime < cutoff:
                f.unlink(missing_ok=True)
                removed["tmp"].append(str(f))
    # лог-архивы сверх ретенции
    from app.services import maintenance_service

    storage_guard.assert_write_path(archive_root, "emergency_cleanup:log_archives")  # SIH-1
    archives = sorted(archive_root.glob("*.gz"),
                      key=lambda p: p.stat().st_mtime, reverse=True)
    for old in archives[maintenance_service.KEEP_LOG_ARCHIVES:]:
        old.unlink(missing_ok=True)
        removed["log_archives"].append(old.name)
    # старые бэкапы сверх ретенции (обе директории)
    storage_guard.assert_write_path(maintenance_service.BACKUP_DIR,
                                    "emergency_cleanup:old_backups")  # SIH-1
    storage_guard.assert_write_path(maintenance_service.OFFSITE_DIR,
                                    "emergency_cleanup:old_offsite")  # SIH-1
    for root, keep in ((maintenance_service.BACKUP_DIR, maintenance_service.KEEP_BACKUPS),
                       (maintenance_service.OFFSITE_DIR, maintenance_service.KEEP_OFFSITE)):
        bks = sorted(root.glob("modulcontrol-*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in bks[keep:]:
            old.unlink(missing_ok=True)
            removed["old_backups"].append(str(old))
    total = sum(len(v) for v in removed.values())
    if total:
        logger.warning("emergency_cleanup_executed", extra={"props": {**removed, "total": total}})
    return {"removed_total": total, "detail": removed}


async def check_and_record(session_factory=None) -> dict:
    """Замер диска → system_status['disk'] + сигнал при пересечении порога.

    Вызывается планировщиком (~каждые 60с, awaited). При EMERGENCY — безопасная
    очистка. Возвращает {pct, level} — /health читает БД-запись.
    """
    from app.core import db
    from app.models.system import SystemStatus

    pct = disk_usage_pct()
    level = classify(pct)
    payload = {"pct": pct, "level": level, "checked_at": datetime.utcnow().isoformat() + "Z"}
    if level == "EMERGENCY":
        # G-1 (15.10.2026): отказ emergency_cleanup (например REFUSED_NO_LIVE_PERMISSION)
        # НЕ гасит disk-статус (нет monitoring-blackout): отказ фиксируется в
        # payload["cleanup"], а disk-статус записывается ниже в любом случае.
        try:
            payload["cleanup"] = emergency_cleanup()
        except storage_guard.StorageIsolationViolation as exc:
            payload["cleanup"] = {"refused": True, "status": "REFUSED_NO_LIVE_PERMISSION",
                                  "error": str(exc)[:300]}
            logger.error("emergency_cleanup_refused",
                         extra={"props": {"error": str(exc)[:300]}})

    async with (session_factory or db.SessionLocal)() as session:
        await session.merge(SystemStatus(key="disk", value=payload))
        await session.commit()

    if level in ("WARNING", "CRITICAL", "EMERGENCY"):
        logger.warning("disk_threshold_crossed", extra={"props": payload})
    return payload


async def notify_threshold(session) -> int:
    """Уведомление ADMIN/OWNER-пользователей при WARNING+ (дедуп 6ч) — «user receives observable signal».

    P1.6: обходим ВСЕ организации (диск — глобальный ресурс; свежая org без
    уведомлений тоже должна узнать), fallback на OWNER если носителей ADMIN нет.
    """
    from sqlalchemy import select

    from app.core.audit import notify
    from app.core.db import utcnow
    from app.models.integrations import Notification
    from app.models.system import SystemStatus
    from app.models.tenancy import Organization
    from app.events.subscribers import _users_with_role

    row = (await session.execute(select(SystemStatus).where(SystemStatus.key == "disk"))).scalars().first()
    if not row or (row.value or {}).get("level", "OK") == "OK":
        return 0
    level = row.value["level"]
    pct = row.value["pct"]
    cutoff = utcnow() - timedelta(hours=6)
    created = 0
    orgs = (await session.execute(select(Organization.id))).scalars().all()
    for org_id in orgs:
        recipients = await _users_with_role(session, org_id, "ADMIN")
        if not recipients:
            recipients = await _users_with_role(session, org_id, "OWNER")
        for admin_id in recipients:
            dup = (await session.execute(
                select(Notification.id).where(
                    Notification.organization_id == org_id,
                    Notification.user_id == admin_id,
                    Notification.type == "DISK",
                    Notification.entity_id == "disk",
                    Notification.created_at >= cutoff,
                ).limit(1))).scalars().first()
            if dup:
                continue
            await notify(session, user_id=admin_id, type="DISK",
                         title=f"Диск {level}: заполнение {pct}%",
                         message="Хранилище MODULCONTROL близко к заполнению. "
                                 "См. docs/PILOT_RUNBOOK.md → Disk warning.",
                         severity="CRITICAL" if level in ("CRITICAL", "EMERGENCY") else "WARNING",
                         entity_type="system", entity_id="disk", organization_id=org_id)
            created += 1
    if created:
        await session.commit()
    return created
