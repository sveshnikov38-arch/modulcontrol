"""Безопасная reconciliation storage-сирот (REBUILD W2-12D Этап C; RECREATED, вывод
независимого аудита F2-1).

Требование постановки (§6):
- dry-run — режим по умолчанию; удаляющий режим (--apply) запускается ТОЛЬКО явно;
- проверки TCP-портов, тихого окна и отсутствия RUNNING jobs НЕ доказывают, что
  остановлены все возможные писатели — поэтому НИ ОДИН из этих признаков не
  используется как условие разрешения удаления (флаг --maintenance отсутствует
  полностью: обойти защиту декларативным флагом невозможно);
- до появления надёжного механизма fencing либо доказуемого offline-режима --apply
  в рабочем контуре ОТКАЗЫВАЕТ до удаления файлов: удаление разрешено только в
  технически верифицированном изолированном контуре (маркер
  MODULCONTROL_TEST_STORAGE_ROOT, инъектируемый harness'ом run_isolated, при
  условии, что И каталог storage, И файл БД находятся СТРОГО внутри этого корня);
  техническая проверка путей выполняется при каждом запуске — декларативный
  «флаг offline» не вводился;
- в любых сомнительных условиях удаление запрещено (недоступная БД, RUNNING jobs,
  пути вне изолированного корня → отказ, exit 2, ДО удаления чего-либо);
- ошибки и кандидаты попадают в отчёт; удаление живой версии, чужого документа
  или чужой организации невозможно (кандидат = файл без ссылки в document_versions;
  повторная проверка ссылки выполняется в свежей сессии непосредственно перед
  удалением; повторная проверка ОБЯЗАТЕЛЬНА, но НЕ объявляется полной гарантией
  от всех гонок);
- тестирование алгоритма удаления — только в изолированной временной среде.

Безопасное разрешение гонки «скан → появилась ссылка»: повторная проверка перед
каждым удалением; файл, на который появилась ссылка, остаётся на месте (KEEP).
Ошибки удаления не замалчиваются: возвращаются в отчёте и влияют на exit code.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from sqlalchemy import select, text

from app.core.config import STORAGE_DIR
from app.core.db import SessionLocal
from app.models.documents import DocumentVersion
from app.models.system import Job

logger = logging.getLogger("modulcontrol.storage_reconciliation")

# Маркер изолированного тестового контура (SIH-1): инъектируется harness'ом
# run_isolated/isolated_backend БЕЗУСЛОВНО и удаляется из окружения потомков
# в живом режиме. Используется как ТЕХНИЧЕСКОЕ условие изоляции удаляющего
# режима (проверка фактических путей, не декларация).
TEST_STORAGE_ROOT_ENV = "MODULCONTROL_TEST_STORAGE_ROOT"


class ReconciliationRefused(Exception):
    """Отказ удаляющего режима ДО удаления (fail-closed). reason — машинно-читаемая причина."""


@dataclass
class Candidate:
    storage_key: str
    size: int
    action: str = "CANDIDATE"  # CANDIDATE | DELETED | KEEP_REFERENCED | ERROR
    detail: str = ""


@dataclass
class ReconciliationReport:
    mode: str  # DRY_RUN | APPLY
    started_at: str
    storage_dir: str
    organization_id: str | None
    scanned_files: int = 0
    live_references: int = 0
    candidates: list[Candidate] = field(default_factory=list)
    deleted: int = 0
    kept_referenced: int = 0
    errors: int = 0
    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "mode": self.mode,
            "started_at": self.started_at,
            "storage_dir": self.storage_dir,
            "organization_id": self.organization_id,
            "scanned_files": self.scanned_files,
            "live_references": self.live_references,
            "deleted": self.deleted,
            "kept_referenced": self.kept_referenced,
            "errors": self.errors,
            "warnings": self.warnings,
            "notes": self.notes,
            "candidates": [
                {"storage_key": c.storage_key, "size": c.size,
                 "action": c.action, "detail": c.detail} for c in self.candidates],
            "guarantees": (
                "Повторная проверка ссылки в свежей сессии выполняется непосредственно "
                "перед каждым удалением, но НЕ является полной гарантией против всех "
                "гонок; удаляющий режим разрешён только в технически верифицированном "
                "изолированном контуре"),
        }


def _inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _db_file_path() -> Path | None:
    """Файл БД из MC_DATABASE_URL (только SQLite-схемы); None — определить не удалось."""
    url = os.environ.get("MC_DATABASE_URL", "")
    if not url:
        return None
    for prefix in ("sqlite+aiosqlite:///", "sqlite:///"):
        if url.startswith(prefix):
            raw = url[len(prefix):]
            return Path(raw)
    return None


def apply_gate(storage_dir: Path | None = None) -> tuple[bool, str]:
    """Технический гейт удаляющего режима (F2-1). Возвращает (разрешено, причина).

    Удаление разрешено ТОЛЬКО если:
    1) задан маркер изолированного контура MODULCONTROL_TEST_STORAGE_ROOT
       (в живом контуре отсутствует → отказ);
    2) каталог storage и файл БД находятся СТРОГО внутри этого корня
       (защита от подмены цели на рабочий контур);
    3) указатель цели совпадает с фактическим STORAGE_DIR конфигурации.
    Никакие декларативные флаги (--maintenance и т.п.) гейт не обходят —
    таких флагов в модуле нет.
    """
    sd = (storage_dir or STORAGE_DIR)
    root_raw = os.environ.get(TEST_STORAGE_ROOT_ENV, "")
    if not root_raw:
        return False, (f"{TEST_STORAGE_ROOT_ENV} не задан: удаляющий режим доступен "
                       "только в изолированном тестовом контуре; в рабочем контуре "
                       "--apply отказывает до удаления (F2-1)")
    root = Path(root_raw)
    if not _inside(sd, root):
        return False, (f"каталог storage ({sd}) находится вне изолированного корня "
                       f"({root}) — удаление запрещено")
    db_file = _db_file_path()
    if db_file is None:
        return False, "не удалось определить файл БД из MC_DATABASE_URL — отказ (fail-closed)"
    if not _inside(db_file, root):
        return False, (f"файл БД ({db_file}) находится вне изолированного корня ({root}) — "
                       "удаление запрещено")
    if not db_file.exists():
        return False, f"файл БД ({db_file}) не существует — отказ (fail-closed)"
    return True, ""


async def _running_jobs_count() -> int:
    async with SessionLocal() as session:
        n = (await session.execute(
            select(text("COUNT(*)")).select_from(Job).where(Job.status == "RUNNING"))).scalar()
        return int(n or 0)


async def _all_live_keys() -> set[str]:
    """ВСЕ ссылки ВСЕХ организаций: кандидат — только файл, на который не ссылается
    ни одна строка document_versions (ссылка чужой организации защищает файл;
    F2-1: нельзя удалять файл действующей версии/другого документа или организации)."""
    async with SessionLocal() as session:
        rows = (await session.execute(select(DocumentVersion.storage_key))).scalars().all()
        return set(rows)


async def recheck_reference(storage_key: str, organization_id: str | None = None) -> bool:
    """Повторная проверка ссылки в СВЕЖЕЙ сессии непосредственно перед удалением.
    Проверка ВСЕГДА ГЛОБАЛЬНАЯ (ссылка ЛЮБОЙ организации защищает файл —
    чужую ссылку игнорировать нельзя). Обязательна; НЕ объявляется полной
    гарантией от всех гонок."""
    async with SessionLocal() as session:
        q = select(DocumentVersion.id).where(DocumentVersion.storage_key == storage_key)
        row = (await session.execute(q)).first()
        return row is not None


def _iter_storage_files(storage_dir: Path):
    for root, _dirs, files in os.walk(storage_dir):
        for name in files:
            p = Path(root) / name
            try:
                rel = p.relative_to(storage_dir).as_posix()
                size = p.stat().st_size
            except OSError:
                continue
            yield rel, size


async def scan_orphans(storage_dir: Path | None = None,
                       organization_id: str | None = None) -> tuple[list[tuple[str, int]], int]:
    """Сканирование: возвращает (кандидаты — файлы без ссылок, всего файлов).
    Кандидат = файл без ГЛОБАЛЬНОЙ ссылки; org-скоуп только СУЖАЕТ область
    по префиксу ключа (org-{id}/…), но не превращает чужие файлы в кандидатов
    (дефект «scoped delete чужих файлов» найден тестом Этапа C и закрыт).
    Dry-run безопасен в любом контуре: только чтение ФС и БД."""
    sd = (storage_dir or STORAGE_DIR)
    live = await _all_live_keys()
    prefix = f"org-{organization_id}/" if organization_id else None
    candidates: list[tuple[str, int]] = []
    total = 0
    for rel, size in _iter_storage_files(sd):
        total += 1
        if rel in live:
            continue
        if prefix and not rel.startswith(prefix):
            continue  # вне скоупа организации — не кандидат и не трогается
        candidates.append((rel, size))
    return candidates, total


async def run_reconciliation(*, apply: bool, organization_id: str | None = None,
                             storage_dir: Path | None = None,
                             report_path: str | None = None) -> ReconciliationReport:
    """Полный цикл reconciliation. apply=False → dry-run (ничего не удаляется).
    apply=True → технический гейт изоляции; отказ = ReconciliationRefused ДО удаления."""
    sd = (storage_dir or STORAGE_DIR)
    report = ReconciliationReport(
        mode="APPLY" if apply else "DRY_RUN",
        started_at=datetime.utcnow().isoformat() + "Z",
        storage_dir=str(sd), organization_id=organization_id)
    report.notes.append(
        "Dry-run по умолчанию; --apply только в технически верифицированном изолированном "
        "контуре; порт-чеки/тихое окно/отсутствие RUNNING jobs не используются как "
        "доказательство остановки писателей (F2-1)")

    if apply:
        allowed, reason = apply_gate(sd)
        if not allowed:
            raise ReconciliationRefused(reason)
        running = await _running_jobs_count()
        if running > 0:
            # сомнительные условия → запрет (дополнительная защита, не обход)
            raise ReconciliationRefused(
                f"обнаружены RUNNING jobs ({running}) — сомнительные условия, удаление запрещено")
        queued = None
        try:
            async with SessionLocal() as session:
                queued = (await session.execute(
                    select(text("COUNT(*)")).select_from(Job).where(Job.status == "QUEUED"))).scalar()
        except Exception:  # noqa: BLE001
            queued = None
        if queued:
            report.warnings.append(f"QUEUED jobs: {queued} (учтены в отчёте; удаление продолжается "
                                   "только для файлов без ссылок)")
        # доступность БД проверена выше (запросы выполнялись); отказ при сбое — fail-closed
    elif not report.mode:
        raise ReconciliationRefused("неопределённый режим")

    candidates, total = await scan_orphans(sd, organization_id)
    report.scanned_files = total
    live_count = await _all_live_keys()
    report.live_references = len(live_count)
    for key, size in candidates:
        cand = Candidate(storage_key=key, size=size)
        if apply:
            # повторная ГЛОБАЛЬНАЯ проверка непосредственно перед удалением (обязательна):
            # ссылка любой организации защищает файл; не является полной гарантией от гонок
            if await recheck_reference(key):
                cand.action = "KEEP_REFERENCED"
                cand.detail = "ссылка появилась после скана — файл сохранён"
                report.kept_referenced += 1
            else:
                from app.services.storage import get_storage

                try:
                    await get_storage().delete(key)
                    cand.action = "DELETED"
                    report.deleted += 1
                except Exception as exc:  # noqa: BLE001 — ошибки не замалчиваются
                    cand.action = "ERROR"
                    cand.detail = f"{type(exc).__name__}: {exc}"
                    report.errors += 1
                    logger.error("reconciliation_delete_failed",
                                 extra={"props": {"storage_key": key[:128], "error": cand.detail}})
        report.candidates.append(cand)
    if report_path:
        import json

        Path(report_path).write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=1),
                                     encoding="utf-8")
    logger.info("storage_reconciliation_finished",
                extra={"props": {"mode": report.mode, "scanned": report.scanned_files,
                                 "candidates": len(report.candidates), "deleted": report.deleted,
                                 "errors": report.errors, "kept": report.kept_referenced}})
    return report
