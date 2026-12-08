"use client";

import { CheckCircle2, MinusCircle } from "lucide-react";
import { Section, SectionHead } from "./primitives";

const FIT = [
  "Технические продажи и проектные поставки оборудования",
  "Каждый проект собирается под запрос конкретного клиента",
  "Есть техническое согласование, спецификация, аналоги",
  "Есть закупки, поставки и (чаще всего) монтаж на объекте",
  "Несколько отделов участвуют в одном заказе",
  "Цена ошибки — маржа, сроки и репутация перед заказчиком",
];

const SITUATIONS = [
  "«Вы получаете сложное ТЗ, и каждый проект собирается заново»",
  "«Продажа заканчивается КП — а дальше ответственность расползается по отделам»",
  "«Изменение в проекте приходится вручную сверять с закупкой, поставкой и маржой»",
];

const NOT_FIT = [
  "Продаёте простые стандартные товары без проектной составляющей",
  "Нет технического согласования и спецификации",
  "Нет закупок и поставок, за которые нужно отвечать",
  "Достаточно обычной CRM — сделки не превращаются в проекты",
];

export function Audience() {
  return (
    <Section labelledBy="audience-title" className="border-y bg-zinc-50">
      <SectionHead
        id="audience-title"
        eyebrow="Для кого это"
        title="Система для тех, кто отвечает за поставку целиком"
        lead="Не отрасль определяет — определяет форма работы: запрос, согласование, спецификация, закупка, поставка, результат."
      />
      <div className="mt-10 grid gap-6 lg:grid-cols-2">
        <div className="rounded-2xl border border-zinc-200 bg-white p-6 sm:p-8">
          <p className="text-xs font-semibold uppercase tracking-wider text-emerald-600">
            Вам подойдёт, если
          </p>
          <ul className="mt-4 space-y-3">
            {FIT.map((f) => (
              <li key={f} className="flex items-start gap-3 text-[15px] text-zinc-700">
                <CheckCircle2 className="mt-0.5 h-5 w-5 shrink-0 text-emerald-500" aria-hidden />
                {f}
              </li>
            ))}
          </ul>
          <div className="mt-6 space-y-2 border-t border-zinc-100 pt-5">
            {SITUATIONS.map((s) => (
              <p key={s} className="text-sm italic text-zinc-500">
                {s}
              </p>
            ))}
          </div>
        </div>
        <div className="rounded-2xl border border-zinc-200 bg-zinc-100/60 p-6 sm:p-8">
          <p className="text-xs font-semibold uppercase tracking-wider text-zinc-500">
            MODULCONTROL вам не нужен, если
          </p>
          <ul className="mt-4 space-y-3">
            {NOT_FIT.map((f) => (
              <li key={f} className="flex items-start gap-3 text-[15px] text-zinc-600">
                <MinusCircle className="mt-0.5 h-5 w-5 shrink-0 text-zinc-400" aria-hidden />
                {f}
              </li>
            ))}
          </ul>
          <p className="mt-6 rounded-xl border border-zinc-200 bg-white p-4 text-sm leading-relaxed text-zinc-600">
            Это честный фильтр, а не скромность: система создаёт ценность там, где
            цикл сложный. В простых продажах она будет лишней.
          </p>
        </div>
      </div>
    </Section>
  );
}
