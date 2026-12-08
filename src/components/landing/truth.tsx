"use client";

import { ArrowRight, CheckCircle2, CircleDashed } from "lucide-react";
import { Chip, Section, SectionHead } from "./primitives";

const STATUSES: { label: string; meaning: string; tone: "ok" | "neutral" | "risk" | "warn" }[] = [
  { label: "Согласовано", meaning: "решение зафиксировано человеком", tone: "ok" },
  { label: "Запланировано", meaning: "есть план, факта ещё нет", tone: "neutral" },
  { label: "Заказано", meaning: "поставщику подтверждено", tone: "neutral" },
  { label: "Поставлено", meaning: "принято по документам", tone: "ok" },
  { label: "Установлено", meaning: "на объекте, с серийными номерами", tone: "ok" },
  { label: "Изменено", meaning: "новая версия уже в силе", tone: "warn" },
  { label: "Конфликт", meaning: "источники противоречат друг другу", tone: "risk" },
  { label: "Недостаточно данных", meaning: "система не догадывается — честно помечает", tone: "warn" },
];

export function Truth() {
  return (
    <Section id="truth" labelledBy="truth-title" className="bg-white">
      <SectionHead
        id="truth-title"
        eyebrow="Project Truth"
        title="Ключевые значения проекта имеют статус, а не «чью-то версию»"
        lead="Что согласовано, что запланировано, что заказано, что поставлено, что установлено, что изменилось — и где данные противоречат друг другу. Система показывает состояние факта, а не последнюю правку. Версии документов сравниваются построчно: что изменилось между версиями спецификации — видно в системе, а не «два файла в переписке»."
      />
      <div className="mt-10 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {STATUSES.map((s) => (
          <div
            key={s.label}
            className="rounded-xl border border-zinc-200 bg-zinc-50 p-4 transition-colors hover:border-zinc-300"
          >
            <Chip tone={s.tone}>
              {s.tone === "risk" ? (
                <CircleDashed className="h-3 w-3" aria-hidden />
              ) : (
                <CheckCircle2 className="h-3 w-3" aria-hidden />
              )}
              {s.label}
            </Chip>
            <p className="mt-2.5 text-sm leading-snug text-zinc-600">{s.meaning}</p>
          </div>
        ))}
      </div>

      <div className="mt-10 grid gap-6 rounded-2xl border border-zinc-200 bg-zinc-950 p-6 text-white sm:p-8 lg:grid-cols-[1fr_auto_1fr] lg:items-center">
        <div className="rounded-xl border border-zinc-800 bg-zinc-900/80 p-5">
          <p className="text-xs font-semibold uppercase tracking-wider text-zinc-500">
            Источник: договор
          </p>
          <p className="mt-2 text-2xl font-bold tracking-tight">1 040 000 ₽</p>
          <p className="mt-1 text-sm text-zinc-500">подписанная сумма поставки</p>
        </div>
        <div className="flex items-center justify-center">
          <span className="flex h-11 w-11 items-center justify-center rounded-full border border-red-500/40 bg-red-500/10">
            <ArrowRight className="h-5 w-5 rotate-90 text-red-400 lg:rotate-0" aria-hidden />
          </span>
        </div>
        <div className="rounded-xl border border-zinc-800 bg-zinc-900/80 p-5">
          <p className="text-xs font-semibold uppercase tracking-wider text-zinc-500">
            Источник: спецификация
          </p>
          <p className="mt-2 text-2xl font-bold tracking-tight">1 120 000 ₽</p>
          <p className="mt-1 text-sm text-zinc-500">текущая сумма поставки</p>
        </div>
        <div className="lg:col-span-3">
          <div className="flex flex-wrap items-center gap-3 rounded-xl border border-red-500/30 bg-red-500/[0.08] p-4">
            <Chip tone="risk" dark>
              CONFLICT
            </Chip>
            <p className="text-sm leading-relaxed text-zinc-300">
              Расхождение 80 000 ₽ между договором и спецификацией —{" "}
              <span className="font-medium text-white">
                не спрятано в глубинах таблицы, а показано с источниками
              </span>{" "}
              и блокирует закрытие проекта, пока не разрешено человеком.
            </p>
          </div>
        </div>
      </div>
    </Section>
  );
}
