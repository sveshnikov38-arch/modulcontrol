"use client";

import { cn } from "@/lib/utils";

/**
 * Landing-local analytics: событие уходит в window.dataLayer (если он есть)
 * и в console.debug. Внешние сервисы не подключаются, зависимостей нет.
 */
export function track(event: string, props?: Record<string, string | number>) {
  try {
    const w = window as unknown as { dataLayer?: Array<Record<string, unknown>> };
    w.dataLayer = w.dataLayer ?? [];
    w.dataLayer.push({ event, ...props });
    if (process.env.NODE_ENV === "development") {
      console.debug("[landing]", event, props ?? {});
    }
  } catch {
    /* аналитика не должна ломать рендер */
  }
}

export function Section({
  id,
  className,
  labelledBy,
  children,
}: {
  id?: string;
  className?: string;
  labelledBy?: string;
  children: React.ReactNode;
}) {
  return (
    <section id={id} aria-labelledby={labelledBy} className={className}>
      <div className="mx-auto max-w-7xl px-4 py-20 sm:px-6 lg:py-28">{children}</div>
    </section>
  );
}

export function SectionHead({
  id,
  eyebrow,
  title,
  lead,
  dark,
  center,
}: {
  id?: string;
  eyebrow: string;
  title: React.ReactNode;
  lead?: React.ReactNode;
  dark?: boolean;
  center?: boolean;
}) {
  return (
    <div className={cn("max-w-3xl", center && "mx-auto text-center")}>
      <p
        className={cn(
          "text-xs font-semibold uppercase tracking-[0.2em]",
          dark ? "text-emerald-400" : "text-emerald-600",
        )}
      >
        {eyebrow}
      </p>
      <h2
        id={id}
        className={cn(
          "mt-4 text-3xl font-bold tracking-tight sm:text-4xl",
          dark ? "text-white" : "text-zinc-950",
        )}
      >
        {title}
      </h2>
      {lead ? (
        <p className={cn("mt-4 text-lg leading-relaxed", dark ? "text-zinc-400" : "text-zinc-600")}>
          {lead}
        </p>
      ) : null}
    </div>
  );
}

type Tone = "ok" | "warn" | "risk" | "neutral" | "info";

const TONE_STYLES: Record<Tone, string> = {
  ok: "border-emerald-500/30 bg-emerald-500/10 text-emerald-400",
  warn: "border-amber-500/30 bg-amber-500/10 text-amber-400",
  risk: "border-red-500/30 bg-red-500/10 text-red-400",
  neutral: "border-zinc-500/30 bg-zinc-500/10 text-zinc-400",
  info: "border-zinc-700 bg-zinc-800 text-zinc-300",
};

const TONE_STYLES_LIGHT: Record<Tone, string> = {
  ok: "border-emerald-200 bg-emerald-50 text-emerald-700",
  warn: "border-amber-200 bg-amber-50 text-amber-700",
  risk: "border-red-200 bg-red-50 text-red-700",
  neutral: "border-zinc-200 bg-zinc-100 text-zinc-600",
  info: "border-zinc-200 bg-white text-zinc-700",
};

export function Chip({
  tone = "neutral",
  dark,
  children,
  className,
}: {
  tone?: Tone;
  dark?: boolean;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2.5 py-0.5 text-xs font-medium",
        dark ? TONE_STYLES[tone] : TONE_STYLES_LIGHT[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}
