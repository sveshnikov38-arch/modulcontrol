# zai-llm-gateway

Локальный LLM-шлюз MODULCONTROL (W17 Block B, закрывает **R-07-083** — real AI
provider): OpenAI-совместимый HTTP-фасад над `z-ai-web-dev-sdk`. Backend
(`modulcontrol-backend`, провайдер `zai` в `app/ai/gateway.py`) ходит сюда на
`http://127.0.0.1:3016/v1`. SDK-конфигурация (baseUrl/apiKey платформы ZAI)
читается самим SDK из `/etc/.z-ai-config` (или `~/.z-ai-config`) — сервис ключей
не хранит, не печатает и не пробрасывает в ответы.

## Запуск

```bash
cd mini-services/zai-llm-gateway
bun install          # один раз (bun.lock фиксирует зависимости)
bun run dev          # bun --hot index.ts — dev с автоперезагрузкой
# или
bun run start        # bun index.ts — без --hot
```

Порт фиксирован контрактом: **3016** (переопределяется только `GATEWAY_PORT`
для тестовых инстансов).

## Переменные окружения

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `GATEWAY_PORT` | `3016` | порт HTTP-сервера (контракт backend: 3016) |
| `GATEWAY_RATE_LIMIT_PER_MIN` | `30` | rate limit (скользящее окно 60s, per-IP) → 429 + `Retry-After` |
| `GATEWAY_UPSTREAM_TIMEOUT_MS` | `120000` | таймаут вызова SDK (→ 502 `upstream_error`) |
| `GATEWAY_DEFAULT_MODEL` | `glm-4.6` | модель по умолчанию, если в запросе нет `model` |
| `GATEWAY_API_KEY` | *(пусто)* | опциональная проверка `Authorization: Bearer` (backend: `MC_AI_ZAI_API_KEY`) |
| `GATEWAY_FAKE_MODE` | *(выкл)* | `1` — тестовый режим: canned-ответ без вызова SDK (только для интеграционных тестов) |

## API контракт

### `GET /healthz` → 200

```json
{ "status": "ok", "service": "zai-llm-gateway", "uptime_s": 12,
  "default_model": "glm-4.6", "rate_limit_per_min": 30,
  "fake_mode": false, "auth_required": false }
```

### `POST /v1/chat/completions` → 200

Запрос (OpenAI-совместимый, **только non-streaming**):

```json
{
  "model": "glm-4.6",
  "messages": [{"role": "system", "content": "..."}, {"role": "user", "content": "..."}],
  "temperature": 0.1,
  "max_tokens": 512,
  "stream": false,
  "response_format": {"type": "json_object"}
}
```

- `messages` — обязателен, роли `system|user|assistant`, `content` — строка
  (vision/file-контент не поддерживается: шлюз текстового чата);
- `stream: true` → `400 invalid_request` (streaming не поддержан);
- `response_format` пробрасывается в SDK как есть (structured outputs);
- `temperature`/`max_tokens` пробрасываются, если заданы.

Ответ:

```json
{
  "id": "…", "object": "chat.completion", "created": 1760000000, "model": "glm-4.6",
  "choices": [{"index": 0, "message": {"role": "assistant", "content": "…"}, "finish_reason": "stop"}],
  "usage": {"prompt_tokens": 12, "completion_tokens": 4, "total_tokens": 16, "estimated": false},
  "gateway": {"service": "zai-llm-gateway", "fake_mode": false}
}
```

**Оценка usage**: если SDK/провайдер не вернул `usage`, токены оцениваются как
`ceil(chars/4)` (prompt — по суммарным символам messages, completion — по
длине ответа) и `usage.estimated: true` — honest flag, backend отмечает
`meta.usage_estimated` и использует ту же оценку в cost-учёте.

### Ошибки (никогда не падаем)

| Статус | `error.type` | Причина |
|---|---|---|
| 400 | `invalid_request` | невалидный body / streaming запрошен |
| 401 | `auth_error` | задан `GATEWAY_API_KEY`, ключ не совпал |
| 404 | `not_found` | прочие пути |
| 429 | `rate_limit_exceeded` | > `GATEWAY_RATE_LIMIT_PER_MIN` за минуту (+ `Retry-After`) |
| 500 | `internal_error` | непредвиденная ошибка обработчика (последняя линия обороны) |
| 502 | `upstream_error` | ошибка/таймаут SDK или провайдера (тело ошибки секционируется до 300 символов, секреты не логируются) |

Ошибки SDK (сеть/конфигурация) конвертируются в `502 {error:{message,type}}`;
`process` не прерывается — сервер продолжает обслуживать запросы.

## Маппинг на SDK

`POST /v1/chat/completions` → `zai.chat.completions.create({messages, model?,
temperature?, max_tokens?, response_format?, thinking: {type: "disabled"}})`.
Клиент создаётся один раз (`ZAI.create()`) и переиспользуется. `thinking`
выключен по умолчанию (детерминированные ответы для агентных пайплайнов).

## Причастные настройки backend

`app/core/config.py`: `ai_zai_base_url` (default `http://127.0.0.1:3016/v1`),
`ai_zai_model` (`glm-4.6`), `ai_zai_api_key` (опц.), таймауты/ретраи/breaker
(`ai_timeout_connect_s`, `ai_timeout_read_s`, `ai_max_retries`,
`ai_breaker_threshold`, `ai_breaker_open_seconds`, `ai_rate_limit_per_minute`).
Провайдер включается через `MC_AI_PROVIDER=zai` (fallback-каскад —
`MC_AI_FALLBACK_PROVIDERS`, всегда завершается mock-провайдером).
