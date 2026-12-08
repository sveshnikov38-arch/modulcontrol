"""Resilience: Circuit Breaker для внешних сервисов (ТЗ 14.37, R-14-029).

Машина: NORMAL → OPEN → WAIT → HALF_OPEN → RECOVER.
- NORMAL: вызовы проходят; подряд failure_threshold отказов → OPEN;
- OPEN: вызовы отклоняются мгновенно (CircuitOpenError, без обращения к
  внешнему сервису — отказ «быстрый», лавина повторов не уходит наружу);
- WAIT: прошло recovery_window секунд → следующий вызов разрешается как проба
  (состояние HALF_OPEN);
- HALF_OPEN: успех пробы → RECOVER (возврат в NORMAL); неуспех → снова OPEN.

Реализация честная: in-memory, per-connector (ключ = имя зависимости), один
процесс. При горизонтальном масштабировании состояние должно уехать в shared
store — зафиксировано в docs/dev/OPERATIONS_MODEL.md.

Для API-вызовов внешних SDK-коннекторов применяется обёртка guarded() в
app/services/integration_sync.py (app/integrations/sdk.py не изменялся).
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Callable

# Канонические имена состояний — ТЗ 14.37
NORMAL = "NORMAL"
OPEN = "OPEN"
HALF_OPEN = "HALF_OPEN"

#: Как OPEN для читателя (WAIT — фаза ожидания внутри OPEN, отдельного
#: хранимого состояния не требуется: elapsed >= recovery_window → HALF_OPEN)
WAIT = "WAIT"

RECOVER = "RECOVER"  # имя перехода HALF_OPEN → NORMAL


class CircuitOpenError(RuntimeError):
    """Быстрый отказ: circuit breaker открыт, внешний вызов не выполнялся."""

    def __init__(self, name: str, retry_after_s: float) -> None:
        super().__init__(
            f"CIRCUIT_OPEN: зависимость «{name}» недоступна, вызов не выполнялся "
            f"(быстрый отказ); проба через {retry_after_s:.1f}s")
        self.name = name
        self.retry_after_s = retry_after_s


@dataclass
class CircuitBreaker:
    """In-memory circuit breaker одной внешней зависимости."""
    name: str
    failure_threshold: int = 3
    recovery_window: float = 30.0
    state: str = NORMAL
    consecutive_failures: int = 0
    opened_at: float | None = None
    total_failures: int = 0
    total_successes: int = 0
    total_fast_rejects: int = 0
    half_open_probes: int = 0
    last_error: str | None = None
    transitions: list = field(default_factory=list)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)

    # -- helpers ---------------------------------------------------------
    def _note(self, to_state: str) -> None:
        self.transitions.append({"at": time.time(), "to": to_state})
        self.transitions = self.transitions[-20:]

    def retry_after(self) -> float:
        if self.opened_at is None:
            return 0.0
        return max(0.0, self.recovery_window - (time.time() - self.opened_at))

    def allow(self) -> bool:
        """Можно ли выполнять внешний вызов сейчас (без смены состояния)."""
        if self.state == NORMAL:
            return True
        if self.state == OPEN:
            if self.retry_after() <= 0:
                # WAIT истек → HALF_OPEN: разрешаем ровно одну пробу
                self.state = HALF_OPEN
                self._note(HALF_OPEN)
                self.half_open_probes = 0
                return True
            return False
        # HALF_OPEN: проба уже идёт — дополнительные параллельные вызовы отклоняем
        return self.half_open_probes == 0

    # -- public API ------------------------------------------------------
    def before_call(self) -> None:
        if self.state == HALF_OPEN:
            self.half_open_probes += 1

    def record_success(self) -> None:
        self.consecutive_failures = 0
        self.total_successes += 1
        if self.state == HALF_OPEN:
            # RECOVER: проба успешна — возвращаемся в NORMAL
            self.state = NORMAL
            self.opened_at = None
            self._note(RECOVER)

    def record_failure(self, error: str | None = None) -> None:
        self.consecutive_failures += 1
        self.total_failures += 1
        self.last_error = (error or "")[:300]
        if self.state == HALF_OPEN:
            # проба не удалась — снова OPEN (новое окно ожидания)
            self.state = OPEN
            self.opened_at = time.time()
            self._note(OPEN)
        elif self.state == NORMAL and self.consecutive_failures >= self.failure_threshold:
            self.state = OPEN
            self.opened_at = time.time()
            self._note(OPEN)

    def record_reject(self) -> None:
        self.total_fast_rejects += 1

    def status(self) -> dict:
        return {
            "name": self.name,
            "state": self.state,
            "consecutive_failures": self.consecutive_failures,
            "failure_threshold": self.failure_threshold,
            "recovery_window_s": self.recovery_window,
            "retry_after_s": round(self.retry_after(), 2) if self.state == OPEN else 0,
            "total_failures": self.total_failures,
            "total_successes": self.total_successes,
            "total_fast_rejects": self.total_fast_rejects,
            "last_error": self.last_error,
            "transitions": [{"to": t["to"], "at": t["at"]} for t in self.transitions[-8:]],
        }


_registry: dict[str, CircuitBreaker] = {}  # dict.get/setdefault под GIL — атомарны для нашего сценария

DEFAULT_PARAMS = {"failure_threshold": 3, "recovery_window": 30.0}


def breaker(name: str, *, failure_threshold: int | None = None,
            recovery_window: float | None = None) -> CircuitBreaker:
    """Реестр брейкеров per-connector (ключ — имя зависимости)."""
    params = dict(DEFAULT_PARAMS)
    if failure_threshold is not None:
        params["failure_threshold"] = failure_threshold
    if recovery_window is not None:
        params["recovery_window"] = recovery_window
    existing = _registry.get(name)
    if existing is None:
        existing = CircuitBreaker(name=name, **params)
        _registry[name] = existing
    return existing


def snapshot() -> list[dict]:
    return [b.status() for _, b in sorted(_registry.items())]


def reset_registry() -> None:
    """Только для тестов: полная очистка in-memory реестра."""
    _registry.clear()


async def guarded(name: str, fn: Callable, *, non_fatal: tuple = ()) -> object:
    """Обёртка внешнего вызова через breaker.

    fn — zero-arg callable, возвращающий awaitable. Исключения из non_fatal
    (например RateLimitExceeded/SandboxViolation) пробрасываются НЕ учитываясь:
    rate-limit/sandbox — собственные состояния интеграции, а не «зависимость вниз».
    """
    br = breaker(name)
    if not br.allow():
        br.record_reject()
        raise CircuitOpenError(name, br.retry_after())
    br.before_call()
    try:
        result = fn()
        if asyncio.iscoroutine(result) or hasattr(result, "__await__"):
            result = await result
    except non_fatal:
        raise
    except Exception as exc:  # noqa: BLE001 — любой другой сбой учитывается брейкером
        br.record_failure(str(exc))
        raise
    br.record_success()
    return result
