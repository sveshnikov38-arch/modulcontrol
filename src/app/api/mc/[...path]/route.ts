/**
 * Прокси MODULCONTROL API: браузер → /api/mc/** → FastAPI backend.
 *
 * КОНТУРЫ (W17-RUNTIME-RECOVERY + LANDING-DEMO-CTA, 20.11.2026):
 *   - governed :3010 (bootstrap.sh)  — WRITE_LOCKDOWN=1 по решению владельца;
 *     дефолтный маршрут всех /api/mc/** (поведение не менялось).
 *   - demo    :3014 (start_demo.sh)  — изолированный disposable demo-контур
 *     (своя disposable БД + storage + секреты на PolarFS, авто-сброс на старте).
 *
 * МАРШРУТИЗАЦИЯ ПО КОНТУРАМ (server-side, fail-closed):
 *   1) POST /api/mc/auth/demo (без токена — точка входа CTA лендинга) → demo;
 *   2) запрос с Bearer-токеном, подпись которого проверяется HS256-секретом
 *      demo-контура (MC_JWT_SECRET из demo.env) → demo;
 *   3) всё остальное → governed (как и раньше).
 *
 * Проверка подписи здесь — ТОЛЬКО решение о маршруте: demo-контор
 * авторитетно перепроверяет токен своим секретом; токен с «demo:true»-подобной
 * подделкой не пройдёт проверку секрета и будет отвергнут backend'ом.
 * Токены governed-контура маршрутизируются на governed (подпись demo-секретом
 * не подтверждается) — доступ к governed-данным из demo-сессии невозможен,
 * и наоборот: governed-контур отвергнет demo-токен (другой секрет).
 *
 * Secret демо-контура читается с PolarFS (demo.env, вне Git) только на сервере
 * и кэшируется на 60с; файл недоступен → маршрут по токену невозможен →
 * governed (fail-closed, как до введения демо-маршрута).
 *
 * WRITE-LOCKDOWN IMPLEMENTATION GATE (§5): self-heal-спавн backend (оба места
 * ниже и SSE-reconnect) выполняется только через ensureBackend() /
 * ensureDemoBackend(), которые при MC_BACKEND_AUTOSTART=0 возвращают false БЕЗ
 * spawn — вызывающему коду возвращается ошибка соединения (502).
 *
 * Особый путь: /api/mc/realtime/** — SSE realtime-стрим (ТЗ 8.13, 5.47).
 * Он отдаётся СТРИМинговым passthrough (upstream.body напрямую, без
 * arrayBuffer-буферизации, без AbortSignal.timeout): буферизация ответа
 * ломает text/event-stream — кадры не доходят до клиента до закрытия потока.
 * Self-heal допустим только ДО начала стрима (пока соединение не открыто).
 */
import crypto from "crypto";
import fs from "fs";
import { NextRequest, NextResponse } from "next/server";
import { ensureBackend, ensureDemoBackend } from "@/lib/backend-supervisor";

const GOVERNED_URL = process.env.MC_BACKEND_URL ?? "http://127.0.0.1:3010";
const DEMO_URL = process.env.MC_DEMO_BACKEND_URL ?? "http://127.0.0.1:3014";
const DEMO_ENV_FILE = process.env.MC_DEMO_ENV_FILE ?? "/tmp/my-project/demo-live/demo.env";
const TIMEOUT_MS = 90_000;
// SSE-соединение живёт до 300с (потом backend закрывает, клиент переподключается)
const SSE_IDLE_TIMEOUT_MS = 320_000;

/** Демо-секрет с 60с кэшем: MC_JWT_SECRET из demo.env (PolarFS, вне Git). */
let demoSecretCache: { value: string; at: number } | null = null;

function getDemoSecret(): string | null {
  const now = Date.now();
  if (demoSecretCache && now - demoSecretCache.at < 60_000) return demoSecretCache.value;
  try {
    const raw = fs.readFileSync(DEMO_ENV_FILE, "utf8");
    const line = raw
      .split("\n")
      .map((l) => l.trim())
      .find((l) => l.startsWith("MC_JWT_SECRET="));
    if (!line) return null;
    const value = line.slice("MC_JWT_SECRET=".length).trim();
    if (!value) return null;
    demoSecretCache = { value, at: now };
    return value;
  } catch {
    return null;
  }
}

function b64urlJson(segment: string): Record<string, unknown> | null {
  try {
    const b64 = segment.replace(/-/g, "+").replace(/_/g, "/");
    return JSON.parse(Buffer.from(b64, "base64").toString("utf8")) as Record<string, unknown>;
  } catch {
    return null;
  }
}

/**
 * Строгая проверка HS256-подписи и exp (без библиотечных зависимостей).
 * Возвращает payload при валидном токене, иначе null. Это решение ТОЛЬКО о
 * маршруте: финальная авторизация — всегда на целевом backend'е.
 */
function verifyHs256(token: string, secret: string): Record<string, unknown> | null {
  const parts = token.split(".");
  if (parts.length !== 3) return null;
  const header = b64urlJson(parts[0]);
  if (!header || header.alg !== "HS256") return null;
  const expected = crypto
    .createHmac("sha256", secret)
    .update(`${parts[0]}.${parts[1]}`)
    .digest();
  const given = Buffer.from(parts[2].replace(/-/g, "+").replace(/_/g, "/"), "base64");
  if (given.length !== expected.length || !crypto.timingSafeEqual(given, expected)) return null;
  const payload = b64urlJson(parts[1]);
  if (!payload) return null;
  if (typeof payload.exp === "number" && payload.exp * 1000 < Date.now()) return null;
  return payload;
}

/**
 * Контур запроса. demo=true только для: (1) явной demo-точки входа
 * /auth/demo; (2) токенов, подписанных demo-секретом. Остальное — governed
 * (дефолт, поведение прежнее). Невалидный/поддельный токен → governed,
 * где backend отвергнет его авторитетно.
 */
function resolveContour(
  path: string[],
  req: NextRequest
): { target: string; isDemo: boolean } {
  if (path[0] === "auth" && path[1] === "demo") {
    return { target: DEMO_URL, isDemo: true };
  }
  const auth = req.headers.get("authorization");
  if (auth?.startsWith("Bearer ")) {
    const secret = getDemoSecret();
    if (secret && verifyHs256(auth.slice(7).trim(), secret)) {
      return { target: DEMO_URL, isDemo: true };
    }
  }
  // Realtime-стрим: opaque-тикет в query — маршрут известен только если тикет
  // был выдан demo-контуром через этот же прокси (см. rememberDemoTicket).
  if (path[0] === "realtime" && path[1] === "stream") {
    const ticket = new URL(req.url).searchParams.get("ticket");
    if (isKnownDemoTicket(ticket)) return { target: DEMO_URL, isDemo: true };
  }
  return { target: GOVERNED_URL, isDemo: false };
}

/** Self-heal ТОЧНО целевого контура (иначе 502 demo-контура поднимал бы governed). */
function ensureTargetBackend(isDemo: boolean): Promise<boolean> {
  return isDemo ? ensureDemoBackend() : ensureBackend();
}

/**
 * Realtime-тикеты (ТЗ 5.47): EventSource не может передать Authorization,
 * поэтому GET /realtime/stream аутентифицируется opaque-тикетом из query.
 * Тикет, выданный demo-контуром (POST /realtime/ticket с demo-токеном),
 * запоминается здесь и следующий stream-запрос с этим тикетом маршрутизируется
 * в demo. Память процесса, TTL 15мин; после рестарта сервера тикет неизвестен →
 * governed → 401 → клиент перевыпускает тикет (self-healing). Opaque-тикет
 * не несет права выбора контура: маршрут демон только для тикетов, ВЫДАННЫХ
 * demo-контуром (что проверяется сервером при выдаче).
 */
const demoRealtimeTickets = new Map<string, number>();
const DEMO_TICKET_TTL_MS = 15 * 60_000;

function rememberDemoTicket(ticket: string): void {
  if (!ticket) return;
  const now = Date.now();
  for (const [k, t] of demoRealtimeTickets) if (now - t > DEMO_TICKET_TTL_MS) demoRealtimeTickets.delete(k);
  demoRealtimeTickets.set(ticket, now);
}

function isKnownDemoTicket(ticket: string | null): boolean {
  if (!ticket) return false;
  const at = demoRealtimeTickets.get(ticket);
  if (!at) return false;
  if (Date.now() - at > DEMO_TICKET_TTL_MS) {
    demoRealtimeTickets.delete(ticket);
    return false;
  }
  return true;
}

async function proxy(req: NextRequest, ctx: { params: Promise<{ path?: string[] }> }) {
  const { path = [] } = await ctx.params;
  // URL.search уже включает ведущий "?" (или пустая строка)
  const search = new URL(req.url).search;
  const { target, isDemo } = resolveContour(path, req);
  const targetUrl = `${target}/api/v1/${path.join("/")}${search}`;

  const headers = new Headers();
  for (const name of [
    "authorization",
    "content-type",
    "accept",
    "accept-language",
    "idempotency-key", // повтор POST без дубля (ТЗ 5.48-5.51, backend IdempotencyMiddleware)
    "x-request-id", // сквозная трассировка (ТЗ 14.10)
    // W18-HARDENING (аудит 2026-12): клиентский IP для per-IP rate limiting.
    // Значение САНЦИОНИРОВАНО границей: платформенный gateway перезаписывает
    // X-Forwarded-For адресом удалённого клиента (spoofing отсечён), поэтому
    // проброс безопасен. Backend доверяет ему только при trusted_proxy_hops>0
    // (правило rightmost-untrusted, W9): demo/pilot/production — 1, governed
    // в песочнице сохраняет 0 (поведение замороженного контура не меняется).
    "x-forwarded-for",
  ]) {
    const value = req.headers.get(name);
    if (value) headers.set(name, value);
  }

  let body: ArrayBuffer | undefined;
  if (req.method !== "GET" && req.method !== "HEAD") {
    body = await req.arrayBuffer();
  }

  // --- SSE realtime (ТЗ 5.47, 8.13): стриминговый passthrough ---
  if (path[0] === "realtime") {
    const openStream = (): Promise<Response | null> =>
      fetch(targetUrl, {
        method: req.method,
        headers,
        cache: "no-store",
        // БЕЗ AbortSignal.timeout: стрим живёт 300с; кастомный idle-таймаут на всякий случай
        signal: AbortSignal.timeout(SSE_IDLE_TIMEOUT_MS),
      }).catch(() => null);

    let upstream = await openStream();
    if (!upstream) {
      // Self-heal ТОЛЬКО до начала стрима: backend не отвечает — поднять и открыть заново
      const revived = await ensureTargetBackend(isDemo);
      if (revived) upstream = await openStream();
    }
    if (!upstream) {
      return NextResponse.json(
        { error: { code: "BACKEND_UNAVAILABLE", message: "Backend unavailable", details: {}, request_id: null } },
        { status: 502 }
      );
    }
    // Ошибки до начала стрима (401 и т.п.) — обычный JSON-passthrough
    if (!upstream.ok || !upstream.body) {
      const text = await upstream.text().catch(() => "");
      return new NextResponse(text, {
        status: upstream.status,
        headers: { "content-type": upstream.headers.get("content-type") ?? "application/json" },
      });
    }
    // Выдача realtime-тикета demo-контуром: запоминаем тикет для маршрутизации
    // последующего GET /realtime/stream?ticket=... (EventSource без заголовков).
    if (isDemo && path[1] === "ticket" && req.method === "POST") {
      const text = await upstream.text().catch(() => "");
      try {
        const ticket = (JSON.parse(text)?.data?.ticket ?? "") as string;
        rememberDemoTicket(ticket);
      } catch {
        /* непарсируемый ответ отдаём как есть */
      }
      return new NextResponse(text, {
        status: upstream.status,
        headers: { "content-type": upstream.headers.get("content-type") ?? "application/json" },
      });
    }
    return new NextResponse(upstream.body, {
      status: upstream.status,
      headers: {
        "content-type": upstream.headers.get("content-type") ?? "text/event-stream",
        "cache-control": "no-cache",
        connection: "keep-alive",
        "x-accel-buffering": "no",
      },
    });
  }

  const forward = async (): Promise<NextResponse> => {
    try {
      const upstream = await fetch(targetUrl, {
        method: req.method,
        headers,
        body,
        cache: "no-store",
        signal: AbortSignal.timeout(TIMEOUT_MS),
      });
      const payload = await upstream.arrayBuffer();
      const outHeaders = new Headers();
      for (const name of ["content-type", "cache-control", "content-disposition", "idempotency-replayed"]) {
        const value = upstream.headers.get(name);
        if (value) outHeaders.set(name, value);
      }
      return new NextResponse(payload, { status: upstream.status, headers: outHeaders });
    } catch (e) {
      const message =
        e instanceof Error && e.name === "TimeoutError" ? "Backend timeout" : "Backend unavailable";
      return NextResponse.json(
        { error: { code: "BACKEND_UNAVAILABLE", message, details: {}, request_id: null } },
        { status: 502 }
      );
    }
  };

  // Self-heal: если backend не отвечает — поднять его и повторить запрос.
  let response = await forward();
  if (response.status === 502) {
    const revived = await ensureTargetBackend(isDemo);
    if (revived) response = await forward();
  }
  return response;
}

export const GET = proxy;
export const POST = proxy;
export const PUT = proxy;
export const PATCH = proxy;
export const DELETE = proxy;

export const dynamic = "force-dynamic";
