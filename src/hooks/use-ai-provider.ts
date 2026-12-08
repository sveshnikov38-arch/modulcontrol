"use client";

/**
 * Фактический AI-провайдер платформы (для подписей в UI).
 * Один запрос на сессию, результат кешируется в модуле.
 */

import { useEffect, useState } from "react";
import { api } from "@/lib/mc-api";

export type AiProviderInfo = { name: string; mode: "mock" | "llm" };

let cached: AiProviderInfo | null = null;
let pending: Promise<AiProviderInfo> | null = null;

async function loadProvider(): Promise<AiProviderInfo> {
  if (cached) return cached;
  if (!pending) {
    pending = api<AiProviderInfo>("/ai/provider")
      .then((info) => {
        cached = info;
        return info;
      })
      .catch(() => ({ name: "mock", mode: "mock" as const }))
      .finally(() => {
        pending = null;
      });
  }
  return pending;
}

/** useAiProvider — {name, mode} | null, пока не загрузлено. */
export function useAiProvider(): AiProviderInfo | null {
  const [info, setInfo] = useState<AiProviderInfo | null>(cached);
  useEffect(() => {
    if (!cached) {
      loadProvider().then(setInfo);
    }
  }, []);
  return info;
}

/** Человекочитаемая подпись источника ответов AI. */
export function aiSourceLabel(info: AiProviderInfo | null): string {
  if (!info) return "AI-провайдер";
  if (info.mode === "mock") return "Mock-провайдер (детерминированный)";
  return `LLM-провайдер (${info.name}), fallback — mock`;
}
