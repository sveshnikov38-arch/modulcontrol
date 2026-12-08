"""W17 infrastructure (R-04-063, R-04-070): Redis-адаптер MODULCONTROL.

Назначение: единая точка кэша/счётчиков/примитивов очереди на Redis с
production-свойствами (пул соединений, retry с backoff, circuit breaker) и
ЧЕСТНЫМ fallback на in-memory backend:
  - MC_REDIS_URL пуст → in-memory (локальный SQLite/demo контур без Redis);
  - Redis недоступен / breaker открыт → in-memory + structured warning.

In-memory backend НЕ маскируется под Redis: это деградация с сохранением
контракта (ТЗ Part 3 §cache). Все операции async, один event-loop.

Использование:
    from app.core.redis_client import get_redis
    r = await get_redis()
    await r.set("key", "value", ttl=60)
    value = await r.get("key")
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

logger = logging.getLogger("modulcontrol.redis")

try:  # redis — опциональная зависимость (requirements.txt: redis==7.4.0)
    import redis.asyncio as aioredis  # type: ignore
except Exception:  # noqa: BLE001 — контур без redis-py работает на in-memory
    aioredis = None  # type: ignore


class CircuitOpen(RuntimeError):
    """Circuit breaker открыт — операции не выполняются до половинного зонда."""


class _Breaker:
    """Простой circuit breaker: N подряд ошибок → OPEN на reset секунд → HALF-OPEN."""

    def __init__(self, threshold: int, reset_s: float) -> None:
        self.threshold = max(1, int(threshold))
        self.reset_s = max(0.1, float(reset_s))
        self.failures = 0
        self.opened_at: float | None = None

    def record_success(self) -> None:
        self.failures = 0
        self.opened_at = None

    def record_failure(self) -> bool:
        """Возвращает True, если breaker ПЕРЕШЁЛ в OPEN этим сбоем."""
        self.failures += 1
        if self.failures >= self.threshold and self.opened_at is None:
            self.opened_at = time.monotonic()
            return True
        return False

    @property
    def state(self) -> str:
        if self.opened_at is None:
            return "closed"
        if time.monotonic() - self.opened_at >= self.reset_s:
            return "half-open"
        return "open"

    def allow_probe(self) -> bool:
        return self.state in ("closed", "half-open")


class InMemoryBackend:
    """TTL-совместимый in-memory backend (деградация, не имитация Redis)."""

    def __init__(self) -> None:
        self._data: dict[str, tuple[str, float | None]] = {}

    def _alive(self, key: str) -> bool:
        item = self._data.get(key)
        if item is None:
            return False
        _val, exp = item
        if exp is not None and time.monotonic() > exp:
            self._data.pop(key, None)
            return False
        return True

    async def get(self, key: str) -> str | None:
        item = self._data.get(key)
        if item is None or not self._alive(key):
            return None
        return item[0]

    async def set(self, key: str, value: str, ttl: int | None = None,
                  ex: int | None = None) -> None:
        seconds = ex if ex is not None else ttl
        exp = time.monotonic() + seconds if seconds else None
        self._data[key] = (value, exp)

    async def delete(self, *keys: str) -> int:
        n = 0
        for k in keys:
            if k in self._data:
                self._data.pop(k, None)
                n += 1
        return n

    async def exists(self, *keys: str) -> int:
        return sum(1 for k in keys if self._alive(k))

    async def incr(self, key: str, amount: int = 1) -> int:
        cur = await self.get(key)
        val = int(cur) + amount if cur else amount
        item = self._data.get(key)
        exp = item[1] if item else None
        self._data[key] = (str(val), exp)
        return val

    async def incrby(self, key: str, amount: int = 1) -> int:
        return await self.incr(key, amount)

    async def ttl(self, key: str) -> int:
        item = self._data.get(key)
        if item is None or not self._alive(key):
            return -2
        if item[1] is None:
            return -1
        return int(item[1] - time.monotonic())

    async def ping(self) -> bool:
        return True

    @property
    def backend(self) -> str:
        return "memory"


class RedisAdapter:
    """Production-обёртка: пул + retry + breaker + fallback на InMemoryBackend."""

    def __init__(self, url: str, *, max_connections: int = 10,
                 retry_attempts: int = 3, retry_backoff_s: float = 0.2,
                 breaker_threshold: int = 5, breaker_reset_s: float = 30.0) -> None:
        self.url = (url or "").strip()
        self.retry_attempts = max(1, int(retry_attempts))
        self.retry_backoff_s = max(0.0, float(retry_backoff_s))
        self.breaker = _Breaker(breaker_threshold, breaker_reset_s)
        self.memory = InMemoryBackend()
        self._client: Any | None = None
        self._degraded = False
        if self.url and aioredis is not None:
            try:
                self._client = aioredis.from_url(
                    self.url, max_connections=max_connections,
                    decode_responses=True, socket_timeout=2.0,
                    socket_connect_timeout=2.0)
            except Exception as e:  # noqa: BLE001 — неверный URL → честная деградация
                logger.warning("redis init failed, fallback to memory: %s", e)
                self._client = None

    @property
    def backend(self) -> str:
        if self._client is not None and not self._degraded:
            return "redis"
        return "memory"

    @property
    def breaker_state(self) -> str:
        return self.breaker.state

    async def _exec(self, op: str, *args: Any, **kwargs: Any) -> Any:
        """Операция через retry+breaker; сбой → fallback in-memory."""
        if self._client is None or (self.breaker.state == "open"):
            if self.breaker.state == "open":
                self._degraded = True
            return await getattr(self.memory, op)(*args, **kwargs)
        last_exc: Exception | None = None
        for attempt in range(1, self.retry_attempts + 1):
            try:
                meth = getattr(self._client, op)
                result = await meth(*args, **kwargs)
                self.breaker.record_success()
                self._degraded = False
                return result
            except CircuitOpen:
                raise
            except Exception as e:  # noqa: BLE001 — сеть/таймаут/пул
                last_exc = e
                if self.breaker.record_failure():
                    logger.warning("redis breaker OPEN after %s failures: %s",
                                   self.breaker.threshold, e)
                    self._degraded = True
                    break
                if attempt < self.retry_attempts:
                    await asyncio.sleep(self.retry_backoff_s * (2 ** (attempt - 1)))
        if last_exc is not None:
            logger.warning("redis %s failed after retries → memory fallback: %s",
                           op, str(last_exc)[:120])
        return await getattr(self.memory, op)(*args, **kwargs)

    # --- публичный контракт (совместим с redis.asyncio по семантике) ---
    async def get(self, key: str) -> str | None:
        return await self._exec("get", key)

    async def set(self, key: str, value: str, ttl: int | None = None) -> None:
        if ttl:
            return await self._exec("set", key, value, ex=ttl)
        return await self._exec("set", key, value)

    async def setex(self, key: str, ttl: int, value: str) -> None:
        return await self._exec("set", key, value, ex=ttl)

    async def delete(self, *keys: str) -> int:
        return int(await self._exec("delete", *keys) or 0)

    async def exists(self, *keys: str) -> int:
        return int(await self._exec("exists", *keys) or 0)

    async def incr(self, key: str, amount: int = 1) -> int:
        return int(await self._exec("incrby", key, amount) or 0)

    async def ttl(self, key: str) -> int:
        return int(await self._exec("ttl", key) or -2)

    async def ping(self) -> bool:
        try:
            if self._client is None or self.breaker.state == "open":
                return await self.memory.ping()
            return bool(await self._client.ping())
        except Exception:  # noqa: BLE001
            return False

    async def set_json(self, key: str, value: Any, ttl: int | None = None) -> None:
        await self.set(key, json.dumps(value, ensure_ascii=False), ttl=ttl)

    async def get_json(self, key: str) -> Any | None:
        raw = await self.get(key)
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except Exception:  # noqa: BLE001 — повреждённое значение трактуем как отсутствие
            return None


_INSTANCE: RedisAdapter | None = None


def get_redis() -> RedisAdapter:
    """Синглтон-адаптер по настройкам (settings.redis_url)."""
    global _INSTANCE
    if _INSTANCE is None:
        from app.core.config import settings

        _INSTANCE = RedisAdapter(
            settings.redis_url,
            max_connections=settings.redis_max_connections,
            retry_attempts=settings.redis_retry_attempts,
            retry_backoff_s=settings.redis_retry_backoff_s,
            breaker_threshold=settings.redis_breaker_threshold,
            breaker_reset_s=settings.redis_breaker_reset_s)
    return _INSTANCE
