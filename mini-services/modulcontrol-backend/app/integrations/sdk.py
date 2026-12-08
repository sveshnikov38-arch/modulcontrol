"""Connector SDK: BaseConnector + ConnectorContract + RateLimiter + sandbox (ТЗ 12.71, 12.72, 12.52, 12.70).

R-12-068: BaseConnector — абстрактный базовый класс коннектора с операциями
    authenticate / health_check / pull / push / subscribe / transform / validate /
    disconnect. Любая новая интеграция реализует этот контракт (ТЗ 12.73).
R-12-069: ConnectorContract — декларация коннектора:
    supported_entities / supported_operations / authentication / rate_limits /
    webhook_support / sync_strategies / error_mapping.
R-12-049: RateLimiter — токен-бакет per connector: requests/minute,
    requests/hour, concurrency. In-memory — честно: процесс один (uvicorn),
    при горизонтальном масштабировании лимит должен переехать в shared store
    (см. docstring класса).
R-12-067: Sandbox — режимы TEST/PRODUCTION. В TEST реальные внешние вызовы
    ЗАПРЕЩЕНЫ (гард SandboxViolation): разрешены только mock-коннекторы.
R-12-057/058: SyncStrategy + preferred order Webhook > Incremental > Scheduled > Full.

Mock-провайдеры честно помечены: connector.mock = True, contract.authentication
содержит пометку «mock». Выдать mock за live-коннектор нельзя: TEST-режим
отклоняет PRODUCTION-конфигурацию, каталог (providers.py) помечает статусы.
"""
from __future__ import annotations

import asyncio
import time
import uuid
from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Iterable

# ----------------------------------------------------------------------------
# Ошибки
# ----------------------------------------------------------------------------


class SandboxViolation(RuntimeError):
    """Попытка реального внешнего вызова в режиме TEST (ТЗ 12.70) — fail-closed."""


class RateLimitExceeded(RuntimeError):
    """Превышен лимит коннектора (ТЗ 12.52)."""

    def __init__(self, retry_after_seconds: float, scope: str) -> None:
        super().__init__(f"rate limit exceeded ({scope}); retry after {retry_after_seconds:.0f}s")
        self.retry_after_seconds = retry_after_seconds
        self.scope = scope


# ----------------------------------------------------------------------------
# Контракт коннектора (R-12-069, ТЗ 12.72)
# ----------------------------------------------------------------------------

SUPPORTED_OPERATIONS = ("authenticate", "health_check", "pull", "push",
                        "subscribe", "transform", "validate", "disconnect")
SYNC_STRATEGIES = ("WEBHOOK", "INCREMENTAL", "SCHEDULED", "FULL")


@dataclass
class ConnectorContract:
    """Декларация коннектора — обязан определить все поля (ТЗ 12.72)."""
    provider: str
    supported_entities: tuple[str, ...]
    supported_operations: tuple[str, ...] = SUPPORTED_OPERATIONS
    authentication: str = "API_KEY"          # API_KEY | BASIC | OAUTH2 | NONE(mock)
    rate_limits: dict = field(default_factory=lambda: {
        "requests_per_minute": 60, "requests_per_hour": 1000, "concurrency": 4})
    webhook_support: bool = False
    sync_strategies: tuple[str, ...] = ("SCHEDULED", "FULL")
    error_mapping: dict = field(default_factory=lambda: {
        "AUTH": "AUTH_ERROR", "NETWORK": "ERROR", "RATE": "RATE_LIMITED"})
    mock: bool = False

    def to_dict(self) -> dict:
        return {
            "provider": self.provider,
            "supported_entities": list(self.supported_entities),
            "supported_operations": list(self.supported_operations),
            "authentication": self.authentication,
            "rate_limits": dict(self.rate_limits),
            "webhook_support": self.webhook_support,
            "sync_strategies": list(self.sync_strategies),
            "error_mapping": dict(self.error_mapping),
            "mock": self.mock,
        }


# ----------------------------------------------------------------------------
# Sync Strategy (R-12-057/058, ТЗ 12.60-12.61)
# ----------------------------------------------------------------------------


class SyncStrategy:
    """Стратегии синхронизации (ТЗ 12.60)."""
    FULL = "FULL"                    # все записи
    INCREMENTAL = "INCREMENTAL"      # changed_since
    WEBHOOK = "WEBHOOK"              # event-based
    SCHEDULED = "SCHEDULED"          # по расписанию


#: Предпочтительный порядок (ТЗ 12.61, R-12-058): Webhook > Incremental API >
#: Scheduled API > Full Sync.
PREFERRED_STRATEGY_ORDER: tuple[str, ...] = (
    SyncStrategy.WEBHOOK, SyncStrategy.INCREMENTAL,
    SyncStrategy.SCHEDULED, SyncStrategy.FULL,
)


def preferred_sync_strategy(available: Iterable[str]) -> str:
    """Выбрать лучшую доступную стратегию по каноническому порядку (ТЗ 12.61)."""
    present = {str(s).upper() for s in available if s}
    for candidate in PREFERRED_STRATEGY_ORDER:
        if candidate in present:
            return candidate
    raise ValueError(f"ни одна стратегия {PREFERRED_STRATEGY_ORDER} недоступна: {sorted(present)}")


# ----------------------------------------------------------------------------
# RateLimiter (R-12-049, ТЗ 12.52)
# ----------------------------------------------------------------------------


class RateLimiter:
    """Токен-бакет коннектора: requests/minute, requests/hour, concurrency.

    Честная реализация в памяти процесса (один uvicorn-инстанс — адекватно;
    лимиты остаются лимитами, а не имитацией). При запуске нескольких
    инстансов приложения бакеты раздельны — для точных глобальных лимитов
    требуется shared store (Redis/БД), что зафиксировано в DoD интеграций.
    """

    def __init__(self, *, per_minute: int = 60, per_hour: int = 1000,
                 concurrency: int = 4) -> None:
        self.per_minute = max(1, int(per_minute))
        self.per_hour = max(1, int(per_hour))
        self._minute_hits: deque[float] = deque()
        self._hour_hits: deque[float] = deque()
        self._semaphore = asyncio.Semaphore(max(1, int(concurrency)))
        self.total_allowed = 0
        self.total_rejected = 0

    def _evict(self, window: deque, horizon: float, now: float) -> None:
        while window and now - window[0] > horizon:
            window.popleft()

    def check(self) -> float:
        """Проверить лимиты БЕЗ записи попадания. 0.0 — можно; иначе retry_after (сек)."""
        now = time.monotonic()
        self._evict(self._minute_hits, 60.0, now)
        self._evict(self._hour_hits, 3600.0, now)
        if len(self._minute_hits) >= self.per_minute:
            return 60.0 - (now - self._minute_hits[0])
        if len(self._hour_hits) >= self.per_hour:
            return 3600.0 - (now - self._hour_hits[0])
        return 0.0

    def record(self) -> None:
        """Зафиксировать попадание (после успешной проверки)."""
        now = time.monotonic()
        self._minute_hits.append(now)
        self._hour_hits.append(now)
        self.total_allowed += 1

    def acquire_sync(self) -> None:
        """Синхронный гейт: raise RateLimitExceeded или record()."""
        retry_after = self.check()
        if retry_after > 0:
            self.total_rejected += 1
            raise RateLimitExceeded(max(0.1, retry_after),
                                    scope=f"{self.per_minute}/min,{self.per_hour}/hour")
        self.record()

    async def acquire(self) -> "RateLimitSession":
        """Async-гейт с concurrency-счётчиком: `async with await limiter.acquire(): ...`."""
        retry_after = self.check()
        if retry_after > 0:
            self.total_rejected += 1
            raise RateLimitExceeded(max(0.1, retry_after),
                                    scope=f"{self.per_minute}/min,{self.per_hour}/hour")
        self.record()
        await self._semaphore.acquire()
        return RateLimitSession(self)

    def status(self) -> dict:
        now = time.monotonic()
        self._evict(self._minute_hits, 60.0, now)
        self._evict(self._hour_hits, 3600.0, now)
        return {
            "requests_per_minute": self.per_minute,
            "requests_per_hour": self.per_hour,
            "minute_used": len(self._minute_hits),
            "hour_used": len(self._hour_hits),
            "concurrency_limit": getattr(self._semaphore, "_value", 0),
            "total_allowed": self.total_allowed,
            "total_rejected": self.total_rejected,
        }


class RateLimitSession:
    """Удерживает слот concurrency до выхода из контекста."""

    def __init__(self, limiter: RateLimiter) -> None:
        self._limiter = limiter

    async def __aenter__(self) -> "RateLimitSession":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        self._limiter._semaphore.release()


# ----------------------------------------------------------------------------
# Базовый коннектор (R-12-068, ТЗ 12.71)
# ----------------------------------------------------------------------------

MODE_TEST = "TEST"
MODE_PRODUCTION = "PRODUCTION"


@dataclass
class ConnectorResult:
    """Единый результат операции коннектора (честный: ok=False — есть причина)."""
    ok: bool
    status: str                 # CONNECTED | ERROR | RATE_LIMITED | SANDBOX_BLOCKED
    message: str = ""
    records: list = field(default_factory=list)
    details: dict = field(default_factory=dict)


class BaseConnector(ABC):
    """Абстрактный базовый класс коннектора (ТЗ 12.71).

    Подклассы ОБЯЗАНЫ определить `contract` (ТЗ 12.72). Режим TEST/PRODUCTION
    хранится в инстансе; TEST + не-mock = SandboxViolation на любом внешнем
    вызове (гард `_sandbox_guard`, ТЗ 12.70).
    """

    contract: ConnectorContract

    def __init__(self, *, mode: str = MODE_TEST, configuration: dict | None = None,
                 credentials: dict | None = None, rate_limiter: RateLimiter | None = None) -> None:
        if mode not in (MODE_TEST, MODE_PRODUCTION):
            raise ValueError(f"mode должен быть TEST|PRODUCTION, получено {mode!r}")
        self.mode = mode
        self.configuration = dict(configuration or {})
        self.credentials = dict(credentials or {})
        rl = self.contract.rate_limits or {}
        self.rate_limiter = rate_limiter or RateLimiter(
            per_minute=rl.get("requests_per_minute", 60),
            per_hour=rl.get("requests_per_hour", 1000),
            concurrency=rl.get("concurrency", 4),
        )
        self.connected = False

    # -- sandbox guard (ТЗ 12.70) -------------------------------------------
    def _sandbox_guard(self, operation: str) -> None:
        """В TEST разрешены ТОЛЬКО mock-коннекторы; живой вызов — fail-closed."""
        if self.mode == MODE_TEST and not self.contract.mock:
            raise SandboxViolation(
                f"Операция {operation}: реальные внешние вызовы запрещены в режиме TEST "
                f"(ТЗ 12.70). Используйте mock-коннектор или переключите режим в PRODUCTION "
                f"с sandbox-credentials.")

    async def _gated(self):
        """Получить слот rate limiter (ТЗ 12.52) для внешней операции."""
        return await self.rate_limiter.acquire()

    # -- контракт SDK (ТЗ 12.71) --------------------------------------------
    @abstractmethod
    async def authenticate(self) -> ConnectorResult:
        """Проверить/установить аутентификацию внешней системы."""

    @abstractmethod
    async def health_check(self) -> ConnectorResult:
        """Боевая проверка доступности (не имитировать успех)."""

    @abstractmethod
    async def pull(self, entity_type: str, *,
                   changed_since: datetime | None = None,
                   limit: int = 100) -> ConnectorResult:
        """Забрать записи внешней системы (FULL/INCREMENTAL)."""

    @abstractmethod
    async def push(self, entity_type: str, record: dict) -> ConnectorResult:
        """Отправить запись во внешнюю систему (outbound)."""

    async def subscribe(self, event_types: Iterable[str],
                        callback_url: str | None = None) -> ConnectorResult:
        """Подписка на события внешней системы (webhook/event-based)."""
        self._sandbox_guard("subscribe")
        return ConnectorResult(ok=False, status="ERROR",
                               message="subscribe не поддерживается этим коннектором")

    def transform(self, entity_type: str, external_record: dict) -> dict:
        """External payload → каноническая сущность VERNO (ТЗ 12.5-12.6)."""
        raise NotImplementedError

    def validate(self, entity_type: str, canonical_record: dict) -> tuple[bool, list[str]]:
        """Валидация канонической записи до записи в домен; (ok, errors)."""
        errors: list[str] = []
        if not canonical_record:
            errors.append("пустая запись")
        name = (canonical_record.get("name") or "").strip()
        if not name:
            errors.append("отсутствует обязательное поле name")
        return (not errors, errors)

    async def disconnect(self) -> ConnectorResult:
        """Корректное закрытие соединения/сессии."""
        self.connected = False
        return ConnectorResult(ok=True, status="DISCONNECTED", message="disconnected")

    # -- вспомогательное ------------------------------------------------------
    @property
    def sandbox_mode(self) -> str:
        return self.mode

    def correlation_id(self) -> str:
        """Сквозная трассировка sync-цепочек (ТЗ 12.80, R-12-077)."""
        return f"conn-{uuid.uuid4().hex[:16]}"

    def new_idempotency_key(self, entity_type: str, external_id: str) -> str:
        return f"{self.contract.provider}:{entity_type}:{external_id}"
