"""Model Gateway: единый шлюз ко всем LLM (ТЗ Part 3 §19-22, Part 7 §7.4-7.6, 11.26-11.28).

Ни один модуль не вызывает провайдера напрямую. Политики: FAST/BALANCED/REASONING/VISION/EMBEDDING.
Fallback: основной провайдер → mock (детерминированный). Каждый вызов логируется в ai_runs.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
import re
import time
from collections import deque
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import BusinessRuleBlocked
from app.models.ai import AiRun

MODEL_POLICIES = ["FAST", "BALANCED", "REASONING", "VISION", "LONG_CONTEXT", "EMBEDDING", "OCR"]

# --- W14 Block D (R-11-055): Degradation Modes FULL AI → LIMITED AI → RULES ONLY → MANUAL
AI_MODES = ["FULL_AI", "LIMITED_AI", "RULES_ONLY", "MANUAL"]

# Режим деградации текущей задачи (выставляется run_agent из org-настроек;
# gateway учитывает его при выборе провайдера). FULL_AI — дефолт.
current_ai_mode: ContextVar[str] = ContextVar("current_ai_mode", default="FULL_AI")
# Флаг фактической деградации последнего generate (fallback на резерв/mock) —
# run_agent после раннера переводит задачу в LIMITED_AI, если был fallback.
fallback_used_flag: ContextVar[bool] = ContextVar("fallback_used_flag", default=False)


async def get_org_ai_mode(session: AsyncSession, organization_id: str) -> str:
    """Эффективный режим деградации AI организации (org.settings.ai_degradation_mode)."""
    from sqlalchemy import select

    from app.models.tenancy import Organization

    row = (await session.execute(select(Organization.settings).where(
        Organization.id == organization_id))).scalar_one_or_none()
    mode = (dict(row or {}).get("ai_degradation_mode") or "FULL_AI").upper()
    return mode if mode in AI_MODES else "FULL_AI"


# --- W15 Block D (R-13-071): AI provider policy enforcement (org-настройки) ---
# org.settings.ai_provider_policy = {
#   "allowed_models": [...],      # пусто = разрешены все, кроме blocked
#   "blocked_models": [...],      # явный запрет модели → POLICY_BLOCKED
#   "max_context_tokens": int,    # 0 = без лимита; превышение → POLICY_CONTEXT_EXCEEDED
#   "ai_budget_usd": float,       # 0 = без лимита; превышение → POLICY_BUDGET_EXCEEDED
# }

def normalize_ai_provider_policy(raw) -> dict:
    """Толерантная нормализация политики (ошибки конфигурации не должны ронять
    все AI-вызовы организации; неизвестные ключи игнорируются)."""
    if not isinstance(raw, dict):
        return {}
    out: dict = {}
    for key in ("allowed_models", "blocked_models"):
        value = raw.get(key)
        if isinstance(value, (list, tuple)):
            out[key] = [str(m).strip() for m in value if str(m).strip()]
    out.setdefault("allowed_models", [])
    out.setdefault("blocked_models", [])
    try:
        out["max_context_tokens"] = max(0, int(float(raw.get("max_context_tokens") or 0)))
    except (TypeError, ValueError):
        out["max_context_tokens"] = 0
    try:
        out["ai_budget_usd"] = max(0.0, float(raw.get("ai_budget_usd") or 0))
    except (TypeError, ValueError):
        out["ai_budget_usd"] = 0.0
    return out


async def get_org_ai_provider_policy(session: AsyncSession, organization_id: str) -> dict:
    """Политика выбора модели/провайдера организации (org.settings.ai_provider_policy)."""
    from sqlalchemy import select

    from app.models.tenancy import Organization

    row = (await session.execute(select(Organization.settings).where(
        Organization.id == organization_id))).scalar_one_or_none()
    return normalize_ai_provider_policy((dict(row or {}).get("ai_provider_policy")))


def enforce_ai_provider_policy(ai_policy: dict, *, model: str,
                               system_prompt: str, user_prompt: str) -> None:
    """Синхронный enforcement политики модели (R-13-071).

    - blocked_models: модель запрещена явно → POLICY_BLOCKED (честный отказ);
    - allowed_models (непустой список): модель вне списка → POLICY_BLOCKED;
    - max_context_tokens > 0: оценка контекста вызова (estimate_tokens промптов)
      выше лимита → POLICY_CONTEXT_EXCEEDED (отказ, не молчаливое усечение —
      усечение промпта меняет смысл анализа; fail-closed, ТЗ 11.43-паттерн).
    Бюджетная часть (ai_budget_usd) — async, в generate() (нужен счётчик БД).
    """
    model = str(model or "")
    if model in set(ai_policy.get("blocked_models") or []):
        raise BusinessRuleBlocked(
            f"[POLICY_BLOCKED] Модель «{model}» запрещена политикой организации "
            "(ai_provider_policy.blocked_models).",
            details={"model": model, "policy": "ai_provider_policy"},
            code="POLICY_BLOCKED")
    allowed = list(ai_policy.get("allowed_models") or [])
    if allowed and model not in allowed:
        raise BusinessRuleBlocked(
            f"[POLICY_BLOCKED] Модель «{model}» не входит в разрешённый список организации "
            "(ai_provider_policy.allowed_models).",
            details={"model": model, "allowed": allowed, "policy": "ai_provider_policy"},
            code="POLICY_BLOCKED")
    max_ctx = int(ai_policy.get("max_context_tokens") or 0)
    if max_ctx > 0:
        context_tokens = estimate_tokens(system_prompt) + estimate_tokens(user_prompt)
        if context_tokens > max_ctx:
            raise BusinessRuleBlocked(
                f"[POLICY_CONTEXT_EXCEEDED] Контекст вызова ({context_tokens} токенов) превышает "
                f"лимит политики организации ({max_ctx}). Уменьшите объём данных или увеличьте лимит.",
                details={"context_tokens": context_tokens, "max_context_tokens": max_ctx},
                code="POLICY_CONTEXT_EXCEEDED")


@dataclass
class GenerationResult:
    value: dict | list | str
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    cost: float = 0.0
    fallback_used: bool = False
    meta: dict = field(default_factory=dict)


class BaseProvider:
    name = "base"

    async def complete(self, *, system_prompt: str, user_prompt: str, json_schema: dict | None,
                       model: str, policy: str) -> GenerationResult:
        raise NotImplementedError

    async def embed(self, text: str) -> list[float]:
        raise NotImplementedError


# --- Подсчёт стоимости mock-провайдера (детерминированная оценка токенов) ---

def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


MOCK_COST_PER_1K = 0.002  # USD условно; для cost tracking (ТЗ 3.40)


class MockProvider(BaseProvider):
    """Детерминированный провайдер: возвращает заготовленный результат, переданный через `meta.mock_value`.

    Такой дизайн позволяет реальному провайдеру подставить LLM, а тестам/демо — стабильно работать
    без ключей и сети. Логика анализа (что именно найти) реализуется в агентах поверх инструментов.
    """
    name = "mock"

    def __init__(self) -> None:
        self._responses: dict[str, dict | list | str] = {}
        self._embeddings: dict[str, list[float]] = {}

    def stage_response(self, input_hash: str, value: dict | list | str) -> None:
        self._responses[input_hash] = value

    async def complete(self, *, system_prompt: str, user_prompt: str, json_schema: dict | None,
                       model: str, policy: str) -> GenerationResult:
        start = time.perf_counter()
        key = hashlib.sha256((system_prompt + "|" + user_prompt).encode()).hexdigest()[:24]
        value = self._responses.get(key)
        if value is None:
            value = self._responses.get("default", {"status": "MOCK_NO_RESPONSE", "hint": "Провайдер mock: ответ не подготовлен. Подключите реальный AI-провайдер через .env"})
        latency = int((time.perf_counter() - start) * 1000) + 40  # имитация задержки
        input_tokens = estimate_tokens(system_prompt + user_prompt)
        output_tokens = estimate_tokens(json.dumps(value, ensure_ascii=False))
        return GenerationResult(
            value=value, provider=self.name, model=model,
            input_tokens=input_tokens, output_tokens=output_tokens, latency_ms=latency,
            cost=round((input_tokens + output_tokens) / 1000 * MOCK_COST_PER_1K, 6),
            meta={"mock": True},
        )

    async def embed(self, text: str) -> list[float]:
        # Детерминированный псевдо-embedding (хеш-мешок слов); заменяется pgvector+моделью на проде
        import hashlib

        vec = [0.0] * 64
        for token in text.lower().split():
            h = int(hashlib.md5(token.encode()).hexdigest(), 16)
            vec[h % 64] += 1.0
        norm = sum(v * v for v in vec) ** 0.5 or 1.0
        return [v / norm for v in vec]



def _parse_model_json(content: str) -> Any:
    """Надёжный разбор ответа модели: срезает ```-фенсеры и prose вокруг {...}/[...] ."""
    text = (content or "").strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.IGNORECASE)
    if m:
        text = m.group(1).strip()
    starts = [i for i in (text.find("{"), text.find("[")) if i != -1]
    if starts:
        start = min(starts)
        end = max(text.rfind("}"), text.rfind("]"))
        if end > start:
            candidate = text[start:end + 1]
            try:
                return json.loads(candidate)
            except json.JSONDecodeError:
                pass
    return content


class OpenAICompatibleProvider(BaseProvider):
    """OpenAI-совместимый API (OpenAI, LM Studio, vLLM). Активируется ключом в .env."""
    name = "openai"

    async def complete(self, *, system_prompt: str, user_prompt: str, json_schema: dict | None,
                       model: str, policy: str) -> GenerationResult:
        import httpx

        start = time.perf_counter()
        body: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.1,
        }
        if json_schema:
            body["response_format"] = {"type": "json_object"}
        base = settings.ai_base_url or "https://api.openai.com/v1"
        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(
                f"{base.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {settings.ai_api_key}"},
                json=body,
            )
            resp.raise_for_status()
            data = resp.json()
        content = data["choices"][0]["message"]["content"]
        value = _parse_model_json(content)
        usage = data.get("usage", {})
        return GenerationResult(
            value=value, provider=self.name, model=model,
            input_tokens=usage.get("prompt_tokens", 0), output_tokens=usage.get("completion_tokens", 0),
            latency_ms=int((time.perf_counter() - start) * 1000),
            cost=round((usage.get("prompt_tokens", 0) + usage.get("completion_tokens", 0)) / 1000 * MOCK_COST_PER_1K, 6),
        )

    async def embed(self, text: str) -> list[float]:
        import httpx

        base = settings.ai_base_url or "https://api.openai.com/v1"
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(
                f"{base.rstrip('/')}/embeddings",
                headers={"Authorization": f"Bearer {settings.ai_api_key}"},
                json={"model": settings.ai_embedding_model, "input": text},
            )
            resp.raise_for_status()
            return resp.json()["data"][0]["embedding"]


class GeminiProvider(OpenAICompatibleProvider):
    """Google Gemini (OpenAI-совместимый endpoint generativelanguage.googleapis.com/v1beta/openai)."""
    name = "gemini"


# --- W17 Block B (R-07-083): реальный провайдер ZAI (GLM) через локальный шлюз ---
# Шлюз mini-services/zai-llm-gateway (:3016, bun) — OpenAI-совместимый
# POST /v1/chat/completions поверх z-ai-web-dev-sdk. Ключи SDK читает сам шлюз
# (из /etc/.z-ai-config); backend ключей провайдера не знает. Ключ самого шлюза
# опционален (MC_AI_ZAI_API_KEY → Bearer; пусто → заголовок не отправляется).

logger = logging.getLogger("modulcontrol.ai")


class ProviderCallError(RuntimeError):
    """Отказ вызова реального провайдера (после retries / открытым breaker'ом).

    code: 'upstream_error' (сеть/5xx/429 после всех попыток), 'upstream_rejected'
    (4xx — запрос отклонён, не ретраится), 'circuit_open' (breaker открыт —
    быстрый отказ без сетевого вызова), 'unsupported' (операция шлюзом не
    предоставляется, например embeddings).
    """

    def __init__(self, message: str, *, code: str = "upstream_error",
                 detail: dict | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.detail = detail or {}


class CircuitBreaker:
    """Circuit breaker провайдера (per-instance): CLOSED → OPEN → HALF_OPEN.

    threshold подряд неудач → OPEN на open_seconds; по истечении — HALF_OPEN:
    ровно одна пробная попытка; успех закрывает цепь, неудача переоткрывает.
    before_call() при OPEN/HALF_OPEN-inflight бросает ProviderCallError
    (code='circuit_open') немедленно — без сетевого вызова и retries.
    """

    def __init__(self, *, threshold: int = 3, open_seconds: float = 30.0, name: str = "provider") -> None:
        self.threshold = max(1, int(threshold))
        self.open_seconds = max(0.0, float(open_seconds))
        self.name = name
        self._consecutive_failures = 0
        self._opened_at = 0.0
        self._half_open_inflight = False

    def state(self) -> str:
        if self._opened_at <= 0:
            return "CLOSED"
        if time.monotonic() - self._opened_at >= self.open_seconds:
            return "HALF_OPEN"
        return "OPEN"

    def before_call(self) -> None:
        state = self.state()
        if state == "OPEN":
            retry_after = max(0.0, self.open_seconds - (time.monotonic() - self._opened_at))
            raise ProviderCallError(
                f"circuit breaker провайдера {self.name} OPEN: {self._consecutive_failures} "
                f"подряд неудач; пробная попытка через {retry_after:.1f}s",
                code="circuit_open",
                detail={"breaker_state": "OPEN", "consecutive_failures": self._consecutive_failures,
                        "retry_after_s": round(retry_after, 1)})
        if state == "HALF_OPEN":
            if self._half_open_inflight:
                raise ProviderCallError(
                    f"circuit breaker провайдера {self.name} HALF_OPEN: пробная попытка уже выполняется",
                    code="circuit_open", detail={"breaker_state": "HALF_OPEN"})
            self._half_open_inflight = True

    def record_success(self) -> None:
        self._consecutive_failures = 0
        self._opened_at = 0.0
        self._half_open_inflight = False

    def record_failure(self) -> None:
        self._half_open_inflight = False
        self._consecutive_failures += 1
        if self._opened_at > 0 or self._consecutive_failures >= self.threshold:
            # переоткрытие (HALF_OPEN-провал) либо первое достижение порога
            self._opened_at = time.monotonic()


class SlidingWindowRateLimiter:
    """In-process rate limit accounting (скользящее окно 60с).

    per_minute <= 0 — учёт выключен (try_acquire всегда 0). Не блокирует жёстко:
    возвращает ожидание в секундах, вызывающий решает (ZAIProvider ждёт до 2s,
    иначе выполняет вызов — лимит здесь наблюдаемость, а не отказ обслуживания).
    """

    def __init__(self, per_minute: int) -> None:
        self.per_minute = max(0, int(per_minute))
        self._hits: deque[float] = deque()

    def try_acquire(self) -> float:
        if self.per_minute <= 0:
            return 0.0
        now = time.monotonic()
        while self._hits and now - self._hits[0] >= 60.0:
            self._hits.popleft()
        if len(self._hits) < self.per_minute:
            self._hits.append(now)
            return 0.0
        return max(0.05, 60.0 - (now - self._hits[0]))

    def snapshot(self) -> dict:
        return {"per_minute": self.per_minute, "window_hits": len(self._hits)}


class ZAIProvider(BaseProvider):
    """Реальный провайдер ZAI (GLM) через локальный Node-шлюз (R-07-083).

    - OpenAI-совместимый POST {base_url}/chat/completions (base_url из
      settings.ai_zai_base_url, по умолчанию http://127.0.0.1:3016/v1);
    - таймауты connect/read; retries ≤ ai_max_retries с экспоненциальным
      backoff + jitter (только сеть/5xx/429; 4xx — честный отказ без ретраев);
    - circuit breaker: ai_breaker_threshold подряд неудач → OPEN на
      ai_breaker_open_seconds → HALF_OPEN-проба;
    - structured outputs: json_schema → response_format={"type":"json_object"};
      если шлюз/модель отвергает response_format — один повтор без него
      (JSON всё равно извлекается _parse_model_json из текста);
    - usage: usage.prompt_tokens/completion_tokens шлюза; при отсутствии —
      оценка chars/4 с meta['usage_estimated']=True;
    - cost: единая ставка MOCK_COST_PER_1K (согласована с каскадом/бюджетом);
    - structured-журнал вызова (modulcontrol.ai): provider/model/policy/токены/
      latency/retries/breaker/request_id — БЕЗ контента промптов (контент может
      содержать чувствительные данные; журналируются только длины на шлюзе).
    """

    name = "zai"

    def __init__(self, *, base_url: str | None = None, model: str | None = None,
                 max_retries: int | None = None, breaker_threshold: int | None = None,
                 breaker_open_seconds: float | None = None, connect_timeout: float | None = None,
                 read_timeout: float | None = None, rate_limit_per_minute: int | None = None) -> None:
        # overrides — для тестов/точечной настройки; None → читать settings на вызове
        self._base_url_override = base_url
        self._model_override = model
        self._max_retries_override = max_retries
        self._connect_override = connect_timeout
        self._read_override = read_timeout
        self._rpm_override = rate_limit_per_minute
        self.breaker = CircuitBreaker(
            threshold=settings.ai_breaker_threshold if breaker_threshold is None else breaker_threshold,
            open_seconds=settings.ai_breaker_open_seconds if breaker_open_seconds is None else breaker_open_seconds,
            name="zai")
        self.rate_limiter = SlidingWindowRateLimiter(
            settings.ai_rate_limit_per_minute if rate_limit_per_minute is None else rate_limit_per_minute)

    @property
    def base_url(self) -> str:
        return (self._base_url_override if self._base_url_override is not None
                else settings.ai_zai_base_url) or "http://127.0.0.1:3016/v1"

    @property
    def default_model(self) -> str:
        return self._model_override or settings.ai_zai_model or "glm-4.6"

    @property
    def max_retries(self) -> int:
        return max(1, self._max_retries_override if self._max_retries_override is not None
                   else int(settings.ai_max_retries or 3))

    @property
    def _timeout(self):
        import httpx

        connect = self._connect_override if self._connect_override is not None else settings.ai_timeout_connect_s
        read = self._read_override if self._read_override is not None else settings.ai_timeout_read_s
        return httpx.Timeout(connect=max(0.1, float(connect)), read=max(0.1, float(read)),
                             write=30.0, pool=5.0)

    def _effective_model(self, model: str) -> str:
        # model_for_policy отдаёт ai_model_fast/ai_model_reasoning; заглушки
        # "mock-*" (дефолты без .env) мапятся на реальную модель шлюза.
        model = str(model or "").strip()
        if model and not model.startswith("mock-"):
            return model
        return self.default_model

    def _log_call(self, *, status: str, model: str, policy: str, input_tokens: int,
                  output_tokens: int, latency_ms: int, retries: int, error: str = "") -> None:
        """Structured-журнал AI-вызова: метаданные без контента (ТЗ 11.26-11.28).

        AiRun-журнал БД пишет generate() (где есть сессия); здесь — provider-level
        наблюдаемость для вызовов в обход generate и для отказов до каскада.
        """
        try:
            from app.core.db import current_request_id

            request_id = current_request_id.get()
        except Exception:  # noqa: BLE001 — журнал не должен ломать вызов
            request_id = "-"
        entry = {
            "event": "ai_provider_call", "provider": self.name, "status": status,
            "model": model, "policy": policy, "input_tokens": input_tokens,
            "output_tokens": output_tokens, "latency_ms": latency_ms,
            "retries": retries, "breaker_state": self.breaker.state(),
            "rate_window_hits": self.rate_limiter.snapshot()["window_hits"],
            "request_id": request_id,
        }
        if error:
            entry["error"] = str(error)[:200]
        logger.info("AI_CALL %s", json.dumps(entry, ensure_ascii=False))

    async def complete(self, *, system_prompt: str, user_prompt: str, json_schema: dict | None,
                       model: str, policy: str) -> GenerationResult:
        import httpx

        start = time.perf_counter()
        # breaker ДО сетевого вызова: OPEN → быстрый отказ (fallback-каскад уходит
        # на следующий провайдер без ожидания таймаутов)
        self.breaker.before_call()
        effective_model = self._effective_model(model)
        body: dict[str, Any] = {
            "model": effective_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.1,
            "stream": False,
        }
        # rate limit accounting (окно 60с): короткое ожидание, иначе честный вызов
        wait_s = self.rate_limiter.try_acquire()
        if wait_s > 0:
            await asyncio.sleep(min(wait_s, 2.0))

        url = f"{self.base_url.rstrip('/')}/chat/completions"
        headers = {"Content-Type": "application/json"}
        gateway_key = settings.ai_zai_api_key  # опционален; НЕ логируется
        if gateway_key:
            headers["Authorization"] = f"Bearer {gateway_key}"

        use_rf_variants = [True, False] if json_schema else [False]
        data: dict[str, Any] | None = None
        last_exc: ProviderCallError | None = None
        attempts_used = 0
        retries = self.max_retries

        def _backoff(attempt: int) -> float:
            return min(0.5 * (2 ** (attempt - 1)) + random.uniform(0, 0.25), 5.0)

        for use_rf in use_rf_variants:
            if use_rf:
                body["response_format"] = {"type": "json_object"}
            else:
                body.pop("response_format", None)
            chain_broken = False
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                for attempt in range(1, retries + 1):
                    attempts_used += 1
                    try:
                        resp = await client.post(url, json=body, headers=headers)
                    except (httpx.TransportError, httpx.TimeoutException) as exc:
                        last_exc = ProviderCallError(f"шлюз zai недоступен: {exc}", code="upstream_error")
                        if attempt < retries:
                            await asyncio.sleep(_backoff(attempt))
                        continue
                    if resp.status_code in (429, 500, 502, 503, 504):
                        last_exc = ProviderCallError(
                            f"шлюз zai вернул {resp.status_code}: {resp.text[:200]}",
                            code="upstream_error")
                        if attempt < retries:
                            await asyncio.sleep(_backoff(attempt))
                        continue
                    if resp.status_code >= 400:
                        # 4xx (кроме 429): запрос отклонён — ретраить бессмысленно.
                        # Если был response_format — один шанс повторить без него
                        # (модель/шлюз может не поддерживать JSON-mode).
                        last_exc = ProviderCallError(
                            f"шлюз zai отклонил запрос {resp.status_code}: {resp.text[:200]}",
                            code="upstream_rejected")
                        break
                    try:
                        data = resp.json()
                    except ValueError as exc:
                        last_exc = ProviderCallError(f"шлюз zai вернул не-JSON ответ: {exc}",
                                                     code="upstream_error")
                        break
                    chain_broken = True
                    break
            if data is not None or chain_broken:
                break
            if use_rf_variants.index(use_rf) == len(use_rf_variants) - 1:
                break
        if data is None:
            self.breaker.record_failure()
            self._log_call(status="ERROR", model=effective_model, policy=policy,
                           input_tokens=0, output_tokens=0,
                           latency_ms=int((time.perf_counter() - start) * 1000),
                           retries=max(0, attempts_used - 1), error=str(last_exc))
            raise last_exc or ProviderCallError("провайдер zai недоступен")

        self.breaker.record_success()
        content = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        value = _parse_model_json(content)
        usage = data.get("usage") or {}
        input_tokens = int(usage.get("prompt_tokens") or 0)
        output_tokens = int(usage.get("completion_tokens") or 0)
        usage_estimated = bool(usage.get("estimated"))
        if input_tokens <= 0:
            input_tokens = estimate_tokens(system_prompt + user_prompt)
            usage_estimated = True
        if output_tokens <= 0:
            output_tokens = estimate_tokens(content)
            usage_estimated = True
        latency_ms = int((time.perf_counter() - start) * 1000)
        result = GenerationResult(
            value=value, provider=self.name,
            model=str(data.get("model") or effective_model),
            input_tokens=input_tokens, output_tokens=output_tokens,
            latency_ms=latency_ms,
            cost=round((input_tokens + output_tokens) / 1000 * MOCK_COST_PER_1K, 6),
            meta={
                "gateway": "zai-llm-gateway",
                "gateway_id": data.get("id"),
                "usage_estimated": usage_estimated,
                "retries": max(0, attempts_used - 1),
                "breaker_state": self.breaker.state(),
                "response_format_used": bool(json_schema) and "response_format" in body,
                "policy": policy,
            },
        )
        self._log_call(status="OK", model=result.model, policy=policy,
                       input_tokens=input_tokens, output_tokens=output_tokens,
                       latency_ms=latency_ms, retries=max(0, attempts_used - 1))
        return result

    async def embed(self, text: str) -> list[float]:
        raise ProviderCallError(
            "zai-llm-gateway не предоставляет /embeddings (только chat/completions); "
            "используйте провайдер с embedding-поддержкой (каскад уйдёт на него/mock)",
            code="unsupported")


_providers: dict[str, BaseProvider] = {}
mock_provider = MockProvider()


def get_provider(name: str | None = None) -> BaseProvider:
    global _providers
    if not _providers:
        # W17 Block B (R-07-083): "zai" — реальный провайдер через локальный шлюз
        _providers = {"mock": mock_provider, "openai": OpenAICompatibleProvider(), "openai-compatible": OpenAICompatibleProvider(), "gemini": GeminiProvider(), "zai": ZAIProvider()}
    return _providers.get((name or settings.ai_provider).lower(), mock_provider)


def model_for_policy(policy: str) -> str:
    return {
        "FAST": settings.ai_model_fast,
        "BALANCED": settings.ai_model_fast,
        "REASONING": settings.ai_model_reasoning,
        "VISION": settings.ai_model_reasoning,
        "LONG_CONTEXT": settings.ai_model_reasoning,
        "EMBEDDING": settings.ai_embedding_model,
        "OCR": settings.ai_model_reasoning,
    }.get(policy, settings.ai_model_fast)


async def generate(
    session: AsyncSession, *, agent_code: str, task_type: str, organization_id: str,
    entity_type: str | None = None, entity_id: str | None = None,
    system_prompt: str, user_prompt: str, json_schema: dict | None = None,
    policy: str = "BALANCED", mock_value: dict | list | str | None = None,
    ai_task_id: str | None = None, prompt_name: str | None = None, prompt_version: int | None = None,
    prompt_vars: dict | None = None,
) -> GenerationResult:
    """Единая точка вызова модели: выбор провайдера, fallback на mock, лог ai_run (ТЗ 7.4, 11.26)."""
    # Prompt Registry (ТЗ 19 ч.2): активная версия промпта с подстановкой
    # prompt_vars заменяет hardcoded system_prompt раннера; отсутствие в
    # реестре — fallback на переданный текст. Сбой реестра не ломает вызов.
    if prompt_name and prompt_vars:
        try:
            from app.ai.prompt_registry import resolve_prompt

            resolved = await resolve_prompt(session, name=prompt_name, variables=prompt_vars)
            if resolved:
                system_prompt, prompt_version = resolved
        except Exception:  # noqa: BLE001 — реестр не должен ломать вызов модели
            pass

    input_hash = hashlib.sha256((system_prompt + user_prompt).encode()).hexdigest()[:24]
    if mock_value is not None:
        # W2-12/C-10 (DEF: рассинхрон staging-ключей): MockProvider.complete ищет
        # ответ по ключу sha256(system_prompt + "|" + user_prompt), а staging
        # раньше писал по sha256(system_prompt + user_prompt) — заготовленные
        # ответы никогда не находились, все агенты получали MOCK_NO_RESPONSE.
        # Ключ staging приведён к ключу выборки (контракт докстринга
        # MockProvider восстановлен); input_hash остаётся идентификатором ai_run.
        staging_key = hashlib.sha256((system_prompt + "|" + user_prompt).encode()).hexdigest()[:24]
        mock_provider.stage_response(staging_key, mock_value)

    # W1-4/GAP-028 (DEF-030): денежный AI-бюджет проверяется ДО вызова провайдера.
    # 'reject'  → BusinessRuleBlocked (ai_run не создаётся, событие фиксируется);
    # 'degrade' → платный вызов запрещён, выполняется mock с fallback_reason
    #             (политика организации ai_budget_policy; В10-дефолт = degrade_mock);
    # 'ok'      — бюджет не задан/не исчерпан (счётчикный FREE-лимит ai_runs_month
    #             работает независимо — enforce_limit на входе задач).
    budget_action = "ok"
    if organization_id:
        from app.core.billing import enforce_ai_budget
        from app.core.errors import BusinessRuleBlocked

        try:
            budget = await enforce_ai_budget(session, organization_id)
        except BusinessRuleBlocked:
            # W1-4: фиксация отказа (событие AI_BUDGET_EXCEEDED + IN_APP-уведомление)
            # переживает отказ вызова — коммит до ре-рейза
            await session.commit()
            raise
        budget_action = budget["action"]

    # W14 Block D (R-11-039): дневной/per-agent/per-user лимиты (ТЗ 11.43).
    # BLOCK (reject-политика, per-user/per-agent) → честный отказ; превышение
    # дневного бюджета при degrade-политике → платные вызовы запрещены (mock).
    if organization_id:
        from app.core.billing import enforce_ai_usage_limits

        usage = await enforce_ai_usage_limits(session, organization_id,
                                              agent_code=agent_code, user_id=None)
        if usage.get("action") == "degrade":
            budget_action = "degrade"

    # W14 Block D (R-11-055): режим деградации организации управляет вызовом.
    # MANUAL  — AI отключён: честный отказ (не маскируем под данные);
    # RULES_ONLY — платные вызовы запрещены, работаем детерминированным mock-контуром.
    from app.core.errors import BusinessRuleBlocked

    mode = current_ai_mode.get()
    if mode == "MANUAL":
        raise BusinessRuleBlocked(
            "AI отключён: режим MANUAL MODE (ТЗ 11.59). Детерминированные правила "
            "и ручные процессы продолжают работать.", code="AI_DISABLED_MANUAL")

    # W14 Block D (R-11-025): каскад провайдеров — основной → резервные
    # (settings.ai_fallback_providers, через запятую) → mock. Учитывается
    # стоимость/совместимость: резервные указывает организация через конфиг.
    if budget_action == "degrade" or mode == "RULES_ONLY":
        providers_chain: list[BaseProvider] = [mock_provider]
        degrade_reason = "budget_exceeded" if budget_action == "degrade" else "rules_only_mode"
    else:
        degrade_reason = None
        chain_names = [settings.ai_provider] + [
            p.strip() for p in (settings.ai_fallback_providers or "").split(",") if p.strip()]
        if "mock" not in chain_names:
            chain_names.append("mock")
        providers_chain = [get_provider(n) for n in chain_names]

    model = model_for_policy(policy)
    # W15 Block D (R-13-071): org-политика выбора модели/провайдера — enforcement
    # ДО вызова провайдера и до журнала ai_run (отказ честный, без side-effects):
    # blocked/allowed → POLICY_BLOCKED; max_context → POLICY_CONTEXT_EXCEEDED;
    # ai_budget_usd (счётчик = Σ ai_runs.cost месяца, как enforce_ai_budget в
    # billing.py) → POLICY_BUDGET_EXCEEDED (fail-closed независимо от
    # degrade-политики: явная политика организации сильнее дефолта).
    if organization_id:
        ai_policy = await get_org_ai_provider_policy(session, organization_id)
        if ai_policy:
            enforce_ai_provider_policy(ai_policy, model=model,
                                       system_prompt=system_prompt, user_prompt=user_prompt)
            budget_usd = float(ai_policy.get("ai_budget_usd") or 0)
            if budget_usd > 0:
                from app.core.billing import ai_budget_status

                budget_status = await ai_budget_status(session, organization_id)
                if float(budget_status.get("spent") or 0) >= budget_usd:
                    raise BusinessRuleBlocked(
                        f"[POLICY_BUDGET_EXCEEDED] Исчерпан AI-бюджет политики организации: "
                        f"{float(budget_status.get('spent') or 0):.4f} из {budget_usd:.4f} "
                        "за текущий месяц (ai_provider_policy.ai_budget_usd, fail-closed).",
                        details={"spent": budget_status.get("spent"), "limit": budget_usd,
                                 "policy": "ai_provider_policy"},
                        code="POLICY_BUDGET_EXCEEDED")
    started = time.perf_counter()
    attempted: list[str] = []
    result: GenerationResult | None = None
    last_error: Exception | None = None
    winner_provider: BaseProvider | None = None
    for provider in providers_chain:
        try:
            result = await provider.complete(system_prompt=system_prompt, user_prompt=user_prompt,
                                             json_schema=json_schema, model=model, policy=policy)
            winner_provider = provider
            break
        except Exception as exc:  # noqa: BLE001 — каскад: следующий провайдер (ТЗ 11.28)
            attempted.append(provider.name)
            last_error = exc
            continue
    if result is None:  # теоретически недостижимо: mock не падает; страховка fail-closed
        raise last_error or RuntimeError("no provider available")
    if attempted:
        result.fallback_used = True
        result.meta["fallback_reason"] = degrade_reason or "provider_error"
        result.meta["fallback_chain"] = attempted
        fallback_used_flag.set(True)
    if budget_action == "degrade":
        result.fallback_used = True
        result.meta["fallback_reason"] = "budget_exceeded"
        fallback_used_flag.set(True)

    # W2-12/C-10 кр.2 (ТЗ 7.71, 11.30, DoD 11.62): пост-валидация structured output
    # по json_schema вызова. Ступени: (2) VALIDATE → (3) REPAIR/RETRY (один повторный
    # вызов того же провайдера) → (4) RE-VALIDATE → (5) FAIL-CLOSED: журнал
    # ai_run status=FAILED failure_type=SCHEMA_ERROR и исключение AiSchemaRejected
    # (мусор не попадает в бизнес-слой; оркестратор классифицирует INVALID_OUTPUT).
    # json_schema=None — вызов без контракта схемы, валидация не применяется.
    if json_schema is not None:
        from app.ai.schema_validation import AiSchemaRejected, validate_against_schema

        errors = validate_against_schema(result.value, json_schema)
        if errors:
            try:
                retry_result = await (winner_provider or mock_provider).complete(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt, json_schema=json_schema,
                    model=model, policy=policy)
                retry_errors = validate_against_schema(retry_result.value, json_schema)
            except Exception as exc:  # noqa: BLE001 — сбой retry не маскирует причину
                retry_result, retry_errors = None, [f"provider_error_on_retry: {exc}"]
            if retry_result is not None and not retry_errors:
                result = retry_result
                result.meta["schema_retry"] = "recovered"
            else:
                session.add(AiRun(
                    organization_id=organization_id, ai_task_id=ai_task_id, agent_code=agent_code,
                    entity_type=entity_type, entity_id=entity_id, provider=result.provider,
                    model=result.model, prompt_name=prompt_name, prompt_version=prompt_version,
                    model_policy=policy, status="FAILED", failure_type="SCHEMA_ERROR",
                    input_tokens=result.input_tokens, output_tokens=result.output_tokens,
                    latency_ms=result.latency_ms, cost=result.cost, input_hash=input_hash,
                    error="schema validation failed: " + "; ".join(errors[:5])[:3800],
                    completed_at=__import__("app.core.db", fromlist=["utcnow"]).utcnow(),
                ))
                # W1-4-паттерн: журнал отказа переживает сам отказ — коммит до ре-рейза
                await session.commit()
                raise AiSchemaRejected(
                    "AI result rejected: structured output не прошёл schema-валидацию "
                    f"после retry ({'; '.join(errors[:3])})")

    session.add(AiRun(
        organization_id=organization_id, ai_task_id=ai_task_id, agent_code=agent_code,
        entity_type=entity_type, entity_id=entity_id, provider=result.provider, model=result.model,
        prompt_name=prompt_name, prompt_version=prompt_version, model_policy=policy,
        status="COMPLETED", input_tokens=result.input_tokens, output_tokens=result.output_tokens,
        latency_ms=result.latency_ms, cost=result.cost, input_hash=input_hash,
        completed_at=__import__("app.core.db", fromlist=["utcnow"]).utcnow(),
    ))
    return result
