#!/usr/bin/env python3
"""clamd INSTREAM test daemon (W17 Block E, R-03-043) — ТЕСТОВЫЙ контур.

ЧЕСТНОЕ ОПИСАНИЕ: это НЕ ClamAV. Мини-демон asyncio-TCP, реализующий тот же
wire-протокол INSTREAM, что и реальный clamd (см. clamd(8), раздел
«Clamd INSTREAM command»), чтобы production-клиент app/services/antivirus.py
можно было верифицировать ПО ПРОВОДНОМУ ПРОТОКОЛУ локально (в песочнице нет
бинарника clamd и он не может быть установлен).

  - клиент: connect → b"zINSTREAM\\0" (или nINSTREAM\\n) → чанки
    [4-byte big-endian length][payload] → zero-length chunk;
  - демон: пересобирает поток, отвечает "stream: OK\\0" (z-вариант) либо
    "stream: Eicar-Test-Virus FOUND\\0", если в потоке найден EICAR-тест-
    сигнал (EICAR-STANDARD-ANTIVIRUS-TEST-FILE) — в сыром виде или внутри
    zip/OOXML-контейнера (сигнатурный поиск по entries, до глубины 3).

Production-конфигурация указывает на РЕАЛЬНЫЙ clamd (MC_ANTIVIRUS_CLAMD_HOST/
PORT); этот демон — только тестовая среда для проверки протокола и вердиктной
логики. Режимы имитации отказа: CLAMD_TEST_DAEMON_FAIL_MODE=timeout (принимает
соединение и молчит — клиент упирается в сокет-таймаут) | error (немедленно
закрывает соединение). Использование:

    /home/z/.venv/bin/python3 tests/clamd_test_daemon.py --port 3310
"""
from __future__ import annotations

import argparse
import asyncio
import io
import os
import struct
import sys
import zipfile

# EICAR-тест-сигнал (стандартный, публичный, безвредный тестовый файл):
# детект по отличительному маркеру внутри строки — устойчив к вариантам
# перевода строки в конце (стандарт допускает trailing LF).
EICAR_MARKER = b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE"
EICAR_SIGNATURE_NAME = "Eicar-Test-Virus"

_FAIL_MODE = os.environ.get("CLAMD_TEST_DAEMON_FAIL_MODE", "").strip().lower()
_ENTRY_CAP = 64 * 1024 * 1024  # guard на размер entry при распаковке


def contains_eicar(content: bytes, depth: int = 0) -> bool:
    """Сигнатурный поиск EICAR: сырой поток + рекурсивно внутри zip-контейнеров
    (реальный clamd сканирует архивы; демон повторяет это поведение до глубины 3)."""
    if EICAR_MARKER in content:
        return True
    if content[:4] == b"PK\x03\x04" and depth < 3:
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    with zf.open(info, "r") as fh:
                        blob = fh.read(_ENTRY_CAP)
                    if contains_eicar(blob, depth + 1):
                        return True
        except Exception:  # noqa: BLE001 — битые архивы не являются угрозой для демона
            return False
    return False


async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        if _FAIL_MODE == "error":
            return  # немедленное закрытие: клиент увидит обрыв (unavailable)
        # команда: zINSTREAM\0 (z-вариант) или nINSTREAM\n (n-вариант)
        first = await reader.read(1)
        if not first:
            return
        if first == b"z":
            await reader.readuntil(b"\0")  # остаток "INSTREAM\0"
            terminator = b"\0"
        elif first == b"n":
            await reader.readuntil(b"\n")
            terminator = b"\n"
        else:
            return  # неизвестная команда — демон закрывает соединение
        if _FAIL_MODE == "timeout":
            await asyncio.sleep(60)  # молчание: клиент упирается в сокет-таймаут
            return
        chunks = bytearray()
        while True:
            header = await reader.readexactly(4)
            (length,) = struct.unpack("!L", header)
            if length == 0:
                break
            chunks.extend(await reader.readexactly(length))
        content = bytes(chunks)
        infected = contains_eicar(content)
        reply = (f"stream: {EICAR_SIGNATURE_NAME} FOUND" if infected else "stream: OK") + \
                ("\0" if terminator == b"\0" else "\n")
        writer.write(reply.encode())
        await writer.drain()
    except (asyncio.IncompleteReadError, ConnectionResetError, OSError):
        pass  # клиент оборвал соединение — протокольный сбой, демону не важен
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except (ConnectionResetError, OSError):
            pass


async def main() -> int:
    parser = argparse.ArgumentParser(description="clamd INSTREAM test daemon (W17 Block E)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=3310)
    args = parser.parse_args()
    server = await asyncio.start_server(handle_client, args.host, args.port)
    print(f"clamd-test-daemon READY on {args.host}:{args.port}"
          + (f" (fail-mode={_FAIL_MODE})" if _FAIL_MODE else ""), flush=True)
    async with server:
        await server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
