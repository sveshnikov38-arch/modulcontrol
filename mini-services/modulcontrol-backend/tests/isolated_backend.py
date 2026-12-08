#!/usr/bin/env python3
"""Изолированный тестовый контур MODULCONTROL (FINANCIAL CANON FINAL HARDENING §5).

Поднимает ОТДЕЛЬНЫЙ экземпляр backend (uvicorn, случайный свободный порт) на
временной SQLite-БД во временном каталоге: собственные БД, storage, offsite.
Рабочая БД, SMOKE-организация постоянного контура и демо-данные не затрагиваются
НИ чтением, НИ записью (запрет постоянного контура — FINAL HARDENING §5/§6;
практика API-e2e на постоянном SMOKE-контуре org 6bc26831 прекращена).

Гарантии изоляции:
  - MC_DATABASE_URL      → <tempdir>/isolated.db     (своя БД, worker.lock рядом);
  - MC_STORAGE_DIR       → <tempdir>/storage         (файлы не попадают в data/storage);
  - MC_BACKUP_OFFSITE_DIR→ <tempdir>/offsite         (бэкапы — во временном каталоге);
  - MC_SEED_DEMO_ON_START=false                       (демо-seed не запускается);
  - BACKUP_DIR = Path(storage_dir).parent/"backups"   → <tempdir>/backups.

Использование:
    from tests.isolated_backend import isolated_backend

    with isolated_backend() as mc:
        # mc.base    = "http://127.0.0.1:<port>/api/v1"
        # mc.health  = "http://127.0.0.1:<port>/health"
        # mc.db_path, mc.log_path — артефакты изолированного прогона
        ...
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
_HEALTH_TIMEOUT = 120.0


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@dataclass
class IsolatedBackend:
    """Дескриптор запущенного изолированного контура."""
    base: str = ""
    health: str = ""
    port: int = 0
    db_path: str = ""
    log_path: str = ""
    root: str = ""
    process: subprocess.Popen | None = field(default=None, repr=False)

    def wait_healthy(self, timeout: float = _HEALTH_TIMEOUT) -> None:
        deadline = time.time() + timeout
        last_err: str = ""
        while time.time() < deadline:
            if self.process is not None and self.process.poll() is not None:
                tail = ""
                try:
                    with open(self.log_path, encoding="utf-8") as fh:
                        tail = fh.read()[-2000:]
                except OSError:
                    pass
                raise RuntimeError(f"изолированный backend упал при старте:\n{tail}")
            try:
                with urllib.request.urlopen(self.health, timeout=3) as resp:
                    if resp.status == 200:
                        return
            except Exception as exc:  # noqa: BLE001
                last_err = str(exc)
            time.sleep(0.4)
        raise RuntimeError(f"health не отвечал {timeout:.0f}s ({last_err})")

    def stop(self) -> None:
        if self.process is None:
            return
        self.process.terminate()
        try:
            self.process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=10)


class isolated_backend:
    """Contextmanager: запуск/остановка изолированного backend-инстанса."""

    def __init__(self, keep: bool | None = None, env_extra: dict | None = None) -> None:
        self.keep = (os.environ.get("MC_KEEP_ISOLATED") == "1") if keep is None else keep
        self.env_extra = dict(env_extra or {})

    def __enter__(self) -> IsolatedBackend:
        root = tempfile.mkdtemp(prefix="mc-isolated-")
        port = _free_port()
        db_path = os.path.join(root, "isolated.db")
        storage = os.path.join(root, "storage")
        offsite = os.path.join(root, "offsite")
        log_path = os.path.join(root, "uvicorn.log")
        env = os.environ.copy()
        # G-1 (15.10.2026): изолированный uvicorn не наследует live-разрешение —
        # MODULCONTROL_LIVE_MODE удаляется из окружения потомка.
        env.pop("MODULCONTROL_LIVE_MODE", None)
        # MASTER SPEC (26.10.2026): изолированный тестовый контур — отдельная БД
        # во временном каталоге, live-система не затрагивается; WRITE-LOCKDOWN
        # R2 (a3d0a93) fail-closed блокирует старт на БД без alembic_version и
        # отклоняет изменяющие запросы. ТЗ нового промпта (§3 «Безопасность
        # работы») явно разрешает изолированному тестовому процессу конфигурацию
        # записи: фиксируем MODULCONTROL_WRITE_LOCKDOWN=0 ТОЛЬКО потомку
        # (изолированный uvicorn на tempdir-БД), переменная родительского
        # окружения и live-процессы не изменяются.
        env["MODULCONTROL_WRITE_LOCKDOWN"] = "0"
        # MASTER SPEC W8: доп. переменные теста (например серверный секрет
        # inbox-вебхука) — только потомку, родительское окружение не меняется
        env.update(self.env_extra)
        env.update({
            # SIH-1 (15.10.2026): безусловный маркер изоляции storage — uvicorn-
            # потомок помечается каноническим корнем временного контура; import-
            # тайм и call-time гарды maintenance-модулей проверяют пути ДО операций.
            "MODULCONTROL_TEST_STORAGE_ROOT": root,
            "MC_DATABASE_URL": f"sqlite+aiosqlite:///{db_path}",
            "MC_STORAGE_DIR": storage,
            "MC_BACKUP_OFFSITE_DIR": offsite,
            "MC_SEED_DEMO_ON_START": "false",
            # W17-FINAL S5: изолированный контур не гоняет scheduler first-tick
            # full backup (детерминизм outbox-наборов; обслуживание тестируется
            # suites'ами явно через API)
            "MC_MAINTENANCE_SCHEDULER_DISABLED": "true",
        })
        log_fh = open(log_path, "w", encoding="utf-8")
        proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app",
             "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning",
             # MASTER SPEC W9: uvicorn CLI по умолчанию доверяет XFF от 127.0.0.1
             # и переписывает request.client leftmost-адресом (спуфабельно).
             # Изолированный контур тестирует APP-слой политики (trusted_proxy_hops):
             # proxy-headers uvicorn отключены, XFF парсит сам middleware.
             "--no-proxy-headers"],
            cwd=str(BACKEND_DIR), env=env, stdout=log_fh, stderr=subprocess.STDOUT)
        log_fh.close()  # дочерний процесс унаследовал дескриптор; родителю он не нужен
        mc = IsolatedBackend(
            base=f"http://127.0.0.1:{port}/api/v1",
            health=f"http://127.0.0.1:{port}/health",
            port=port, db_path=db_path, log_path=log_path, root=root, process=proc)
        try:
            mc.wait_healthy()
        except Exception:
            mc.stop()
            if not self.keep:
                shutil.rmtree(root, ignore_errors=True)
            raise
        # Доказательство изоляции: БД существует именно во временном каталоге
        assert os.path.exists(db_path), "isolated DB not created in tempdir"
        self._mc = mc
        return mc

    def __exit__(self, exc_type, exc, tb) -> None:
        mc = getattr(self, "_mc", None)
        if mc is None:
            return
        mc.stop()
        if not self.keep:
            shutil.rmtree(mc.root, ignore_errors=True)
