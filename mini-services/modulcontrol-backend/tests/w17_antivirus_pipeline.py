#!/usr/bin/env python3
"""W17 BLOCK E — antivirus pipeline (R-03-043, закрытие AV-slot в validate_upload).

Изолированный standalone-набор: поднимает tests/clamd_test_daemon.py (тестовый
clamd INSTREAM-демон на случайном порту) и проверяет ПОЛНЫЙ конвейер
app/services/antivirus.py (реальный wire-протокол clamd INSTREAM):

  (a)  clean file → allow;
  (b)  EICAR → quarantine + журнал + файл в карантине с 0600 + SHA256 зафиксирован
       (JSONL + SecurityLog в изолированной unit-БД);
  (c)  сканер недоступен + fail_closed=True → quarantine (fail-closed);
  (d)  сканер недоступен + fail_closed=False → allow + WARN-событие (fail-open политика);
  (e)  zip bomb (ratio ~1000:1 > 500) → reject с машинной причиной;
  (f)  битый/обрезанный zip → reject (archive_corrupted);
  (g)  вложенные zip глубже лимита (4 уровня > 3) → reject (archive_depth_exceeded);
  (h)  MIME-подмена (PNG-байты под .pdf, strict mode) → reject (mime_signature_mismatch);
  (i)  oversized файл → reject гейтом размера (file_too_large);
  (j)  antivirus_enabled=False → passthrough no-op (без обращения к сканеру,
       без побочных эффектов);
  X1)  ICAP REQMOD-адаптер: реальный фрейминг RFC 3507 против мини-ICAP-сервера
       (clean → allow; EICAR → infected + Threat-имя из X-Infection-Found);
  X2)  EICAR внутри zip: entry-скан конвейера ловит заражённый архив;
  API) интеграция через isolated_backend: MC_ANTIVIRUS_ENABLED=true, загрузка
       EICAR через POST /documents/upload → 422 AV_QUARANTINED (machine-readable),
       clean → 200, файл в карантине бэкенда.

Постоянная БД / живой :3010 / demo-данные не используются: unit-часть —
временная БД в /tmp/my-project/w17-av (PolarFS, вне репо); API-часть —
isolated_backend (tempdir). Запуск одним вызовом:

    /home/z/.venv/bin/python3 tests/w17_antivirus_pipeline.py
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import shutil
import socket
import sqlite3
import stat
import struct
import subprocess
import sys
import threading
import time
import uuid
import zipfile
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
ART = Path("/tmp/my-project/w17-av")  # PolarFS-артефакты — вне репо
ART.mkdir(parents=True, exist_ok=True)
CASES = ART / "cases"

# Изоляция unit-контура ДО импорта app-модулей: временная БД/storage/offsite
# (постоянная БД и data/ репо не затрагиваются). Под run_isolated.py env уже
# изолирован — setdefault ничего не переопределяет.
os.environ.setdefault("MC_DATABASE_URL", f"sqlite+aiosqlite:///{ART / 'unit.db'}")
os.environ.setdefault("MC_STORAGE_DIR", str(ART / "storage"))
os.environ.setdefault("MC_BACKUP_OFFSITE_DIR", str(ART / "offsite"))
os.environ.setdefault("MODULCONTROL_SEED_DEMO_ON_START", "false")

sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(BACKEND_DIR / "tests"))

from app.core.config import settings  # noqa: E402
from app.services import antivirus  # noqa: E402
from app.services.antivirus import (  # noqa: E402
    AV_CLEAN, AV_INFECTED, AV_SKIPPED, VERDICT_ALLOW, VERDICT_QUARANTINE, VERDICT_REJECT,
    enforce, scan_and_gate, scan_clamd, scan_icap)

# EICAR-тест-сигнал (стандартный публичный тестовый файл, безвреден)
EICAR = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
EICAR_MARKER = b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE"

TAG = "W17AV"
failures: list[str] = []
CHECKS = {"n": 0}


def check(name: str, passed: bool, detail: str = "") -> bool:
    CHECKS["n"] += 1
    print(f"  [{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def dead_port(exclude: set[int] | None = None) -> int:
    """Закрытый порт (connection refused): bind → immediate close."""
    while True:
        port = free_port()
        if exclude and port in exclude:
            continue
        return port


def case_dir(name: str) -> Path:
    d = CASES / name
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---------------------------------------------------------------- settings-мутации
_SAVED: dict[str, object] = {}


def av_set(**kw) -> None:
    for k, v in kw.items():
        _SAVED.setdefault(k, getattr(settings, k))
        setattr(settings, k, v)


def av_restore() -> None:
    for k, v in _SAVED.items():
        setattr(settings, k, v)
    _SAVED.clear()


# ---------------------------------------------------------------- test daemon
class ClamdTestDaemon:
    """Управление tests/clamd_test_daemon.py как subprocess (ТЕСТОВЫЙ контур)."""

    def __init__(self, fail_mode: str = "") -> None:
        self.fail_mode = fail_mode
        self.port = free_port()
        self.proc: subprocess.Popen | None = None

    def start(self) -> None:
        env = os.environ.copy()
        env["CLAMD_TEST_DAEMON_FAIL_MODE"] = self.fail_mode
        self.proc = subprocess.Popen(
            [sys.executable, str(BACKEND_DIR / "tests" / "clamd_test_daemon.py"),
             "--port", str(self.port)],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        deadline = time.time() + 15
        while time.time() < deadline:
            if self.proc.poll() is not None:
                out = self.proc.stdout.read() if self.proc.stdout else ""
                raise RuntimeError(f"clamd test daemon упал при старте: {out[-500:]}")
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.5):
                    return  # READY
            except OSError:
                time.sleep(0.2)
        raise RuntimeError("clamd test daemon не поднялся за 15s")

    def stop(self) -> None:
        if self.proc is None:
            return
        self.proc.terminate()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=3)


def journal_records(case: Path) -> list[dict]:
    path = case / "av-journal.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def quarantine_payload_files(case: Path) -> list[Path]:
    return [p for p in case.iterdir() if p.is_file() and p.name != "av-journal.jsonl"]


def ensure_security_log_table() -> None:
    """Unit-БД: создать security_logs для проверки best-effort DB-аудита."""
    from app.core.db import engine
    from app.models.system import SecurityLog

    async def _mk() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(lambda sync_conn: SecurityLog.__table__.create(sync_conn, checkfirst=True))

    asyncio.run(_mk())


def security_log_rows(event_type: str) -> list[tuple]:
    db_path = os.environ["MC_DATABASE_URL"].replace("sqlite+aiosqlite:///", "")
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=30)
    try:
        return con.execute("SELECT event_type, details FROM security_logs WHERE event_type = ?",
                           (event_type,)).fetchall()
    finally:
        con.close()


def zip_bytes(entries: list[tuple[str, bytes]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries:
            zf.writestr(name, data)
    return buf.getvalue()


# ---------------------------------------------------------------- (a)-(j)
def run_unit_checks(daemon: ClamdTestDaemon) -> None:
    print("\n▶ (a)-(j) конвейер antivirus.scan_and_gate против clamd test daemon "
          f"(127.0.0.1:{daemon.port})")

    # ---------- (a) clean → allow
    case = case_dir("a_clean")
    av_set(antivirus_enabled=True, antivirus_scanner="clamd", antivirus_clamd_host="127.0.0.1",
           antivirus_clamd_port=daemon.port, antivirus_fail_closed=True, antivirus_mime_strict=True,
           antivirus_timeout_s=5.0, antivirus_quarantine_dir=str(case))
    try:
        v = asyncio.run(scan_and_gate(b"plain clean text - nothing malicious here", "clean-note.txt",
                                      "org-w17av"))
        check("(a) clean файл → allow", v.decision == VERDICT_ALLOW and v.reason == "clean",
              f"decision={v.decision} reason={v.reason}")
        check("(a) scanner_result честный: clean/scanner=clamd",
              v.scanner_result.get("status") == AV_CLEAN and v.scanner_result.get("scanner") == "clamd",
              f"{v.scanner_result}")
        check("(a) SCAN-запись в журнале (filename/sha256/verdict/scanner)",
              any(r.get("event") == "SCAN" and r.get("sha256") == v.sha256
                  and r.get("scanner") == "clamd" for r in journal_records(case)),
              f"journal={journal_records(case)}")
    finally:
        av_restore()

    # ---------- (b) EICAR → quarantine + карантин 0600 + sha256 + аудит
    case = case_dir("b_eicar")
    av_set(antivirus_enabled=True, antivirus_scanner="clamd", antivirus_clamd_port=daemon.port,
           antivirus_fail_closed=True, antivirus_quarantine_dir=str(case))
    try:
        v = asyncio.run(scan_and_gate(EICAR, "eicar-sample.txt", "org-w17av"))
        check("(b) EICAR → quarantine", v.decision == VERDICT_QUARANTINE and v.reason == "infected",
              f"decision={v.decision} reason={v.reason} result={v.scanner_result}")
        check("(b) сигнатура сканера распознана",
              "eicar" in str(v.scanner_result.get("signature", "")).lower(),
              f"{v.scanner_result}")
        payloads = quarantine_payload_files(case)
        check("(b) файл в карантине", len(payloads) == 1, f"{[p.name for p in payloads]}")
        if payloads:
            mode = stat.S_IMODE(payloads[0].stat().st_mode)
            check("(b) права карантинного файла 0600", mode == 0o600, f"mode={oct(mode)}")
        recs = [r for r in journal_records(case) if r.get("event") == "QUARANTINE"]
        check("(b) QUARANTINE-запись журнала содержит SHA256",
              len(recs) == 1 and recs[0].get("sha256") == v.sha256 and len(v.sha256) == 64,
              f"recs={recs[:1]}")
        try:
            rows = security_log_rows("ANTIVIRUS_QUARANTINE")
            check("(b) SecurityLog-аудит в изолированной БД (sha256 зафиксирован)",
                  len(rows) >= 1 and any(v.sha256 in str(row[1]) for row in rows),
                  f"rows={len(rows)}")
        except sqlite3.Error as exc:
            check("(b) SecurityLog-аудит в изолированной БД (sha256 зафиксирован)",
                  False, f"sqlite: {exc}")
    finally:
        av_restore()

    # ---------- (c) сканер недоступен + fail_closed=True → quarantine
    case = case_dir("c_failclosed")
    av_set(antivirus_enabled=True, antivirus_scanner="clamd", antivirus_clamd_port=dead_port(),
           antivirus_fail_closed=True, antivirus_quarantine_dir=str(case))
    try:
        v = asyncio.run(scan_and_gate(b"content unknown - scanner is down", "case-c.txt", "org-w17av"))
        check("(c) сканер недоступен + fail_closed=True → quarantine (fail-closed, НЕ allow)",
              v.decision == VERDICT_QUARANTINE and v.reason == "scanner_unavailable",
              f"decision={v.decision} reason={v.reason} result={v.scanner_result}")
        check("(c) файл отправлен в карантин на переналадку",
              len(quarantine_payload_files(case)) == 1,
              f"{[p.name for p in quarantine_payload_files(case)]}")
    finally:
        av_restore()

    # ---------- (d) сканер недоступен + fail_closed=False → allow + WARN
    case = case_dir("d_failopen")
    av_set(antivirus_enabled=True, antivirus_scanner="clamd", antivirus_clamd_port=dead_port(),
           antivirus_fail_closed=False, antivirus_quarantine_dir=str(case))
    try:
        v = asyncio.run(scan_and_gate(b"content unknown - scanner is down", "case-d.txt", "org-w17av"))
        check("(d) сканер недоступен + fail_closed=False → allow (документированная fail-open политика)",
              v.decision == VERDICT_ALLOW and v.reason == "scanner_unavailable_fail_open",
              f"decision={v.decision} reason={v.reason}")
        recs = [r for r in journal_records(case) if r.get("event") == "WARN"]
        check("(d) WARN-событие в журнале (честный статус, не тихий пропуск)",
              len(recs) == 1 and recs[0].get("sha256") == v.sha256, f"recs={len(recs)}")
        try:
            rows = security_log_rows("ANTIVIRUS_WARN")
            check("(d) SecurityLog WARN-аудит в изолированной БД", len(rows) >= 1, f"rows={len(rows)}")
        except sqlite3.Error as exc:
            check("(d) SecurityLog WARN-аудит в изолированной БД", False, f"sqlite: {exc}")
    finally:
        av_restore()

    # ---------- (e) zip bomb (ratio)
    case = case_dir("e_bomb")
    av_set(antivirus_enabled=True, antivirus_scanner="clamd", antivirus_clamd_port=daemon.port,
           antivirus_quarantine_dir=str(case))
    try:
        bomb = zip_bytes([("zeros.bin", b"\x00" * (20 * 1024 * 1024))])
        with zipfile.ZipFile(io.BytesIO(bomb)) as zf:
            info = zf.infolist()[0]
            ratio = info.file_size // max(info.compress_size, 1)
        check("(e) подготовка: bomb ratio > 500:1 (лимит конвейера)", ratio > 500, f"ratio={ratio}")
        v = asyncio.run(scan_and_gate(bomb, "bomb.zip", "org-w17av"))
        check("(e) zip bomb → reject с машинной причиной",
              v.decision == VERDICT_REJECT and v.reason == "archive_compression_ratio_exceeded",
              f"decision={v.decision} reason={v.reason}")
        check("(e) bomb НЕ сканировался и НЕ карантинился (гейт сработал до сканера)",
              v.scanner_result.get("reason") == "archive_guard"
              and not quarantine_payload_files(case),
              f"{v.scanner_result}")
    finally:
        av_restore()

    # ---------- (f) corrupted zip
    case = case_dir("f_corrupt")
    av_set(antivirus_enabled=True, antivirus_scanner="clamd", antivirus_clamd_port=daemon.port,
           antivirus_quarantine_dir=str(case))
    try:
        v = asyncio.run(scan_and_gate(b"PK\x03\x04" + b"truncated garbage tail" * 8, "broken.zip",
                                      "org-w17av"))
        check("(f) битый zip (BadZipFile) → reject archive_corrupted",
              v.decision == VERDICT_REJECT and v.reason == "archive_corrupted",
              f"decision={v.decision} reason={v.reason}")
        # обрезанный валидный zip тоже обязан быть отклонён (truncation)
        good = zip_bytes([("doc.txt", b"A" * 5000)])
        truncated = good[: int(len(good) * 0.6)]
        v2 = asyncio.run(scan_and_gate(truncated, "cut.zip", "org-w17av"))
        check("(f) обрезанный валидный zip → reject archive_corrupted",
              v2.decision == VERDICT_REJECT and v2.reason == "archive_corrupted",
              f"decision={v2.decision} reason={v2.reason}")
    finally:
        av_restore()

    # ---------- (g) nested zip глубже лимита
    case = case_dir("g_nested")
    av_set(antivirus_enabled=True, antivirus_scanner="clamd", antivirus_clamd_port=daemon.port,
           antivirus_zip_max_depth=3, antivirus_quarantine_dir=str(case))
    try:
        z1 = zip_bytes([("leaf.txt", b"innermost clean payload")])
        z2 = zip_bytes([("layer.zip", z1)])
        z3 = zip_bytes([("layer.zip", z2)])
        z4 = zip_bytes([("layer.zip", z3)])
        v = asyncio.run(scan_and_gate(z4, "deep.zip", "org-w17av"))
        check("(g) вложенность 4 zip > лимита 3 → reject archive_depth_exceeded",
              v.decision == VERDICT_REJECT and v.reason == "archive_depth_exceeded",
              f"decision={v.decision} reason={v.reason}")
        # контроль: глубина В ПРЕДЕЛЕ лимита (3 уровня) проходит гард
        v_ok = asyncio.run(scan_and_gate(z3, "deep3.zip", "org-w17av"))
        check("(g) глубина 3 (в лимите) проходит archive-guard",
              v_ok.decision in (VERDICT_ALLOW, VERDICT_QUARANTINE),
              f"decision={v_ok.decision} reason={v_ok.reason}")
    finally:
        av_restore()

    # ---------- (h) MIME mismatch (strict)
    case = case_dir("h_mime")
    av_set(antivirus_enabled=True, antivirus_scanner="clamd", antivirus_clamd_port=daemon.port,
           antivirus_mime_strict=True, antivirus_quarantine_dir=str(case))
    try:
        v = asyncio.run(scan_and_gate(b"\x89PNG\r\n\x1a\n" + b"\x00" * 120, "invoice.pdf", "org-w17av"))
        check("(h) PNG-байты под .pdf (strict) → reject mime_signature_mismatch",
              v.decision == VERDICT_REJECT and v.reason == "mime_signature_mismatch",
              f"decision={v.decision} reason={v.reason}")
        # нестрогий режим: тот же контент доходит до сканера (политика конфигурируема)
        av_set(antivirus_mime_strict=False)
        v2 = asyncio.run(scan_and_gate(b"\x89PNG\r\n\x1a\n" + b"\x00" * 120, "invoice.pdf", "org-w17av"))
        check("(h) antivirus_mime_strict=False → гард MIME пропускает (решение за сканером)",
              v2.decision in (VERDICT_ALLOW, VERDICT_QUARANTINE),
              f"decision={v2.decision} reason={v2.reason}")
    finally:
        av_restore()

    # ---------- (i) oversized
    case = case_dir("i_size")
    av_set(antivirus_enabled=True, antivirus_scanner="clamd", antivirus_clamd_port=daemon.port,
           antivirus_max_file_size=1024, antivirus_quarantine_dir=str(case))
    try:
        v = asyncio.run(scan_and_gate(b"B" * 2048, "big.bin", "org-w17av"))
        check("(i) oversized → reject file_too_large (гейт размера конвейера)",
              v.decision == VERDICT_REJECT and v.reason == "file_too_large",
              f"decision={v.decision} reason={v.reason}")
    finally:
        av_restore()

    # ---------- (j) disabled → no-op passthrough
    case = case_dir("j_disabled")
    av_set(antivirus_enabled=False, antivirus_clamd_port=dead_port(),
           antivirus_quarantine_dir=str(case))
    try:
        v = asyncio.run(scan_and_gate(EICAR, "passthrough.txt", "org-w17av"))
        check("(j) antivirus_enabled=False → allow/policy_disabled (passthrough даже для EICAR)",
              v.decision == VERDICT_ALLOW and v.reason == "policy_disabled"
              and v.scanner_result.get("status") == AV_SKIPPED,
              f"decision={v.decision} reason={v.reason} result={v.scanner_result}")
        check("(j) no-op БЕЗ побочных эффектов: ни журнала, ни карантина, ни обращения к сканеру",
              not list(case.iterdir()), f"dir={[p.name for p in case.iterdir()]}")
    finally:
        av_restore()


# ---------------------------------------------------------------- X1: ICAP framing
class MiniIcapServer:
    """Мини-ICAP-сервер для верификации REQMOD-фрейминга адаптера (тестовый контур):
    читает запрос до chunked-терминатора, отвечает ICAP/1.0 200 OK с
    X-Infection-Found при EICAR в теле. Один поток, соединение за соединением."""

    def __init__(self) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = int(self.sock.getsockname()[1])
        self.captured: list[bytes] = []
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True)

    def _serve(self) -> None:
        self.sock.settimeout(0.3)
        while not self._stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                buf = b""
                while b"0\r\n\r\n" not in buf and len(buf) < 32 * 1024 * 1024:
                    part = conn.recv(65536)
                    if not part:
                        break
                    buf += part
                self.captured.append(buf)
                infected = EICAR_MARKER in buf
                head = 'ICAP/1.0 200 OK\r\nISTag: "w17-av-test"\r\n'
                if infected:
                    head += "X-Infection-Found: Type=0, Resolution=2, Threat=Eicar-Test-Virus\r\n"
                head += "Encapsulated: null-body=0\r\n\r\n"
                conn.sendall(head.encode())
            except OSError:
                pass
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.thread.join(timeout=3)
        self.sock.close()


def run_icap_checks() -> None:
    print("\n▶ X1. ICAP/1.0 REQMOD-адаптер — фрейминг RFC 3507 против мини-ICAP-сервера")
    srv = MiniIcapServer()
    srv.start()
    case = case_dir("x1_icap")
    av_set(antivirus_enabled=True, antivirus_scanner="icap",
           antivirus_icap_url=f"icap://127.0.0.1:{srv.port}/scan",
           antivirus_timeout_s=5.0, antivirus_quarantine_dir=str(case))
    try:
        direct = scan_icap(b"clean body", f"icap://127.0.0.1:{srv.port}/scan", 5.0)
        check("X1.1 clean → ICAP 200 без X-Infection-Found → clean",
              direct.get("status") == AV_CLEAN, f"{direct}")
        inf = scan_icap(EICAR, f"icap://127.0.0.1:{srv.port}/scan", 5.0)
        check("X1.2 EICAR → X-Infection-Found (Threat=Eicar-Test-Virus) → infected",
              inf.get("status") == AV_INFECTED and "eicar" in str(inf.get("signature", "")).lower(),
              f"{inf}")
        req = srv.captured[0] if srv.captured else b""
        check("X1.3 фрейминг REQMOD: request-line + Encapsulated(req-hdr=0, req-body) + chunked-тело",
              req.startswith(b"REQMOD ") and b" ICAP/1.0\r\n" in req
              and b"Encapsulated: req-hdr=0, req-body=" in req and req.endswith(b"\r\n0\r\n\r\n"),
              f"head={req[:80]!r}")
        v = asyncio.run(scan_and_gate(EICAR, "icap-sample.txt", "org-w17av"))
        check("X1.4 конвейер через ICAP-сканер: EICAR → quarantine",
              v.decision == VERDICT_QUARANTINE and v.reason == "infected"
              and v.scanner_result.get("scanner") == "icap",
              f"decision={v.decision} reason={v.reason} result={v.scanner_result}")
    finally:
        av_restore()
        srv.stop()


# ---------------------------------------------------------------- X2: EICAR in zip
def run_zip_eicar_check(daemon: ClamdTestDaemon) -> None:
    print("\n▶ X2. EICAR внутри zip — entry-скан конвейера (daemon сканирует архивы)")
    case = case_dir("x2_zipeicar")
    av_set(antivirus_enabled=True, antivirus_scanner="clamd", antivirus_clamd_port=daemon.port,
           antivirus_quarantine_dir=str(case))
    try:
        archive = zip_bytes([("readme.txt", b"innocent"), ("payload.txt", EICAR)])
        v = asyncio.run(scan_and_gate(archive, "infected-archive.zip", "org-w17av"))
        check("X2 zip с EICAR-entry → quarantine (архивное покрытие)",
              v.decision == VERDICT_QUARANTINE and v.reason == "infected",
              f"decision={v.decision} reason={v.reason}")
    finally:
        av_restore()


# ---------------------------------------------------------------- enforce (мэппинг ошибок)
def run_enforce_checks() -> None:
    print("\n▶ enforce(): вердикты → machine-readable коды AV_QUARANTINED/AV_REJECTED")
    from app.core.errors import AppError

    q = antivirus.Verdict(decision=VERDICT_QUARANTINE, reason="infected", scanner_result={},
                          sha256="0" * 64)
    r = antivirus.Verdict(decision=VERDICT_REJECT, reason="archive_corrupted", scanner_result={},
                          sha256="0" * 64)
    ok = antivirus.Verdict(decision=VERDICT_ALLOW, reason="clean", scanner_result={}, sha256="0" * 64)
    try:
        enforce(q)
        check("X3.1 quarantine → AntivirusQuarantined", False, "исключение не поднято")
    except AppError as exc:
        check("X3.1 quarantine → AntivirusQuarantined",
              type(exc).__name__ == "AntivirusQuarantined" and exc.code == "AV_QUARANTINED"
              and exc.status_code == 422 and exc.details["antivirus"]["reason"] == "infected",
              f"{type(exc).__name__} code={getattr(exc, 'code', None)}")
    try:
        enforce(r)
        check("X3.2 reject → AntivirusRejected", False, "исключение не поднято")
    except AppError as exc:
        check("X3.2 reject → AntivirusRejected",
              type(exc).__name__ == "AntivirusRejected" and exc.code == "AV_REJECTED"
              and exc.status_code == 422, f"{type(exc).__name__} code={getattr(exc, 'code', None)}")
    check("X3.3 allow проходит enforce() без исключения", enforce(ok) is ok, "")


# ---------------------------------------------------------------- API-интеграция
def run_api_integration(daemon: ClamdTestDaemon) -> None:
    print("\n▶ API. Интеграция upload-цепочки: isolated_backend + MC_ANTIVIRUS_ENABLED=true")
    from isolated_backend import isolated_backend

    qdir = ART / "quarantine-api"
    shutil.rmtree(qdir, ignore_errors=True)
    with isolated_backend(env_extra={
        "MC_ANTIVIRUS_ENABLED": "true",
        "MC_ANTIVIRUS_CLAMD_PORT": str(daemon.port),
        "MC_ANTIVIRUS_QUARANTINE_DIR": str(qdir),
    }) as mc:
        import httpx

        email = f"w17av-{uuid.uuid4().hex[:8]}@example.com"
        reg = httpx.post(f"{mc.base}/auth/register", json={
            "email": email, "password": "AvPipeline123!", "first_name": "W17", "last_name": "AV",
            "organization_name": f"AV-ORG-{uuid.uuid4().hex[:6]}"}, timeout=60)
        token = ((reg.json() or {}).get("data") or {}).get("access_token", "")
        if not check("API.0 регистрация организации-владельца", bool(token),
                     f"st={reg.status_code} body={str(reg.text)[:150]}"):
            return
        headers = {"Authorization": f"Bearer {token}"}

        resp = httpx.post(f"{mc.base}/documents/upload", headers=headers,
                          files={"file": ("eicar.txt", EICAR, "text/plain")},
                          data={"document_type": "OTHER"}, timeout=60)
        body = resp.json() or {}
        code = (body.get("error") or {}).get("code", "")
        av_details = ((body.get("error") or {}).get("details") or {}).get("antivirus") or {}
        check("API.1 EICAR через POST /documents/upload → 422 AV_QUARANTINED (machine-readable)",
              resp.status_code == 422 and code == "AV_QUARANTINED",
              f"st={resp.status_code} code={code} body={str(body)[:180]}")
        check("API.2 детали ошибки machine-readable: reason=infected + sha256",
              av_details.get("reason") == "infected" and len(str(av_details.get("sha256", ""))) == 64,
              f"details={str(av_details)[:180]}")
        quarantined = [p for p in qdir.iterdir() if p.is_file()] if qdir.exists() else []
        check("API.3 backend поместил файл в карантин (config antivirus_quarantine_dir)",
              len(quarantined) >= 1, f"{[p.name for p in quarantined][:5]}")
        if quarantined:
            mode = stat.S_IMODE(quarantined[0].stat().st_mode)
            check("API.4 карантинный файл backend'а с правами 0600", mode == 0o600, f"mode={oct(mode)}")

        clean = httpx.post(f"{mc.base}/documents/upload", headers=headers,
                           files={"file": ("clean.txt", b"absolutely clean text", "text/plain")},
                           data={"document_type": "OTHER"}, timeout=60)
        check("API.5 clean upload проходит конвейер → 200",
              clean.status_code == 200, f"st={clean.status_code} body={str(clean.text)[:150]}")
        meta = (clean.json() or {}).get("meta") or {}
        check("API.6 W15-F malware_scan hook не сломан (SKIPPED, не настроен)",
              (meta.get("malware_scan") or {}).get("status") == "SKIPPED", f"meta={meta}")


# ---------------------------------------------------------------- main
def main() -> int:
    print(f"=== {TAG}: antivirus pipeline (R-03-043) — изолированный прогон ===")
    print(f"Артефакты: {ART} (PolarFS, вне репо); unit-БД: {os.environ['MC_DATABASE_URL']}")
    daemon = ClamdTestDaemon()
    try:
        daemon.start()
        print(f"clamd test daemon: 127.0.0.1:{daemon.port} (INSTREAM wire-protocol, тестовый контур)")
        ensure_security_log_table()
        run_unit_checks(daemon)
        run_icap_checks()
        run_zip_eicar_check(daemon)
        run_enforce_checks()
        run_api_integration(daemon)
    except Exception as exc:  # noqa: BLE001 — harness-сбой фиксируется как FAIL
        failures.append(f"harness :: {type(exc).__name__}: {exc}")
        print(f"[FAIL] harness: {type(exc).__name__}: {exc}")
    finally:
        daemon.stop()
    print("\n" + "=" * 72)
    total = CHECKS["n"]
    print(f"ИТОГО: {total - len(failures)}/{total} PASS, {len(failures)} FAIL")
    for f in failures:
        print(f"  FAIL: {f}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
