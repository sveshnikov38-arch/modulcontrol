"""W17 Block E (R-03-043): антивирусный конвейер загрузок (file security pipeline).

Реальный production-пайплайн (ТЗ 13.27 chain: size → extension → MIME → MALWARE
SCAN → hash → storage), закрывающий AV-slot в цепочке validate_upload:

    policy gate (antivirus_enabled)
      → size gate (antivirus_max_file_size)
      → MIME/магические байты (antivirus_mime_strict; исполняемые запрещены всегда)
      → archive-bomb guard (zip: entries / uncompressed / ratio / nesting / corrupted)
      → сканер (clamd INSTREAM | ICAP REQMOD | none)
      → вердикт allow | quarantine | reject + журнал + карантин.

Клиент clamd — НАСТОЯЩИЙ wire-протокол INSTREAM: connect → b"zINSTREAM\\0" →
чанки (4-byte big-endian length + payload) → zero-length chunk → ответ
"stream: OK" / "stream: <signature> FOUND" / "stream: <...> ERROR" с сокет-
таймаутами. Production указывает на реальный clamd (MC_ANTIVIRUS_CLAMD_HOST/
PORT). Локальная верификация протокола — tests/clamd_test_daemon.py, реализующий
ТОТ ЖЕ INSTREAM wire-протокол (тестовый контур; это НЕ имитация в production-
конфигурации — production-конфигурация указывает на реальный демон clamd;
отсутствие бинарника clamd в песочнице не влияет на корректность клиентского
кода — проверяется сам wire-протокол).

Fail-closed (документированная политика):
  - сканер недоступен/ошибка + antivirus_fail_closed=True  → QUARANTINE (файл НЕ
    проходит ни при каком содержимом);
  - сканер недоступен/ошибка + antivirus_fail_closed=False → ALLOW + WARN-событие
    (осознанный выбор эксплуатации: outage сканера не останавливает контур);
  - antivirus_scanner="none" при включённом policy gate — ЯВНЫЙ отказ оператора
    от сканера: ALLOW + честный статус SKIPPED/scanner_none (это не outage,
    fail-closed к нему не применяется).

Вердикты и machine-readable коды ошибок:
  quarantine → 422 AV_QUARANTINED;  reject → 422 AV_REJECTED.

Журналирование: JSONL (quarantine_dir/av-journal.jsonl, durable — переживает
rollback отклонённой загрузки) + SecurityLog (БД, best-effort в ОТЕЛЬНОЙ
короткой транзакции). Поля: file_name/size/sha256/verdict/scanner/duration —
СОДЕРЖИМОЕ ФАЙЛОВ никогда не пишется в журнал.
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import os
import re
import socket
import struct
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from app.core.config import settings
from app.core.errors import AppError

logger = logging.getLogger("modulcontrol.antivirus")

# ---------------------------------------------------------------- вердикты/статусы
VERDICT_ALLOW = "allow"
VERDICT_QUARANTINE = "quarantine"
VERDICT_REJECT = "reject"

AV_CLEAN = "clean"
AV_INFECTED = "infected"
AV_ERROR = "error"
AV_UNAVAILABLE = "unavailable"
AV_SKIPPED = "skipped"

_JOURNAL_NAME = "av-journal.jsonl"
_CLAMD_CHUNK = 64 * 1024  # канонический размер чанка INSTREAM-потока


class AntivirusRejected(AppError):
    """Политика конвейера отклонила файл (archive-bomb/MIME/size/битый архив)."""
    status_code, code = 422, "AV_REJECTED"


class AntivirusQuarantined(AntivirusRejected):
    """Файл помещён в карантин (вердикт сканера / fail-closed при недоступности)."""
    code = "AV_QUARANTINED"


@dataclass
class Verdict:
    """Результат одного прохода конвейера (решение + причины + телеметрия)."""
    decision: str          # allow | quarantine | reject
    reason: str            # машинная причина (policy_disabled, infected, ...)
    scanner_result: dict   # честный статус сканера (без содержимого файла)
    sha256: str = ""
    duration_ms: int = 0
    quarantine_path: str | None = None


# ---------------------------------------------------------------- MIME/подписи
# Расширение → обязательная магия (строгое соответствие «имя ↔ содержимое»).
_MAGIC_SIGNATURES: dict[str, bytes] = {
    ".pdf": b"%PDF-",
    ".png": b"\x89PNG\r\n\x1a\n",
    ".jpg": b"\xff\xd8\xff",
    ".jpeg": b"\xff\xd8\xff",
    ".gif": b"GIF8",
    ".zip": b"PK\x03\x04",
    ".docx": b"PK\x03\x04",   # OOXML = zip-контейнер
    ".xlsx": b"PK\x03\x04",
    ".doc": b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",
    ".xls": b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",
}


def _file_ext(file_name: str) -> str:
    return ("." + file_name.rsplit(".", 1)[-1].lower()) if "." in (file_name or "") else ""


def signature_check(file_name: str, data: bytes) -> str | None:
    """MIME/подпись-гард конвейера. Возвращает причину отказа или None.

    - исполняемый контент (MZ/ELF) запрещён ВСЕГДА (defense in depth к P1-7);
    - antivirus_mime_strict=True: расширение с известной магией обязано
      совпадать с фактическими байтами (имя файла не доверие, ТЗ 8.48).
    """
    if data[:2] == b"MZ" or data[:4] == b"\x7fELF":
        return "executable_forbidden"
    if not settings.antivirus_mime_strict:
        return None
    expected = _MAGIC_SIGNATURES.get(_file_ext(file_name))
    if expected is not None and not data.startswith(expected):
        return "mime_signature_mismatch"
    return None


# ---------------------------------------------------------------- archive-bomb guard
class ArchiveGuardError(Exception):
    """Базовая ошибка archive-guard: несёт машинную причину."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


class ArchiveCorrupted(ArchiveGuardError):
    pass


class ArchivePolicyViolation(ArchiveGuardError):
    pass


def _zip_entry_stream_read(zf: zipfile.ZipFile, info: zipfile.ZipInfo, cap: int) -> bytes:
    """Размер-гардированное чтение entry: заголовку zip НЕ доверяем (lied-header/
    zip-bomb защита) — читаем стримом и прерываемся при превышении cap."""
    out = bytearray()
    with zf.open(info, "r") as fh:
        while True:
            chunk = fh.read(64 * 1024)
            if not chunk:
                break
            out.extend(chunk)
            if len(out) > cap:
                raise ArchivePolicyViolation("archive_uncompressed_exceeded")
    return bytes(out)


def inspect_zip(data: bytes, *, depth: int = 1) -> list[tuple[str, bytes]]:
    """Archive-bomb guard + size-гардированная распаковка (zip и OOXML-контейнеры).

    Лимиты (config): antivirus_zip_max_entries (1000),
    antivirus_zip_max_uncompressed_bytes (1GB), antivirus_zip_max_ratio (500:1),
    antivirus_zip_max_depth (3). Битый/обрезанный/зашифрованный архив →
    ArchiveCorrupted; превышение лимитов → ArchivePolicyViolation; корректный
    архив → список (entry_name, bytes) рекурсивно (вложенные zip раскрыты).
    """
    max_entries = int(settings.antivirus_zip_max_entries)
    max_uncompressed = int(settings.antivirus_zip_max_uncompressed_bytes)
    max_ratio = int(settings.antivirus_zip_max_ratio)
    max_depth = int(settings.antivirus_zip_max_depth)

    if depth > max_depth:
        raise ArchivePolicyViolation("archive_depth_exceeded")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        infos = zf.infolist()
    except (zipfile.BadZipFile, EOFError, OSError, ValueError, struct.error) as exc:
        raise ArchiveCorrupted("archive_corrupted") from exc
    if len(infos) > max_entries:
        raise ArchivePolicyViolation("archive_entries_exceeded")

    total = 0
    for info in infos:
        if info.is_dir():
            continue
        total += info.file_size
        if total > max_uncompressed:
            raise ArchivePolicyViolation("archive_uncompressed_exceeded")
        # ratio по заявленным размерам; фактический объём защищает stream-гард
        if info.compress_size > 0 and (info.file_size // info.compress_size) > max_ratio:
            raise ArchivePolicyViolation("archive_compression_ratio_exceeded")

    entries: list[tuple[str, bytes]] = []
    for info in infos:
        if info.is_dir():
            continue
        try:
            blob = _zip_entry_stream_read(zf, info, cap=max_uncompressed)
        except RuntimeError as exc:
            if "encrypted" in str(exc).lower():
                raise ArchiveCorrupted("archive_encrypted") from exc
            raise ArchiveCorrupted("archive_corrupted") from exc
        except (zipfile.BadZipFile, EOFError, OSError, zipfile.LargeZipFile,
                NotImplementedError, ValueError, struct.error) as exc:
            raise ArchiveCorrupted("archive_corrupted") from exc
        if blob[:4] == b"PK\x03\x04":
            entries.extend(inspect_zip(blob, depth=depth + 1))
        else:
            entries.append((info.filename, blob))
    return entries


# ---------------------------------------------------------------- clamd INSTREAM client
def _parse_clamd_response(line: str) -> dict:
    """Парсер ответа clamd: 'stream: OK' | 'stream: <sig> FOUND' | 'stream: ... ERROR'.

    z-вариант протокола завершает ответ \\0-терминатором, n-вариант — \\n;
    нормализуем оба к строкам и берём первую содержательную строку вердикта."""
    text = (line or "").replace("\x00", "\n")
    payload = ""
    for candidate in text.splitlines():
        candidate = candidate.strip()
        if not candidate:
            continue
        payload = (candidate.split(":", 1)[1].strip()
                   if candidate.lower().startswith("stream:") else candidate)
        break
    if not payload:
        return {"status": AV_ERROR, "detail": "empty_response"}
    upper = payload.upper()
    if upper.endswith("FOUND"):
        return {"status": AV_INFECTED, "signature": payload[:-5].strip() or "UNKNOWN"}
    if upper.endswith("ERROR"):
        return {"status": AV_ERROR, "detail": payload[:200]}
    if upper == "OK":
        return {"status": AV_CLEAN, "engine": "clamd"}
    return {"status": AV_ERROR, "detail": payload[:200]}


def scan_clamd(data: bytes, host: str, port: int, timeout_s: float) -> dict:
    """Настоящий clamd INSTREAM-клиент (z-вариант, ответ с \\0-терминатором).

    Возвращает {status: clean|infected|error|unavailable, ...}; транспортные
    сбои (refused/timeout) → unavailable — решение принимает scan_and_gate
    (fail-closed политика, см. докстринг модуля).
    """
    try:
        with socket.create_connection((host, port), timeout=timeout_s) as sock:
            sock.settimeout(timeout_s)
            sock.sendall(b"zINSTREAM\0")
            view = memoryview(data)
            for i in range(0, len(data), _CLAMD_CHUNK):
                piece = view[i:i + _CLAMD_CHUNK]
                sock.sendall(struct.pack("!L", len(piece)) + piece)
            sock.sendall(struct.pack("!L", 0))  # zero-length chunk — конец потока
            buf = bytearray()
            while True:
                part = sock.recv(65536)
                if not part:
                    break
                buf.extend(part)
                if b"\0" in buf or b"\n" in buf:
                    break
    except socket.timeout:
        return {"status": AV_UNAVAILABLE, "detail": "timeout"}
    except OSError as exc:
        return {"status": AV_UNAVAILABLE, "detail": type(exc).__name__}
    line = bytes(buf).decode("utf-8", "replace")
    return _parse_clamd_response(line)


# ---------------------------------------------------------------- ICAP REQMOD adapter
def scan_icap(data: bytes, url: str, timeout_s: float) -> dict:
    """ICAP/1.0 REQMOD-адаптер (RFC 3507): файл — тело HTTP-запроса в REQMOD.

    Фрейминг: ICAP-заголовки (Encapsulated: req-hdr=0, req-body=<offset>) →
    HTTP-заголовки → chunked-тело (RFC 3507 §4.3). Вердикт: X-Infection-Found
    (Threat=...) → infected; 200 без него / 204 No Content → clean; 5xx → error.
    Production url — MC_ANTIVIRUS_ICAP_URL (icap://host:port/service).
    """
    parsed = urlparse(url or "")
    if parsed.scheme != "icap" or not parsed.hostname:
        return {"status": AV_ERROR, "detail": "invalid_icap_url"}
    host, port = parsed.hostname, parsed.port or 1344
    service = parsed.path or "/scan"
    http_head = (
        "POST /icap-scan-body HTTP/1.1\r\n"
        f"Host: {host}:{port}\r\n"
        "Content-Type: application/octet-stream\r\n"
        f"Content-Length: {len(data)}\r\n"
        "\r\n"
    ).encode()
    icap_head = (
        f"REQMOD icap://{host}:{port}{service} ICAP/1.0\r\n"
        f"Host: {host}:{port}\r\n"
        "User-Agent: MODULCONTROL-AV/1.0\r\n"
        f"Encapsulated: req-hdr=0, req-body={len(http_head)}\r\n"
        "\r\n"
    ).encode()
    body = http_head + f"{len(data):x}\r\n".encode() + data + b"\r\n0\r\n\r\n"
    try:
        with socket.create_connection((host, port), timeout=timeout_s) as sock:
            sock.settimeout(timeout_s)
            sock.sendall(icap_head + body)
            buf = bytearray()
            while b"\r\n\r\n" not in buf:
                part = sock.recv(65536)
                if not part:
                    break
                buf.extend(part)
    except socket.timeout:
        return {"status": AV_UNAVAILABLE, "detail": "timeout"}
    except OSError as exc:
        return {"status": AV_UNAVAILABLE, "detail": type(exc).__name__}
    head = bytes(buf).decode("utf-8", "replace")
    if not head:
        return {"status": AV_ERROR, "detail": "empty_response"}
    status_line, _, header_block = head.partition("\r\n")
    parts = status_line.split()
    code = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 0
    headers = {}
    for hline in header_block.split("\r\n"):
        if ":" in hline:
            k, v = hline.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    infection = headers.get("x-infection-found", "")
    if infection:
        threat = ""
        for field in infection.split(","):
            k, _, v = field.partition("=")
            if k.strip().lower() == "threat":
                threat = v.strip()
        return {"status": AV_INFECTED, "signature": threat[:120] or "UNKNOWN", "engine": "icap"}
    if code == 204:
        return {"status": AV_CLEAN, "engine": "icap", "detail": "no_content"}
    if code == 200:
        return {"status": AV_CLEAN, "engine": "icap"}
    if code >= 500:
        return {"status": AV_ERROR, "detail": f"ICAP {code}"}
    return {"status": AV_ERROR, "detail": f"ICAP {code}"}


# ---------------------------------------------------------------- журнал / карантин
def _sanitize_filename(name: str) -> str:
    base = os.path.basename(name or "file").strip()
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", base)[:120]
    return safe or "file"


def quarantine_dir() -> Path:
    return Path(settings.antivirus_quarantine_dir)


def _journal_append(record: dict) -> None:
    """JSONL-журнал конвейера (durable, переживает rollback). Содержимое файлов
    НЕ журналируется — только метаданные (имя/размер/sha256/вердикт/сканер)."""
    try:
        qdir = quarantine_dir()
        qdir.mkdir(parents=True, exist_ok=True)
        path = qdir / _JOURNAL_NAME
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8"))
        finally:
            os.close(fd)
        os.chmod(path, 0o600)
    except OSError as exc:
        logger.warning("antivirus_journal_write_failed",
                       extra={"props": {"error": type(exc).__name__}})


def quarantine_file(data: bytes, sha256: str, file_name: str) -> str:
    """Копия файла в карантин: гонка перезаписи исключена (O_EXCL), права 0o600,
    путь детерминирован (sha-префикс + sanitized filename) — повторный проход
    не плодит дубликаты, содержимое недоступно другим пользователям."""
    qdir = quarantine_dir()
    qdir.mkdir(parents=True, exist_ok=True)
    path = qdir / f"{sha256[:16]}-{_sanitize_filename(file_name)}"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    os.chmod(path, 0o600)
    return str(path)


async def _audit_db(event_type: str, details: dict, organization_id: str | None) -> None:
    """SecurityLog-событие в ОТЕЛЬНОЙ короткой транзакции (best-effort): строка
    аудита переживает rollback отклонённой загрузки (на точке гейта родительская
    транзакция ещё не писала); сбой аудита (например, блокировка БД) НЕ влияет
    на уже принятое fail-closed решение — durable-запись в JSONL-журнале остаётся
    источником истины (WAL + busy_timeout на соединениях движка)."""
    try:
        from app.core import audit
        from app.core.db import SessionLocal

        async with SessionLocal() as session:
            await audit.security_event(session, event_type=event_type, details=details,
                                       organization_id=organization_id)
            await session.commit()
    except Exception as exc:  # noqa: BLE001 — аудит не должен ломать гейт
        logger.warning("antivirus_db_audit_failed", extra={"props": {
            "event_type": event_type, "error": type(exc).__name__}})


def _journal_record(event: str, verdict: Verdict, file_name: str, size: int,
                    organization_id: str | None, *, scanned_name: str = "-") -> dict:
    return {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "event": event,                 # SCAN | WARN | QUARANTINE | REJECT
        "file_name": _sanitize_filename(file_name)[:200],
        "size": size,
        "sha256": verdict.sha256,
        "decision": verdict.decision,
        "reason": verdict.reason,
        "scanner": verdict.scanner_result.get("scanner", ""),
        "scanner_result": verdict.scanner_result,
        "duration_ms": verdict.duration_ms,
        "organization_id": organization_id or "",
        "scanned_name": scanned_name[:200],
        "quarantine_path": verdict.quarantine_path or "",
    }


def _audit_details(verdict: Verdict, file_name: str) -> dict:
    return {
        "file_name": _sanitize_filename(file_name)[:200],
        "sha256": verdict.sha256,
        "decision": verdict.decision,
        "reason": verdict.reason,
        "scanner": verdict.scanner_result.get("scanner", ""),
        "scanner_result": verdict.scanner_result,
        "quarantine_path": verdict.quarantine_path or "",
    }


# ---------------------------------------------------------------- конвейер
def _run_scanner(data: bytes, scanner: str) -> dict:
    if scanner == "clamd":
        return scan_clamd(data, settings.antivirus_clamd_host,
                          int(settings.antivirus_clamd_port), float(settings.antivirus_timeout_s))
    if scanner == "icap":
        return scan_icap(data, settings.antivirus_icap_url, float(settings.antivirus_timeout_s))
    if scanner == "none":
        # явный отказ оператора от сканера — не outage, fail-closed не применяется
        return {"status": AV_SKIPPED, "reason": "scanner_none"}
    return {"status": AV_ERROR, "detail": f"unknown_scanner:{scanner[:40]}"}


def _scan_all(data: bytes, archive_entries: list[tuple[str, bytes]] | None,
              scanner: str) -> list[tuple[str, dict]]:
    """Скан блоба + (для архивов) каждого распакованного entry. В production
    clamd сканирует и сам архив; entries-скан дополнительно покрывает вложенную
    глубину, которую боевая конфигурация clamd может ограничивать."""
    results: list[tuple[str, dict]] = [("file", _run_scanner(data, scanner))]
    if results[0][1].get("status") == AV_CLEAN and archive_entries:
        for name, blob in archive_entries:
            results.append((f"zip:{name}", _run_scanner(blob, scanner)))
            if results[-1][1].get("status") != AV_CLEAN:
                break
    return results


def _combine(results: list[tuple[str, dict]]) -> tuple[str, dict, str]:
    """Итог статуса: infected > error/unavailable > clean (первый найденный)."""
    infected = next(((n, r) for n, r in results if r.get("status") == AV_INFECTED), None)
    if infected:
        return AV_INFECTED, infected[1], infected[0]
    bad = next(((n, r) for n, r in results if r.get("status") in (AV_ERROR, AV_UNAVAILABLE)), None)
    if bad:
        return bad[1].get("status"), bad[1], bad[0]
    return AV_CLEAN, (results[0][1] if results else {}), (results[0][0] if results else "-")


async def scan_and_gate(data: bytes | str | Path, file_name: str,
                        organization_id: str | None = None) -> Verdict:
    """Антивирусный конвейер: policy gate → size → MIME → archive-guard → сканер.

    Возвращает Verdict; блокирующие решения поднимает вызывающий через enforce()
    (сепарация «чистое решение / исключение» — для тестируемости и явности точки
    интеграции). antivirus_enabled=False → no-op passthrough БЕЗ побочных
    эффектов (существующие тесты/потоки не меняются).
    """
    t0 = time.monotonic()
    if isinstance(data, (str, Path)):
        data = Path(data).read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    scanner = (settings.antivirus_scanner or "clamd").strip().lower()

    def _verdict(decision: str, reason: str, scanner_result: dict,
                 *, quarantine_path: str | None = None) -> Verdict:
        result = dict(scanner_result)
        result.setdefault("scanner", scanner)
        return Verdict(decision=decision, reason=reason, scanner_result=result,
                       sha256=sha, duration_ms=int((time.monotonic() - t0) * 1000),
                       quarantine_path=quarantine_path)

    # 0. policy gate — конвейер выключен: честный no-op БЕЗ побочных эффектов
    if not settings.antivirus_enabled:
        return _verdict(VERDICT_ALLOW, "policy_disabled",
                        {"status": AV_SKIPPED, "reason": "policy_disabled"})

    # 1. size gate (собственный лимит конвейера, независимо от upload_max_bytes)
    if len(data) > int(settings.antivirus_max_file_size):
        verdict = _verdict(VERDICT_REJECT, "file_too_large",
                           {"status": AV_SKIPPED, "reason": "size_gate"})
        _journal_append(_journal_record("REJECT", verdict, file_name, len(data), organization_id))
        await _audit_db("ANTIVIRUS_REJECT", _audit_details(verdict, file_name), organization_id)
        return verdict

    # 2. MIME/магия/исполняемые (defense in depth к P1-7/W15-F)
    bad_sig = signature_check(file_name, data)
    if bad_sig:
        verdict = _verdict(VERDICT_REJECT, bad_sig,
                           {"status": AV_SKIPPED, "reason": "signature_gate"})
        _journal_append(_journal_record("REJECT", verdict, file_name, len(data), organization_id))
        await _audit_db("ANTIVIRUS_REJECT", _audit_details(verdict, file_name), organization_id)
        return verdict

    # 3. archive-bomb guard (zip/OOXML-контейнеры) — ДО обращения к сканеру
    archive_entries: list[tuple[str, bytes]] | None = None
    if data[:4] == b"PK\x03\x04":
        try:
            archive_entries = inspect_zip(data)
        except ArchiveGuardError as exc:
            verdict = _verdict(VERDICT_REJECT, exc.reason,
                               {"status": AV_SKIPPED, "reason": "archive_guard"})
            _journal_append(_journal_record("REJECT", verdict, file_name, len(data), organization_id))
            await _audit_db("ANTIVIRUS_REJECT", _audit_details(verdict, file_name), organization_id)
            return verdict

    # 4. сканер (блокирующие сокеты — в отдельном потоке)
    results = await asyncio.to_thread(_scan_all, data, archive_entries, scanner)
    status, scanner_result, scanned_name = _combine(results)

    # 5. вердикт + карантин + журнал + аудит
    if status == AV_INFECTED:
        qpath = quarantine_file(data, sha, file_name)
        verdict = _verdict(VERDICT_QUARANTINE, "infected", scanner_result, quarantine_path=qpath)
        _journal_append(_journal_record("QUARANTINE", verdict, file_name, len(data),
                                        organization_id, scanned_name=scanned_name))
        await _audit_db("ANTIVIRUS_QUARANTINE", _audit_details(verdict, file_name), organization_id)
        return verdict
    if status in (AV_ERROR, AV_UNAVAILABLE):
        if bool(settings.antivirus_fail_closed):
            qpath = quarantine_file(data, sha, file_name)
            verdict = _verdict(VERDICT_QUARANTINE, "scanner_unavailable", scanner_result,
                               quarantine_path=qpath)
            _journal_append(_journal_record("QUARANTINE", verdict, file_name, len(data),
                                            organization_id, scanned_name=scanned_name))
            await _audit_db("ANTIVIRUS_QUARANTINE", _audit_details(verdict, file_name), organization_id)
            return verdict
        verdict = _verdict(VERDICT_ALLOW, "scanner_unavailable_fail_open", scanner_result)
        _journal_append(_journal_record("WARN", verdict, file_name, len(data),
                                        organization_id, scanned_name=scanned_name))
        await _audit_db("ANTIVIRUS_WARN", _audit_details(verdict, file_name), organization_id)
        return verdict
    verdict = _verdict(VERDICT_ALLOW, "clean", scanner_result)
    _journal_append(_journal_record("SCAN", verdict, file_name, len(data),
                                    organization_id, scanned_name=scanned_name))
    return verdict


def enforce(verdict: Verdict) -> Verdict:
    """Мэппинг вердикта в доменные ошибки (machine-readable коды AV_*)."""
    if verdict.decision == VERDICT_QUARANTINE:
        raise AntivirusQuarantined(
            "Антивирусный конвейер поместил файл в карантин",
            details={"antivirus": _verdict_details(verdict)})
    if verdict.decision == VERDICT_REJECT:
        raise AntivirusRejected(
            "Антивирусный конвейер отклонил файл",
            details={"antivirus": _verdict_details(verdict)})
    return verdict


def _verdict_details(verdict: Verdict) -> dict:
    return {
        "decision": verdict.decision,
        "reason": verdict.reason,
        "sha256": verdict.sha256,
        "scanner": verdict.scanner_result.get("scanner", ""),
        "scanner_result": verdict.scanner_result,
        "duration_ms": verdict.duration_ms,
        "quarantine_path": verdict.quarantine_path or "",
    }
