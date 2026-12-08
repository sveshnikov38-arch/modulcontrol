"use client";

import { ArrowRight, ClipboardList, FileSearch, GitPullRequestArrow, PackagePlus, Wallet } from "lucide-react";
import { Chip, Section, SectionHead } from "./primitives";

const IMPACT_POINTS = [
  {
    icon: PackagePlus,
    title: "Закупочное влияние",
    text: "сколько и чего докупить, у каких поставщиков, как это ложится на текущие заказы",
  },
  {
    icon: ClipboardList,
    title: "Поставочное влияние",
    text: "что меняется в ожидаемых поставках и потребности монтажа",
  },
  {
    icon: Wallet,
    title: "Стоимость и маржа",
    text: "деньги: как изменится стоимость проекта и маржа — до применения изменения",
  },
  {
    icon: FileSearch,
    title: "Сроки и риски",
    text: "что происходит с графиком и где появляется новый риск",
  },
];

const WORKFLOW = [
  "Change Request",
  "Анализ влияния",
  "Решение (approve)",
  "Применение",
  "Новая спецификация",
  "Обновлённая потребность",
];

export function Impact() {
  return (
    <Section labelledBy="impact-title" className="border-y bg-zinc-50">
      <SectionHead
        id="impact-title"
        eyebrow="Change Impact"
        title="Изменение сначала анализируется — и только потом применяется"
        lead="Самый дорогой тип сюрприза в проектных поставках — изменение, которое «тихо» внесли в спецификацию и забыли провести через закупку, поставку и финансы."
      />

      <div className="mt-12 grid gap-10 lg:grid-cols-[1fr_1.1fr] lg:items-center">
        <div className="rounded-2xl border border-zinc-200 bg-white p-6 sm:p-8">
          <Chip tone="warn">
            <GitPullRequestArrow className="h-3.5 w-3.5" aria-hidden />
            Change Request · пример
          </Chip>
          <p className="mt-4 text-xl font-bold tracking-tight text-zinc-950">
            «Позиция X: 10 → 14 единиц»
          </p>
          <p className="mt-2 text-sm leading-relaxed text-zinc-600">
            Казалось бы, обычная правка. Без системы она живёт как сообщение в
            чате и правка в файле — а всплывает на монтаже.
          </p>
          <div className="mt-6 space-y-3">
            {IMPACT_POINTS.map((p) => (
              <div key={p.title} className="flex items-start gap-3.5">
                <span className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-zinc-950 text-emerald-400">
                  <p.icon className="h-4.5 w-4.5" aria-hidden />
                </span>
                <div>
                  <p className="text-sm font-semibold text-zinc-900">{p.title}</p>
                  <p className="mt-0.5 text-sm leading-relaxed text-zinc-600">{p.text}</p>
                </div>
              </div>
            ))}
          </div>
        </div>

        <div>
          <p className="text-sm font-semibold uppercase tracking-wider text-zinc-400">
            Контролируемый workflow изменения
          </p>
          <ol className="mt-5 space-y-2.5">
            {WORKFLOW.map((w, i) => (
              <li key={w} className="flex items-center gap-3.5">
                <span
                  className={
                    "flex h-8 w-8 shrink-0 items-center justify-center rounded-full font-mono text-xs font-bold " +
                    (i === 1
                      ? "bg-emerald-600 text-white"
                      : "border border-zinc-300 bg-white text-zinc-600")
                  }
                >
                  {i + 1}
                </span>
                <span
                  className={
                    "text-[15px] " +
                    (i === 1 ? "font-semibold text-zinc-950" : "text-zinc-700")
                  }
                >
                  {w}
                </span>
                {i < WORKFLOW.length - 1 && (
                  <ArrowRight className="ml-auto h-4 w-4 shrink-0 text-zinc-300" aria-hidden />
                )}
              </li>
            ))}
          </ol>
          <div className="mt-6 rounded-xl border border-emerald-200 bg-emerald-50 p-4">
            <p className="text-sm leading-relaxed text-emerald-900">
              Ключевое:{" "}
              <span className="font-semibold">
                влияние в деньгах видно до применения изменения
              </span>
              . Решение принимает человек с полными последствиями на экране — а не
              тот, кто последним отредактировал таблицу.
            </p>
          </div>
        </div>
      </div>
    </Section>
  );
}
