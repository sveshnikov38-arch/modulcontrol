#!/usr/bin/env python3
"""W17 infrastructure tests: Redis adapter (fakeredis + in-memory fallback + breaker).

Запуск (single call): /home/z/.venv/bin/python3 tests/w17_redis_adapter.py
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("MC_DATABASE_URL", "sqlite+aiosqlite:////tmp/w17-redis-test.db")
os.environ.setdefault("MC_FERNET_KEY", "x" * 32)

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(cond), detail))
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


async def main() -> int:
    # 1) in-memory fallback: пустой URL
    from app.core.redis_client import InMemoryBackend, RedisAdapter

    r = RedisAdapter("", breaker_threshold=3, breaker_reset_s=0.5)
    check("M1 empty url → memory backend", r.backend == "memory", r.backend)
    await r.set("k1", "v1", ttl=60)
    check("M2 set/get", (await r.get("k1")) == "v1")
    check("M3 ttl>0", (await r.ttl("k1")) > 0)
    check("M4 incr", (await r.incr("c1")) == 1 and (await r.incr("c1")) == 2)
    check("M5 exists/delete", (await r.exists("k1")) == 1 and (await r.delete("k1")) == 1)
    await r.set("exp", "x", ttl=1)
    await asyncio.sleep(1.05)
    check("M6 ttl expiry", (await r.get("exp")) is None)
    await r.set_json("j", {"a": 1, "b": "два"})
    check("M7 json roundtrip", (await r.get_json("j")) == {"a": 1, "b": "два"})

    # 2) fakeredis как реальный redis-совместимый backend (тест-среда)
    try:
        import fakeredis.aioredis  # type: ignore

        fr = fakeredis.aioredis.FakeRedis(decode_responses=True)
        check("F1 fakeredis ping", bool(await fr.ping()))
        await fr.set("fk", "fv", ex=30)
        check("F2 fakeredis set/get", (await fr.get("fk")) == "fv")
        check("F3 fakeredis ttl", 0 < (await fr.ttl("fk")) <= 30)
        check("F4 fakeredis incr", (await fr.incr("fc")) == 1)
        await fr.delete("fk")
        check("F5 fakeredis delete", (await fr.exists("fk")) == 0)
    except ImportError:
        check("F1 fakeredis available", False, "fakeredis не установлен")

    # 3) breaker: dead-port redis → N сбоев → OPEN → fallback memory
    r2 = RedisAdapter("redis://127.0.0.1:1/0", retry_attempts=1, retry_backoff_s=0.01,
                      breaker_threshold=3, breaker_reset_s=0.5)
    v = await r2.get("k")
    check("B1 dead redis → memory fallback value", v is None)
    await r2.set("k", "mem-value", ttl=30)
    check("B2 fallback write/read", (await r2.get("k")) == "mem-value")
    for _ in range(3):
        try:
            await r2._exec("ping")
        except Exception:
            pass
    # _exec с breaker open идёт в memory без сети
    state_before = r2.breaker_state
    t0 = asyncio.get_event_loop().time()
    await r2.get("k")
    dt = asyncio.get_event_loop().time() - t0
    check("B3 breaker opens after threshold", r2.breaker_state in ("open", "half-open"),
          f"before={state_before} after={r2.breaker_state}")
    check("B4 open breaker → мгновенный memory (без сети)", dt < 0.2, f"{dt:.3f}s")
    await asyncio.sleep(0.6)
    check("B5 half-open после reset_s", r2.breaker_state == "half-open", r2.breaker_state)

    # 4) RedisClient через get_redis() singlton с settings.redis_url=""
    from app.core.config import settings

    check("S1 settings.redis_url default empty", settings.redis_url == "")
    from app.core.redis_client import get_redis

    r3 = get_redis()
    await r3.set("singleton", "ok", ttl=10)
    check("S2 get_redis() работает", (await r3.get("singleton")) == "ok")

    # 5) W17-FINAL-ACCEPTANCE §2: РЕАЛЬНЫЙ redis-server (userspace build 7.4.2),
    #    не fakeredis. Полный цикл: старт → PING/SET/GET/EXPIRE → отказ →
    #    breaker+memory-fallback → восстановление → повторное соединение.
    real_bin = os.environ.get("MC_REAL_REDIS_BIN", "")
    REAL_REDIS_LEFT_RUNNING = False
    if real_bin and os.path.exists(real_bin):
        import shutil as _sh
        import subprocess as _sp

        cli_bin = os.path.join(os.path.dirname(real_bin), "redis-cli")
        if not os.path.exists(cli_bin):
            cli_bin = _sh.which("redis-cli") or ""
        port = int(os.environ.get("MC_REAL_REDIS_PORT", "3079"))
        url = f"redis://127.0.0.1:{port}/0"

        def _server_up() -> bool:
            if not cli_bin:
                return False
            try:
                out = _sp.run([cli_bin, "-p", str(port), "ping"], capture_output=True,
                              text=True, timeout=3)
                return out.returncode == 0 and "PONG" in out.stdout
            except Exception:
                return False

        proc = None
        started_here = False
        if not _server_up():
            proc = _sp.Popen(
                [real_bin, "--port", str(port), "--save", "", "--appendonly", "no",
                 "--daemonize", "no", "--logfile", "/tmp/w17-real-redis.log"],
                stdout=_sp.DEVNULL, stderr=_sp.DEVNULL,
            )
            started_here = True
            for _ in range(50):
                if _server_up():
                    break
                await asyncio.sleep(0.2)
        check("R1 реальный redis-server запущен/доступен (PING PONG)", _server_up(),
              f"bin={real_bin} port={port}")
        if cli_bin:
            ping_out = _sp.run([cli_bin, "-p", str(port), "ping"], capture_output=True,
                               text=True, timeout=3)
            check("R2 redis-cli PING == PONG (реальный протокол)",
                  ping_out.stdout.strip() == "PONG", ping_out.stdout.strip())
            _sp.run([cli_bin, "-p", str(port), "set", "wire", "real"], capture_output=True)
            wire_get = _sp.run([cli_bin, "-p", str(port), "get", "wire"],
                               capture_output=True, text=True, timeout=3)
            # redis-cli >= 7.x печатает строковые значения без кавычек; принимаем оба формата
            wire_val = wire_get.stdout.strip().strip('"')
            check("R3 redis-cli SET/GET по wire-протоколу", wire_val == "real",
                  wire_get.stdout.strip())
            _sp.run([cli_bin, "-p", str(port), "expire", "wire", "5"], capture_output=True)
            wire_ttl = _sp.run([cli_bin, "-p", str(port), "ttl", "wire"],
                               capture_output=True, text=True, timeout=3)
            check("R4 redis-cli EXPIRE/TTL", wire_ttl.stdout.strip() in ("4", "5"),
                  wire_ttl.stdout.strip())
        rr = RedisAdapter(url, max_connections=5, retry_attempts=1, retry_backoff_s=0.05,
                          breaker_threshold=3, breaker_reset_s=0.8)
        check("R5 adapter backend == redis (реальный сервер)", rr.backend == "redis",
              rr.backend)
        await rr.set("rk", "rv", ttl=60)
        check("R6 adapter SET/GET на реальном сервере", (await rr.get("rk")) == "rv")
        check("R7 adapter TTL>0 на реальном сервере", (await rr.ttl("rk")) > 0)
        check("R8 adapter INCR на реальном сервере",
              (await rr.incr("rc")) == 1 and (await rr.incr("rc")) == 2)
        await rr.set_json("rj", {"v": 42})
        check("R9 adapter JSON roundtrip", (await rr.get_json("rj")) == {"v": 42})
        check("R10 adapter DELETE", (await rr.delete("rk")) == 1 and
              (await rr.exists("rk")) == 0)

        # отказ: останов сервера → сбои → breaker OPEN → memory fallback
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()
        elif cli_bin:
            _sp.run([cli_bin, "-p", str(port), "shutdown", "nosave"],
                    capture_output=True, timeout=3)
        await asyncio.sleep(0.3)
        check("R11 сервер остановлен для сценария отказа", not _server_up())
        for _ in range(3):
            try:
                await rr.get("rk")
            except Exception:
                pass
        check("R12 breaker OPEN после отказа реального сервера",
              rr.breaker_state in ("open", "half-open"), rr.breaker_state)
        await rr.set("fk2", "mem-during-outage", ttl=30)
        check("R13 memory fallback во время простоя redis",
              (await rr.get("fk2")) == "mem-during-outage")

        # восстановление: сервер снова поднят → breaker reset → redis backend
        proc = _sp.Popen(
            [real_bin, "--port", str(port), "--save", "", "--appendonly", "no",
             "--daemonize", "no", "--logfile", "/tmp/w17-real-redis.log"],
            stdout=_sp.DEVNULL, stderr=_sp.DEVNULL,
        )
        started_here = True
        up_again = False
        for _ in range(50):
            if _server_up():
                up_again = True
                break
            await asyncio.sleep(0.2)
        check("R14 сервер восстановлен (PING PONG)", up_again)
        await asyncio.sleep(1.0)  # breaker reset_s=0.8 → half-open → успешная проба
        rec_ok = True
        rec_err = ""
        try:
            await rr.set("rec", "after-recovery", ttl=30)
            rec_ok = (await rr.get("rec")) == "after-recovery"
        except Exception as e:
            rec_ok = False
            rec_err = repr(e)
        check("R15 восстановление соединения: SET/GET после сбоя", rec_ok, rec_err)
        check("R16 повторное соединение через реальный backend",
              rr.backend == "redis", rr.backend)
        if cli_bin:
            info = _sp.run([cli_bin, "-p", str(port), "info", "server"],
                           capture_output=True, text=True, timeout=3)
            ver = [ln for ln in info.stdout.splitlines() if ln.startswith("redis_version")]
            check("R17 info server: redis_version", bool(ver), ver[0].strip() if ver else "")
        REAL_REDIS_LEFT_RUNNING = up_again  # сервер остаётся для backend-on-PG/pilot фаз
    else:
        check("R0 реальный redis-server (MC_REAL_REDIS_BIN не задан) — SKIP",
              True, "env not set")

    failed = [n for n, ok_, _d in RESULTS if not ok_]
    print(f"\nИТОГО: {len(RESULTS) - len(failed)}/{len(RESULTS)} PASS"
          + (f"; FAILED={failed}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
