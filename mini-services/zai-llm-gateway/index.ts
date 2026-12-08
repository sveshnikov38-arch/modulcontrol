/**
 * zai-llm-gateway — локальный LLM-шлюз MODULCONTROL (W17 Block B, R-07-083).
 *
 * Единая точка доступа backend'а к реальной модели (z-ai-web-dev-sdk):
 * OpenAI-совместимый POST /v1/chat/completions на порту 3016 + GET /healthz.
 * SDK-конфигурация (baseUrl/apiKey) читается самим SDK из /etc/.z-ai-config —
 * сервис ключей не хранит и не логирует. Ошибки SDK мапятся в 502
 * {error:{message,type}} — сервер не падает. In-memory rate limit 30 req/min
 * (на источник, скользящее окно) → 429.
 *
 * Запуск: bun run dev (bun --hot index.ts) | bun run start
 */
import ZAI from "z-ai-web-dev-sdk";

type ChatMessage = { role: string; content: string };
type ChatCompletionBody = {
  model?: string;
  messages: ChatMessage[];
  temperature?: number;
  max_tokens?: number;
  stream?: boolean;
  response_format?: unknown;
};

// Порт фиксирован контрактом (backend settings.ai_zai_base_url → :3016/v1)
const PORT = Number(process.env.GATEWAY_PORT || 3016);
const RATE_LIMIT_PER_MIN = Number(process.env.GATEWAY_RATE_LIMIT_PER_MIN || 30);
const UPSTREAM_TIMEOUT_MS = Number(process.env.GATEWAY_UPSTREAM_TIMEOUT_MS || 120_000);
const DEFAULT_MODEL = process.env.GATEWAY_DEFAULT_MODEL || "glm-4.6";
// Тестовый режим БЕЗ вызова SDK (детерминированный canned-ответ): только для
// интеграционных тестов контракта/лимитов, по умолчанию ВЫКЛЮЧЕН.
const FAKE_MODE = process.env.GATEWAY_FAKE_MODE === "1";
// Опциональная проверка Bearer-ключа шлюза (пусто → только localhost по умолчанию)
const GATEWAY_API_KEY = process.env.GATEWAY_API_KEY || "";

const STARTED_AT = Date.now();
let zaiClientPromise: Promise<any> | null = null;

function getClient(): Promise<any> {
  if (zaiClientPromise === null) {
    zaiClientPromise = ZAI.create();
  }
  return zaiClientPromise;
}

// --- in-memory rate limiter: скользящее окно 60s, per-IP ---
const hits = new Map<string, number[]>();

function rateLimited(key: string): { limited: boolean; retryAfterS: number } {
  const now = Date.now();
  const window = hits.get(key) || [];
  const fresh = window.filter((t) => now - t < 60_000);
  if (fresh.length >= RATE_LIMIT_PER_MIN) {
    hits.set(key, fresh);
    const retryAfterS = Math.ceil((60_000 - (now - fresh[0])) / 1000);
    return { limited: true, retryAfterS: Math.max(1, retryAfterS) };
  }
  fresh.push(now);
  hits.set(key, fresh);
  // периодическая чистка закрытых окон (лёгкая, раз в ~1000 ключей)
  if (hits.size > 5000) {
    for (const [k, w] of hits) {
      if (w.every((t) => now - t >= 60_000)) hits.delete(k);
    }
  }
  return { limited: false, retryAfterS: 0 };
}

function estimateTokens(text: string): number {
  return Math.max(1, Math.ceil((text || "").length / 4));
}

function json(resp: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(resp, null, 2), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

function errorResp(message: string, type: string, status: number, headers: Record<string, string> = {}): Response {
  return json({ error: { message, type } }, status, headers);
}

function validateBody(body: any): string | null {
  if (!body || typeof body !== "object") return "body must be a JSON object";
  if (!Array.isArray(body.messages) || body.messages.length === 0) return "messages must be a non-empty array";
  for (const m of body.messages) {
    if (!m || typeof m !== "object") return "each message must be an object";
    if (!["system", "user", "assistant"].includes(m.role)) return `unsupported role: ${m?.role}`;
    if (typeof m.content !== "string") return "only string content is supported (text chat gateway)";
  }
  if (body.stream === true) return "streaming is not supported: use stream=false";
  return null;
}

function withTimeout<T>(p: Promise<T>, ms: number): Promise<T> {
  return Promise.race([
    p,
    new Promise<T>((_, reject) =>
      setTimeout(() => reject(new Error(`upstream timeout after ${ms}ms`)), ms)),
  ]) as Promise<T>;
}

function fakeCompletion(body: ChatCompletionBody): Record<string, any> {
  const last = body.messages[body.messages.length - 1];
  const content = 'FAKE-MODE: ok';
  const promptTokens = body.messages.reduce((acc, m) => acc + estimateTokens(m.content), 0);
  const completionTokens = estimateTokens(content);
  return {
    id: `fake-${Date.now()}`,
    object: "chat.completion",
    created: Math.floor(Date.now() / 1000),
    model: body.model || DEFAULT_MODEL,
    choices: [{ index: 0, message: { role: "assistant", content }, finish_reason: "stop" }],
    usage: {
      prompt_tokens: promptTokens,
      completion_tokens: completionTokens,
      total_tokens: promptTokens + completionTokens,
      estimated: true,
    },
    zai: { fake_mode: true, echo_last_role: last?.role },
  };
}

async function handleChatCompletions(req: Request, clientIp: string): Promise<Response> {
  // rate limit (до парсинга тела — дешёвый отказ)
  const rl = rateLimited(clientIp);
  if (rl.limited) {
    return errorResp(`rate limit exceeded: max ${RATE_LIMIT_PER_MIN} requests per minute`,
      "rate_limit_exceeded", 429, { "Retry-After": String(rl.retryAfterS) });
  }
  // опциональный Bearer-ключ шлюза
  if (GATEWAY_API_KEY) {
    const auth = req.headers.get("authorization") || "";
    if (auth !== `Bearer ${GATEWAY_API_KEY}`) {
      return errorResp("invalid or missing gateway API key", "auth_error", 401);
    }
  }
  let body: ChatCompletionBody;
  try {
    body = await req.json();
  } catch {
    return errorResp("invalid JSON body", "invalid_request", 400);
  }
  const invalid = validateBody(body);
  if (invalid) return errorResp(invalid, "invalid_request", 400);

  if (FAKE_MODE) {
    return json(fakeCompletion(body));
  }

  const sdkBody: Record<string, unknown> = {
    messages: body.messages.map((m) => ({ role: m.role, content: m.content })),
    thinking: { type: "disabled" },
  };
  if (body.model) sdkBody.model = body.model;
  if (typeof body.temperature === "number") sdkBody.temperature = body.temperature;
  if (typeof body.max_tokens === "number") sdkBody.max_tokens = body.max_tokens;
  // response_format (structured outputs) пробрасывается как есть — SDK-контракт
  // допускает дополнительные ключи ([key: string]: any)
  if (body.response_format !== undefined) sdkBody.response_format = body.response_format;

  let completion: any;
  try {
    const client = await getClient();
    completion = await withTimeout(client.chat.completions.create(sdkBody as any), UPSTREAM_TIMEOUT_MS);
  } catch (err: any) {
    // Ошибки SDK/сети → 502, сервер не падает; секреты не логируются
    const message = String(err?.message || err || "upstream failure");
    console.error(JSON.stringify({
      event: "upstream_error", ts: new Date().toISOString(),
      error: message.slice(0, 300),
    }));
    return errorResp(`zai upstream error: ${message.slice(0, 300)}`, "upstream_error", 502);
  }

  const choice = completion?.choices?.[0] ?? {};
  const content = choice?.message?.content ?? "";
  const promptTokensEst = body.messages.reduce((acc, m) => acc + estimateTokens(m.content), 0);
  const completionTokensEst = estimateTokens(content);
  const upstreamUsage = completion?.usage || null;
  const usage = {
    prompt_tokens: Number(upstreamUsage?.prompt_tokens) > 0 ? Number(upstreamUsage.prompt_tokens) : promptTokensEst,
    completion_tokens: Number(upstreamUsage?.completion_tokens) > 0 ? Number(upstreamUsage.completion_tokens) : completionTokensEst,
    total_tokens: 0,
    estimated: !(Number(upstreamUsage?.prompt_tokens) > 0 && Number(upstreamUsage?.completion_tokens) > 0),
  };
  usage.total_tokens = usage.prompt_tokens + usage.completion_tokens;

  return json({
    id: completion?.id || `gw-${Date.now()}`,
    object: "chat.completion",
    created: completion?.created || Math.floor(Date.now() / 1000),
    model: completion?.model || body.model || DEFAULT_MODEL,
    choices: [{
      index: 0,
      message: { role: "assistant", content },
      finish_reason: choice?.finish_reason || "stop",
    }],
    usage,
    gateway: { service: "zai-llm-gateway", fake_mode: false },
  });
}

Bun.serve({
  port: PORT,
  async fetch(req: Request, server: any): Promise<Response> {
    const url = new URL(req.url);
    try {
      if (url.pathname === "/healthz" && req.method === "GET") {
        return json({
          status: "ok",
          service: "zai-llm-gateway",
          uptime_s: Math.round((Date.now() - STARTED_AT) / 1000),
          default_model: DEFAULT_MODEL,
          rate_limit_per_min: RATE_LIMIT_PER_MIN,
          fake_mode: FAKE_MODE,
          auth_required: Boolean(GATEWAY_API_KEY),
        });
      }
      if (url.pathname === "/v1/chat/completions" && req.method === "POST") {
        const ip = server?.requestIP ? (server.requestIP(req)?.address || "local") : "local";
        return await handleChatCompletions(req, ip);
      }
      return errorResp(`not found: ${req.method} ${url.pathname}`, "not_found", 404);
    } catch (err: any) {
      // Последняя линия обороны: никогда не роняем сервер
      console.error(JSON.stringify({
        event: "gateway_internal_error", ts: new Date().toISOString(),
        error: String(err?.message || err).slice(0, 300),
      }));
      return errorResp("internal gateway error", "internal_error", 500);
    }
  },
});

console.log(JSON.stringify({
  event: "gateway_started", port: PORT, pid: process.pid,
  fake_mode: FAKE_MODE, rate_limit_per_min: RATE_LIMIT_PER_MIN,
  default_model: DEFAULT_MODEL, ts: new Date().toISOString(),
}));
