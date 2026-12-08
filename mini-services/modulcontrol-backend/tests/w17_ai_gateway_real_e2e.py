#!/usr/bin/env python3
"""W17-FINAL-ACCEPTANCE §3 — AI Gateway: РЕАЛЬНЫЙ внешний GLM через zai-gateway.

Запуск: tests/run_isolated.py tests/w17_ai_gateway_real_e2e.py
(требует живой zai-llm-gateway :3016 в РЕАЛЬНОМ режиме, fake_mode=false;
при отсутствии — тест честно помечает real-часть как FAIL, а не подменяет).

Проверки:
  G1  шлюз жив и в реальном режиме (healthz, fake_mode=false);
  G2  РЕАЛЬНЫЙ вызов GLM через app generate() → непустой ответ, провайдер zai,
      настоящие usage-токены от провайдера (usage_estimated=false), cost>0;
  G3  AI-аудит: ai_run записан, в деталях НЕТ содержимого промпта (canary);
  G4  structured output (JSON-схема) через реальную модель;
  G5  реестр агентов: >= 18 агентов, все через единый вход generate()
      (статическая проверка 0 bypass: provider.complete вызывается только
      внутри app/ai/gateway.py);
  G6  fallback-каскад: недоступный ZAI → mock с fallback_reason/fallback_used;
  G7  circuit breaker: threshold подряд неудач → OPEN → быстрый отказ;
  G8  retry/backoff: 2 transient 500 → успех на 3-й попытке (fake upstream);
  G9  rate limit на провайдере: превышение RPM → честный отказ (fake upstream);
  G10 rate limit на шлюзе: GATEWAY_RATE_LIMIT_PER_MIN → HTTP 429 (fake-инстанс).
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import sqlite3
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

DB_PATH = os.environ.get("MC_DB_PATH", "")
if not DB_PATH:
    # standalone-режим (без run_isolated): собственная временная БД
    DB_PATH = "/tmp/my-project/w17-ai-e2e/standalone.db"
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)

os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{DB_PATH}"
os.environ["MC_DATABASE_URL"] = os.environ["DATABASE_URL"]
os.environ.pop("MODULCONTROL_LIVE_MODE", None)

GATEWAY_BASE = os.environ.get("MC_AI_ZAI_BASE_URL", "http://127.0.0.1:3016/v1")
CANARY = "W17-CANARY-a7f3b2-секретное-слово"

failures: list[str] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def _schema_ready(db_path: str) -> None:
    """Standalone: создаём схему через alembic (run_isolated делает это сам)."""
    if os.environ.get("MC_DB_PATH"):
        return
    import subprocess as sp
    backend = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    r = sp.run(["/home/z/.venv/bin/alembic", "upgrade", "head"], cwd=str(backend),
               env=env, capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"alembic upgrade failed: {r.stderr[-400:]}")


def db_scalar(sql: str, params: tuple = ()):
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        return con.execute(sql, params).fetchone()
    finally:
        con.close()


def fake_upstream_200() -> tuple[str, dict]:
    """Всегда-200 upstream (для локального RPM-троттлинга без внешних эффектов)."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H2(BaseHTTPRequestHandler):
        def log_message(self, *a):  # noqa: N802
            pass

        def do_POST(self):  # noqa: N802
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            body = json.dumps({
                "id": "fake-2", "object": "chat.completion", "created": 0,
                "model": "fake",
                "choices": [{"index": 0, "message": {"role": "assistant",
                            "content": "ok"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 1,
                          "total_tokens": 6, "estimated": False},
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H2)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{port}/v1", {}


def fake_upstream() -> tuple[str, dict]:
    """Мини-OpenAI-совместимый upstream: 2×500, затем 200 (для retry/RPM)."""
    state = {"count": 0, "rate_hits": 0}

    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):  # noqa: N802
            pass

        def do_POST(self):  # noqa: N802
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            state["count"] += 1
            if state["count"] <= 2:
                body = b'{"error":{"message":"transient","type":"server_error"}}'
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if state["count"] >= 5:  # после 2×500 + 2×200 → rate limit 429
                body = b'{"error":{"message":"rate limited","type":"rate_limit"}}'
                self.send_response(429)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            body = json.dumps({
                "id": "fake-1", "object": "chat.completion", "created": 0,
                "model": "fake",
                "choices": [{"index": 0, "message": {"role": "assistant",
                            "content": "{\"ok\": true}"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 3,
                          "total_tokens": 14, "estimated": False},
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{port}/v1", state


async def main() -> int:  # noqa: PLR0915
    import httpx
    from sqlalchemy import select

    from app.core.db import SessionLocal
    from app.ai import gateway as ai_gw
    from app.ai.agents import AGENT_SPECS

    # ---------- G1: шлюз в реальном режиме ----------
    gw_up = False
    fake_mode = None
    try:
        r = httpx.get(GATEWAY_BASE.rsplit("/v1", 1)[0] + "/healthz", timeout=5)
        gw_up = r.status_code == 200
        fake_mode = r.json().get("fake_mode")
    except Exception as e:
        print(f"gateway healthz error: {e!r}")
    check("G1 zai-llm-gateway :3016 жив и в реальном режиме (fake_mode=false)",
          gw_up and fake_mode is False, f"up={gw_up} fake_mode={fake_mode}")
    if not (gw_up and fake_mode is False):
        print("РЕАЛЬНАЯ ЧАСТЬ НЕВОЗМОЖНА: шлюз не поднят/в fake-режиме — "
              "запусти mini-services/zai-llm-gateway (bun run start)")
        return 1

    _schema_ready(DB_PATH)

    from app.core.config import settings as _settings
    # изолированный контур по умолчанию стартует с ai_provider=mock — для
    # РЕАЛЬНОЙ части переключаем на zai (шлюз уже проверен G1)
    _saved_provider = _settings.ai_provider
    _settings.ai_provider = "zai"

    async with SessionLocal() as session:
        from app.models.tenancy import Organization

        org = Organization(name="W17 AI real e2e", settings={})
        session.add(org)
        await session.flush()

        # ---------- G2: реальный GLM-вызов через generate() ----------
        from app.ai.gateway import generate

        res = await generate(
            session, agent_code="W17_REAL_E2E", task_type="TEST",
            organization_id=org.id,
            system_prompt="Ты тестовый ассистент MODULCONTROL. Отвечай кратко.",
            user_prompt=f"Ответь одним словом на русском: столица Италии? (canary: {CANARY})",
        )
        await session.commit()
        text = res.value if isinstance(res.value, str) else str(res.value)
        check("G2a реальный ответ GLM непустой", len(text.strip()) > 0, text[:60])
        check("G2b провайдер == zai", res.provider == "zai", res.provider)
        check("G2c реальные usage-токены (не оценка)",
              res.input_tokens > 0 and res.output_tokens > 0 and
              not res.meta.get("usage_estimated"), f"in={res.input_tokens} out={res.output_tokens}")
        check("G2d cost accounting > 0", res.cost > 0, f"{res.cost:.6f}")
        usage_est = res.meta.get("usage_estimated")
        check("G2e шлюз передал usage провайдера (estimated=false)",
              usage_est is False, f"usage_estimated={usage_est}")

        # ---------- G3: AI-аудит без содержимого промптов ----------
        row = db_scalar(
            "SELECT provider, model, input_tokens, output_tokens, input_hash, cost "
            "FROM ai_runs ORDER BY rowid DESC LIMIT 1")
        check("G3a ai_run записан (provider/model/tokens/hash/cost)",
              row is not None and row[0] == "zai" and row[2] > 0 and row[3] > 0
              and row[4] and row[5] is not None and float(row[5]) > 0,
              str(row)[:140])
        raw = db_scalar(
            "SELECT request_payload, response_payload FROM ai_runs "
            "ORDER BY rowid DESC LIMIT 1") if False else None
        # canary-проверка по всей строке ai_run
        con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
        all_row_text = ""
        try:
            cur = con.execute("SELECT * FROM ai_runs ORDER BY rowid DESC LIMIT 1")
            cols = [d[0] for d in cur.description]
            vals = cur.fetchone()
            all_row_text = " ".join(str(v) for v in (vals or []) if v is not None)
            _ = cols
        finally:
            con.close()
        check("G3b в ai_run НЕТ содержимого промпта (canary не найден)",
              CANARY not in all_row_text, f"len={len(all_row_text)}")

        # ---------- G4: structured output через реальную модель ----------
        res2 = await generate(
            session, agent_code="W17_REAL_E2E", task_type="TEST",
            organization_id=org.id,
            system_prompt="Верни JSON строго по схеме.",
            user_prompt="Извлеки: город Санкт-Петербург, население 5000000. "
                        "Формат: {\"city\": string, \"population\": number}",
            json_schema={"type": "object", "properties": {
                "city": {"type": "string"}, "population": {"type": "number"}}},
        )
        await session.commit()
        v = res2.value
        ok_json = isinstance(v, dict) and "city" in v and "population" in v
        if not ok_json and isinstance(v, str):
            try:
                v = json.loads(v)
                ok_json = isinstance(v, dict) and "city" in v
            except Exception:
                pass
        check("G4 structured output: валидный JSON с ожидаемыми ключами",
              ok_json, str(res2.value)[:120])

    # ---------- G5: реестр агентов и единый вход ----------
    active = [a for a in AGENT_SPECS if a.status == "ACTIVE"]
    check("G5a реестр агентов >= 18", len(AGENT_SPECS) >= 18, f"total={len(AGENT_SPECS)} active={len(active)}")
    check("G5b у всех активных агентов заполнены purpose/task_types/tools",
          all(a.purpose and a.task_types and isinstance(a.tools, list) for a in active))
    import subprocess as sp
    grep = sp.run(
        ["grep", "-rn", r"\.complete(", "app/", "--include=*.py"],
        cwd=str(Path(__file__).resolve().parents[1]), capture_output=True, text=True)
    bypass = [ln for ln in grep.stdout.splitlines()
              if "gateway.py" not in ln and "test" not in ln
              and "jobs.complete" not in ln and "self.complete" not in ln]
    check("G5c 0 bypass: provider.complete() только внутри gateway.py",
          len(bypass) == 0, "; ".join(bypass[:3]))

    # ---------- G6: fallback-каскад ----------
    from app.core.config import settings
    from app.ai.gateway import generate as gen2

    saved_url = settings.ai_zai_base_url
    saved_fb = settings.ai_fallback_providers
    settings.ai_zai_base_url = "http://127.0.0.1:1/v1"  # мёртвый порт
    settings.ai_fallback_providers = "mock"
    try:
        async with SessionLocal() as session:
            from app.models.tenancy import Organization

            org2 = (await session.execute(select(Organization).limit(1))).scalars().first()
            r6 = await gen2(session, agent_code="W17_FALLBACK", task_type="TEST",
                            organization_id=org2.id,
                            system_prompt="s", user_prompt="u")
            await session.commit()
            check("G6a недоступный ZAI → fallback на mock",
                  r6.provider == "mock" and r6.fallback_used,
                  f"provider={r6.provider} fb={r6.fallback_used}")
    finally:
        settings.ai_zai_base_url = saved_url
        settings.ai_fallback_providers = saved_fb

    # ---------- G7: circuit breaker ----------
    prov = ai_gw.ZAIProvider(base_url="http://127.0.0.1:1/v1", max_retries=1,
                             breaker_threshold=2, breaker_open_seconds=30,
                             connect_timeout=0.2, read_timeout=0.5)
    errs = 0
    for _ in range(2):
        try:
            await prov.complete(system_prompt="s", user_prompt="u",
                                json_schema=None, model="", policy="BALANCED")
        except Exception:
            errs += 1
    check("G7a 2 неудачи → breaker OPEN", errs == 2 and prov.breaker.state().upper() == "OPEN",
          f"errs={errs} state={prov.breaker.state()}")
    t0 = time.monotonic()
    try:
        await prov.complete(system_prompt="s", user_prompt="u",
                            json_schema=None, model="", policy="BALANCED")
    except Exception:
        pass
    dt = time.monotonic() - t0
    check("G7b OPEN breaker → мгновенный отказ без сети", dt < 0.5, f"{dt:.3f}s")

    # ---------- G8/G9: retry/backoff + rate limit на fake upstream ----------
    fake_base, fstate = fake_upstream()
    prov8 = ai_gw.ZAIProvider(base_url=fake_base, max_retries=3, connect_timeout=1.0,
                              read_timeout=5.0, breaker_threshold=50,
                              breaker_open_seconds=1)
    r8 = await prov8.complete(system_prompt="s", user_prompt="u",
                              json_schema=None, model="", policy="BALANCED")
    check("G8a 2×500 → retry → успех на 3-й попытке",
          r8.provider == "zai" and fstate["count"] >= 3,
          f"attempts={fstate['count']}")
    check("G8b usage от fake-upstream учтён",
          r8.input_tokens == 11 and r8.output_tokens == 3,
          f"in={r8.input_tokens} out={r8.output_tokens}")
    # G9a: локальный RPM-троттлинг провайдера (SlidingWindowRateLimiter, окно 60s)
    fake_base2, _s2 = fake_upstream_200()
    prov9 = ai_gw.ZAIProvider(base_url=fake_base2, max_retries=1, connect_timeout=1.0,
                              read_timeout=5.0, breaker_threshold=50,
                              rate_limit_per_minute=2)
    await prov9.complete(system_prompt="s", user_prompt="u", json_schema=None,
                         model="", policy="BALANCED")
    await prov9.complete(system_prompt="s", user_prompt="u", json_schema=None,
                         model="", policy="BALANCED")
    t0 = time.monotonic()
    await prov9.complete(system_prompt="s", user_prompt="u", json_schema=None,
                         model="", policy="BALANCED")
    dt9 = time.monotonic() - t0
    hits9 = prov9.rate_limiter.snapshot()["window_hits"]
    # лимит=2: третий вызов получает try_acquire()>0 → провайдер ждёт (до 2s)
    check("G9a локальный RPM-лимитер активен (3-й вызов заторможен >= 0.4s)",
          hits9 >= 2 and dt9 > 0.4, f"window_hits={hits9} dt={dt9:.2f}s")
    # G9b: честный 429 от upstream не ретраится как 5xx, а возвращается как ошибка
    last_err = ""
    limited = False
    for _ in range(4):
        try:
            await prov8.complete(system_prompt="s", user_prompt="u",
                                 json_schema=None, model="", policy="BALANCED")
        except Exception as e:
            last_err = repr(e)[:90]
            if "429" in last_err:
                limited = True
                break
    check("G9b upstream 429 → честный отказ (не подмена ответом)",
          limited, last_err)

    # ---------- G10: rate limit на шлюзе (fake-инстанс :3017) ----------
    gz = Path(__file__).resolve().parents[2] / "zai-llm-gateway"
    port10 = 3017
    env10 = dict(os.environ)
    env10.update({"GATEWAY_PORT": str(port10), "GATEWAY_FAKE_MODE": "1",
                  "GATEWAY_RATE_LIMIT_PER_MIN": "3"})
    p10 = None
    try:
        p10 = __import__("subprocess").Popen(
            ["bun", "run", "start"], cwd=str(gz), env=env10,
            stdout=__import__("subprocess").DEVNULL,
            stderr=__import__("subprocess").DEVNULL)
    except Exception:
        pass
    got429 = False
    if p10 is not None:
        time.sleep(2.5)
        for _ in range(6):
            try:
                r10 = httpx.post(
                    f"http://127.0.0.1:{port10}/v1/chat/completions",
                    json={"messages": [{"role": "user", "content": "hi"}]},
                    timeout=10)
                if r10.status_code == 429:
                    got429 = True
                    break
            except Exception:
                break
        p10.terminate()
    check("G10 шлюз: превышение GATEWAY_RATE_LIMIT_PER_MIN → HTTP 429",
          got429, f"fake-instance :{port10}")

    print()
    if failures:
        print(f"ИТОГО: {len(failures)} FAILED")
        return 1
    print("ИТОГО: все проверки PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
