#!/usr/bin/env python3
"""W17 email e2e: SMTP-заглушка В ОТДЕЛЬНОМ ПРОЦЕССЕ (aiosmtpd в собственном main-loop).

Причина существования: aiosmtpd Controller стартует свой поток+loop; при создании
внутри asyncio.run() теста он не обслуживает клиентов (приветствие не отдаётся,
клиент падает по таймауту на getreply). Подпроцесс с aiosmtpd на собственном
loop — устойчивый «настоящий сетевой loop» вариант.

Протокол запуска: печатает "READY <port>" в stdout, когда сервер принимает соединения.
Захват сообщений: каждый DATA пишется отдельным .eml в --out-dir.
Опции: --auth user:pass (ESMTP AUTH PLAIN/LOGIN), --reject addr... (550 на RCPT),
       --out-dir, --host 127.0.0.1. Завершение: SIGTERM (graceful stop).
"""
from __future__ import annotations

import argparse
import asyncio
import os
import signal
import socket
import time
import uuid


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--auth", default="")
    ap.add_argument("--reject", nargs="*", default=[])
    ap.add_argument("--out-dir", default="")
    args = ap.parse_args()

    from aiosmtpd.controller import Controller
    from aiosmtpd.smtp import AuthResult

    auth = tuple(args.auth.split(":", 1)) if args.auth else None
    reject = set(args.reject)
    out_dir = args.out_dir

    async def authenticator(server, session, envelope, mechanism, auth_data):
        if auth is None:
            return AuthResult(success=True, handled=True)
        login = getattr(auth_data, "login", None) or getattr(auth_data, "authid", None)
        password = getattr(auth_data, "password", None)
        return AuthResult(success=(login == auth[0] and password == auth[1]), handled=True)

    class _Handler:
        async def handle_RCPT(self, server, session, envelope, address, rcpt_options):
            if address in reject:
                return "550 5.1.1 recipient rejected (w17 test)"
            envelope.rcpt_tos.append(address)
            return "250 OK"

        async def handle_DATA(self, server, session, envelope):
            if out_dir:
                os.makedirs(out_dir, exist_ok=True)
                path = os.path.join(
                    out_dir, f"{time.strftime('%H%M%S')}-{uuid.uuid4().hex[:8]}.eml")
                with open(path, "wb") as fh:
                    fh.write(envelope.content)
            return "250 Message accepted for delivery"

    port = args.port or _free_port()
    controller = Controller(_Handler(), hostname=args.host, port=port,
                            authenticator=authenticator, auth_require_tls=False)
    controller.start()
    # readiness-поллинг: TCP connect должен приниматься сервером
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            with socket.create_connection((args.host, port), timeout=1):
                break
        except OSError:
            time.sleep(0.1)
    else:
        print("ERROR: smtp stub not ready", flush=True)
        controller.stop()
        return 3
    print(f"READY {port}", flush=True)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    stop = asyncio.Event()

    def _sigterm(_sig, _frm):
        loop.call_soon_threadsafe(stop.set)

    signal.signal(signal.SIGTERM, _sigterm)
    signal.signal(signal.SIGINT, _sigterm)
    try:
        loop.run_until_complete(stop.wait())
    finally:
        controller.stop()
        loop.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
