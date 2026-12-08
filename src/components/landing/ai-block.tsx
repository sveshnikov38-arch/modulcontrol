"use client";

import {
  BrainCircuit,
  FileSearch,
  FileText,
  GitPullRequestArrow,
  Lightbulb,
  MessageCircleQuestion,
  ScanSearch,
} from "lucide-react";
import { Section, SectionHead } from "./primitives";

/**
 * AI-позиционирование (LANDING-FINAL-ALIGNMENT §5).
 * Только фактически реализованные роли агентов; human-in-the-loop;
 * провайдер зависит от конфигурации контура (в демо — mock).
 */
const AI_TASKS = [
  {
    icon: FileText,
    title: "Извлечение требований",
    text: "позиции из запроса — с привязкой к документу, странице и версии; нераспознанное помечается честно",
  },
  {
    icon: ScanSearch,
    title: "Анализ документов",
    text: "классификация, структура, сверка версий и источников между документами",
  },
  {
    icon: FileSearch,
    title: "Поиск расхождений",
    text: "кандидаты в расхождения с доказательствами — по циклу SIGNAL → EVIDENCE → IMPACT",
  },
  {
    icon: MessageCircleQuestion,
    title: "Недостающие данные",
    text: "что не хватает для решения — формулируется как вопрос клиенту или поставщику",
  },
  {
    icon: GitPullRequestArrow,
    title: "Анализ влияния изменений",
    text: "черновик расчёта для change request: закупка, поставка, стоимость, сроки — проверяет человек",
  },
  {
    icon: Lightbulb,
    title: "Объяснение выводов",
    text: "каждое заключение — с указанием источников и обоснованием, а не «просто ответ»",
  },
];

export function AiBlock() {
  return (
    <Section labelledBy="ai-title" className="bg-white">
      <SectionHead
        id="ai-title"
        eyebrow="AI-слой"
        title="AI как аналитический помощник — не автономный принимающий решения"
        lead="Агенты готовят материал, подсвечивают риск и объясняют вывод. Решения — за людьми с полномочиями."
      />
      <div className="mt-10 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {AI_TASKS.map((t) => (
          <div
            key={t.title}
            className="rounded-2xl border border-zinc-200 p-5 transition-colors hover:border-emerald-300"
          >
            <div className="flex items-center gap-2.5">
              <span className="flex h-9 w-9 items-center justify-center rounded-lg bg-zinc-950 text-emerald-400">
                <t.icon className="h-4.5 w-4.5" aria-hidden />
              </span>
              <h3 className="text-sm font-semibold text-zinc-950">{t.title}</h3>
            </div>
            <p className="mt-3 text-sm leading-relaxed text-zinc-600">{t.text}</p>
          </div>
        ))}
      </div>

      <div className="mt-8 grid gap-4 lg:grid-cols-2">
        <div className="rounded-2xl border border-emerald-200 bg-emerald-50 p-5">
          <p className="flex items-center gap-2 text-sm font-semibold text-emerald-900">
            <BrainCircuit className="h-4 w-4 shrink-0" aria-hidden />
            Human-in-the-loop
          </p>
          <p className="mt-2 text-sm leading-relaxed text-emerald-900/90">
            AI анализирует и рекомендует: критические бизнес-решения, финансовые
            согласования и разрешённые overrides остаются за ответственными
            пользователями. Автоматические проверки, уведомления и предусмотренные
            workflow выполняются системой самостоятельно.
          </p>
        </div>
        <div className="rounded-2xl border border-zinc-200 bg-zinc-50 p-5">
          <p className="text-sm font-semibold text-zinc-700">Про провайдера — без обещаний</p>
          <p className="mt-2 text-sm leading-relaxed text-zinc-600">
            Доступность конкретного внешнего AI-провайдера (LLM) зависит от
            конфигурации контура и подключения соответствующего сервиса. В
            демонстрационном стенде агентский слой работает в детерминированном
            mock-режиме: проверки честные, языковая интерпретация ограничена.
          </p>
        </div>
      </div>
    </Section>
  );
}
