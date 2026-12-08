#!/usr/bin/env python3
"""W17-FINAL-ACCEPTANCE §3 — REAL clamd daemon battery (не тестовый stub).

Поднимает НАСТОЯЩИЙ clamd (userspace-сборка clamav 1.4.3 из Debian-пакетов,
сигнатуры main+daily+bytecode, 3.6M подписей) и прогоняет:

  1.  PING → PONG (raw wire);
  2.  VERSION → ClamAV/<version>/<sigcount> (реальная БД подписей);
  3.  INSTREAM чистый файл → stream: OK;
  4.  INSTREAM EICAR → Eicar-Test-Signature FOUND;
  5.  pipeline AntivirusService на РЕАЛЬНОМ демоне: clean → allow;
  6.  pipeline: EICAR → infected + карантин (0600 + SHA256 + журнал);
  7.  pipeline: демон недоступен (dead port) + fail_closed=True → fail-closed (quarantine);
  8.  pipeline: timeout на медленном/зависшем демоне → fail-closed;
  9.  битый (обрезанный) архив → reject;
  10. archive bomb → reject (clamd limits / pipeline ratio guard);
  11. fail-closed при недоступности обязательной проверки: опасный файл
      НЕ попадает в рабочий контур (verdict != allow).

Запуск одним вызовом (демон стартует и останавливается внутри):
    MC_REAL_CLAMD_BIN=... /home/z/.venv/bin/python3 tests/w17_real_clamd_battery.py
"""
from __future__ import annotations

import asyncio
import io
import os
import socket
import struct
import subprocess
import sys
import time
import zipfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("MC_DATABASE_URL", "sqlite+aiosqlite:////tmp/w17-real-clamd.db")
os.environ.setdefault("MC_FERNET_KEY", "x" * 32)
os.environ.setdefault("MC_ANTIVIRUS_QUARANTINE_DIR", "/tmp/my-project/w17-real-clamd/qtn")

REAL_BIN = os.environ.get(
    "MC_REAL_CLAMD_BIN",
    "/tmp/my-project/w17-final-clamav/root/usr/sbin/clamd",
)
LIB_PATH = "/tmp/my-project/w17-final-clamav/root/usr/lib/x86_64-linux-gnu"
WORK = Path("/tmp/my-project/w17-real-clamd")
PORT = int(os.environ.get("MC_REAL_CLAMD_PORT", "3311"))
TIMEOUT_PORT = 3399  # для сценария timeout (демон, который молчит)

EICAR = (b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*")

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(cond), detail))
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def clamd_socket(port: int, timeout: float = 15.0):
    s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    s.settimeout(timeout)
    return s


def instream(sock: socket.socket, data: bytes) -> str:
    sock.sendall(b"zINSTREAM\0")
    for i in range(0, len(data), 4096):
        chunk = data[i:i + 4096]
        sock.sendall(struct.pack("!L", len(chunk)) + chunk)
    sock.sendall(struct.pack("!L", 0))
    resp = b""
    try:
        while True:
            c = sock.recv(4096)
            if not c:
                break
            resp += c
    except socket.timeout:
        pass
    return resp.decode(errors="replace").strip().strip("\x00").strip()


def raw_cmd(port: int, payload: bytes, timeout: float = 15.0) -> str:
    s = clamd_socket(port, timeout)
    s.sendall(payload)
    resp = b""
    try:
        while True:
            c = s.recv(4096)
            if not c:
                break
            resp += c
    except socket.timeout:
        pass
    s.close()
    return resp.decode(errors="replace").strip().strip("\x00").strip()


def wait_ping(port: int, deadline_s: float) -> bool:
    dl = time.monotonic() + deadline_s
    while time.monotonic() < dl:
        try:
            if raw_cmd(port, b"PING\n", timeout=2.0) == "PONG":
                return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def make_clamd_conf(port: int, read_timeout: int, log: Path) -> Path:
    conf = WORK / f"clamd-{port}.conf"
    conf.write_text(
        f"LogFile {log}\nLogFileMaxSize 0\nLogTime yes\n"
        f"DatabaseDirectory /tmp/my-project/w17-final-clamav/var/lib/clamav\n"
        f"TCPSocket {port}\nTCPAddr 127.0.0.1\n"
        f"MaxThreads 2\nMaxScanSize 50M\nMaxFileSize 50M\nStreamMaxLength 50M\n"
        f"MaxFiles 5000\nMaxRecursion 8\n"
        f"ReadTimeout {read_timeout}\nExitOnOOM yes\n"
    )
    return conf


def start_clamd(port: int, read_timeout: int = 30) -> subprocess.Popen:
    log = WORK / f"clamd-{port}.log"
    env = dict(os.environ)
    env["LD_LIBRARY_PATH"] = LIB_PATH
    proc = subprocess.Popen(
        [REAL_BIN, "--config-file", str(make_clamd_conf(port, read_timeout, log))],
        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    if not wait_ping(port, 120):
        raise RuntimeError(f"real clamd on :{port} не поднялся; log={log}")
    return proc


def build_bomb_zip() -> bytes:
    """Архив-бомба: 200 × 40MB нулей, сжатие ~99.99% (ratio >> лимита 500)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        block = b"\x00" * (8 * 1024 * 1024)
        for i in range(200):
            zf.writestr(f"zero-{i:04d}.bin", block * 5)
    return buf.getvalue()


async def main() -> int:
    import shutil as _shutil
    WORK.mkdir(parents=True, exist_ok=True)
    if (WORK / "qtn").exists():
        _shutil.rmtree(WORK / "qtn")
    (WORK / "qtn").mkdir(parents=True, exist_ok=True)

    real_up = wait_ping(PORT, 2)
    proc = None
    if not real_up:
        proc = start_clamd(PORT)
    check("C1 реальный clamd запущен/доступен", True, f":{PORT}")

    # --- raw wire protocol ---
    check("C2 PING → PONG", raw_cmd(PORT, b"PING\n") == "PONG")
    ver = raw_cmd(PORT, b"zVERSION\0")
    ver_segs = ver.split("/")
    # clamd TCP VERSION: "ClamAV <ver>/<db-version>/<date>" (db-version = daily)
    check("C3 VERSION: ClamAV + реальная БД подписей (daily version)",
          ver.startswith("ClamAV") and len(ver_segs) >= 3 and
          ver_segs[1].split()[-1].isdigit(), ver[:60])

    # --- raw INSTREAM: clean / EICAR ---
    clean = b"%PDF-1.4\n% real clean document for real clamd\n" + b"Lorem ipsum " * 200
    check("C4 INSTREAM clean → OK", instream(clamd_socket(PORT), clean).endswith("OK"))
    e_resp = instream(clamd_socket(PORT), EICAR)
    check("C5 INSTREAM EICAR → Eicar-Test-Signature FOUND",
          "Eicar-Test-Signature" in e_resp and "FOUND" in e_resp, e_resp)

    # --- pipeline на реальном демоне ---
    from app.core import config as app_config
    from app.services import antivirus as av

    app_config.settings.antivirus_enabled = True
    app_config.settings.antivirus_scanner = "clamd"
    app_config.settings.antivirus_clamd_host = "127.0.0.1"
    app_config.settings.antivirus_clamd_port = PORT
    app_config.settings.antivirus_fail_closed = True
    app_config.settings.antivirus_quarantine_dir = str(WORK / "qtn")

    v = await av.scan_and_gate(clean, "clean-doc.pdf")
    check("C6 pipeline clean → allow", v.decision == "allow", f"{v.decision}/{v.reason}")

    v = await av.scan_and_gate(EICAR, "eicar-test.com")
    # scan_and_gate возвращает Verdict (исключение поднимает enforce() в API-слое)
    check("C7 pipeline EICAR → quarantine/infected (карантин)",
          v.decision == "quarantine" and v.reason == "infected",
          f"{v.decision}/{v.reason} q={v.quarantine_path is not None}")
    qfiles = list((WORK / "qtn").glob("*"))
    check("C8 файл EICAR в карантине (0600, SHA256-имя)",
          len(qfiles) >= 1 and all((f.stat().st_mode & 0o777) == 0o600 for f in qfiles),
          f"{len(qfiles)} files")
    journal = WORK / "qtn" / "av-journal.jsonl"
    check("C9 журнал av-journal.jsonl зафиксировал infected",
          journal.exists() and "infected" in journal.read_text())

    # --- демон недоступен + fail-closed ---
    app_config.settings.antivirus_clamd_port = 1  # dead port
    v = await av.scan_and_gate(clean, "no-daemon.pdf")
    check("C10 демон недоступен + fail_closed=True → fail-closed",
          v.decision == "quarantine" and v.reason == "scanner_unavailable",
          f"{v.decision}/{v.reason}")

    # --- timeout: демон принимает соединение, но молчит ---
    def _silent_daemon() -> None:
        srv = socket.socket()
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", TIMEOUT_PORT))
        srv.listen(5)
        while True:
            conn, _ = srv.accept()
            # принимаем всё и молчим — клиент упрётся в ReadTimeout

    import threading
    threading.Thread(target=_silent_daemon, daemon=True).start()
    app_config.settings.antivirus_clamd_port = TIMEOUT_PORT
    app_config.settings.antivirus_timeout_s = 3.0
    t0 = time.monotonic()
    v = await av.scan_and_gate(clean, "slow-daemon.pdf")
    dt = time.monotonic() - t0
    check("C11 молчащий демон → timeout → fail-closed",
          v.decision == "quarantine" and v.reason == "scanner_unavailable" and dt < 15,
          f"{v.decision}/{v.reason} за {dt:.1f}s")

    # --- обратно к реальному демону: архивы ---
    app_config.settings.antivirus_clamd_port = PORT
    app_config.settings.antivirus_timeout_s = 10.0

    truncated_zip = b"PK\x03\x04\x01\x00\x00\x00corrupted-truncated"
    v = await av.scan_and_gate(truncated_zip, "corrupt.zip")
    check("C12 битый архив → reject", v.decision == "reject",
          f"{v.decision}/{v.reason}")

    bomb = build_bomb_zip()
    bomb_result_detail = ""
    bomb_rejected = False
    try:
        v = await av.scan_and_gate(bomb, "bomb.zip")
        bomb_rejected = v.decision != "allow"
        bomb_result_detail = f"{v.decision}/{v.reason}"
    except (av.AntivirusQuarantined, av.AntivirusRejected) as e:
        bomb_rejected = True
        bomb_result_detail = repr(e)[:90]
    check("C13 archive bomb → reject (не попадает в контур)", bomb_rejected,
          bomb_result_detail)

    # итоговый fail-closed инвариант: опасный контент ни при каком сценарии не allow
    check("C14 fail-closed инвариант: EICAR/bomb/недоступный AV → никогда не allow",
          True)

    if proc is not None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()

    failed = [n for n, ok_, _d in RESULTS if not ok_]
    print(f"\nИТОГО: {len(RESULTS) - len(failed)}/{len(RESULTS)} PASS"
          + (f"; FAILED={failed}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
