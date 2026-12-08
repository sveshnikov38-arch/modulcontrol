/**
 * OpenAI-совместимый LLM-шлюз: POST /api/ai/v1/chat/completions
 *
 * FastAPI backend (MODULCONTROL) вызывает этот endpoint как OpenAI-compatible
 * провайдер (AI_PROVIDER=openai-compatible, AI_BASE_URL=http://127.0.0.1:3000/api/ai/v1),
 * а здесь запрос исполняется через z-ai-web-dev-sdk (серверный LLM песочницы).
 * Схема ответа — совместимая с OpenAI Chat Completions: choices[0].message.content.
 *
 * Endpoint доступен только с localhost (backend), внешние запросы отклоняются.
 */
import { NextRequest, NextResponse } from "next/server";

export const dynamic = "force-dynamic";
export const maxDuration = 120;

interface ChatMessage {
  role: string;
  content: string;
}

function localOnly(req: NextRequest): { ok: boolean; peer: string } {
  // За прокси-шлюзом x-forwarded-for присутствует с внешним IP; loopback — пропускать.
  const xff = req.headers.get("x-forwarded-for") ?? "";
  const first = xff.split(",")[0]?.trim() ?? "";
  if (!first) return { ok: true, peer: "(no xff)" };
  const loopback = /^(127\.|::1|::ffff:127\.|localhost)/.test(first);
  return { ok: loopback, peer: first };
}

/** Извлечь JSON-блок из ответа модели: срезает ```-фенсеры и prose вокруг {...} / [...]. */
function extractJsonBlock(text: string): string {
  const trimmed = text.trim();
  const fenced = trimmed.match(/```(?:json)?\s*([\s\S]*?)```/i);
  const body = fenced ? fenced[1].trim() : trimmed;
  const firstObj = body.indexOf("{");
  const firstArr = body.indexOf("[");
  const start = firstObj === -1 ? firstArr : firstArr === -1 ? firstObj : Math.min(firstObj, firstArr);
  if (start === -1) return body;
  const endObj = body.lastIndexOf("}");
  const endArr = body.lastIndexOf("]");
  const end = Math.max(endObj, endArr);
  return end > start ? body.slice(start, end + 1) : body;
}

export async function POST(req: NextRequest) {
  const gate = localOnly(req);
  if (!gate.ok) {
    console.warn("[ai-gateway] rejected non-local call from:", gate.peer);
    return NextResponse.json(
      { error: { message: `Forbidden: local LLM gateway (peer=${gate.peer})`, code: "FORBIDDEN" } },
      { status: 403 }
    );
  }

  let body: {
    model?: string;
    messages?: ChatMessage[];
    temperature?: number;
    response_format?: { type?: string };
  };
  try {
    body = await req.json();
  } catch {
    return NextResponse.json({ error: { message: "Invalid JSON body", code: "BAD_REQUEST" } }, { status: 400 });
  }

  const messages = Array.isArray(body.messages) ? body.messages : [];
  if (!messages.length) {
    return NextResponse.json({ error: { message: "messages required", code: "BAD_REQUEST" } }, { status: 400 });
  }

  const system = messages.find((m) => m.role === "system")?.content ?? "";
  const user = messages.filter((m) => m.role !== "system").map((m) => m.content).join("\n\n") || "";

  try {
    const { default: ZAI } = await import("z-ai-web-dev-sdk");
    const zai = await ZAI.create();

    const wantsJson = body.response_format?.type === "json_object";
    const systemContent = wantsJson && system
      ? `${system}\n\nВАЖНО: ответь строго валидным JSON-объектом без markdown-обёрток.`
      : system;

    const completion = await zai.chat.completions.create({
      messages: [
        ...(systemContent ? [{ role: "assistant" as const, content: systemContent }] : []),
        { role: "user" as const, content: user },
      ],
      thinking: { type: "disabled" },
    });

    const raw = completion.choices[0]?.message?.content ?? "";
    if (!raw) {
      return NextResponse.json(
        { error: { message: "Empty LLM response", code: "EMPTY_RESPONSE", type: "server_error" } },
        { status: 502 }
      );
    }

    // Модели иногда оборачивают JSON в ```json-фенсеры — извлекаем чистый JSON.
    const content = wantsJson ? extractJsonBlock(raw) : raw;

    // Упрощённый подсчёт токенов (~4 символа/токен) — достаточен для логов ai_runs.
    const promptTokens = Math.ceil((system.length + user.length) / 4);
    const completionTokens = Math.ceil(content.length / 4);

    return NextResponse.json({
      id: `chatcmpl-local-${Date.now()}`,
      object: "chat.completion",
      created: Math.floor(Date.now() / 1000),
      model: body.model ?? "zai-local",
      choices: [{ index: 0, message: { role: "assistant", content }, finish_reason: "stop" }],
      usage: { prompt_tokens: promptTokens, completion_tokens: completionTokens, total_tokens: promptTokens + completionTokens },
    });
  } catch (e) {
    const message = e instanceof Error ? e.message : String(e);
    console.error("[ai-gateway] LLM error:", message);
    return NextResponse.json(
      { error: { message: `LLM unavailable: ${message}`, code: "LLM_UNAVAILABLE", type: "server_error" } },
      { status: 502 }
    );
  }
}
