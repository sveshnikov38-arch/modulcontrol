"use client";

import { Ban, ShieldCheck } from "lucide-react";
import { Section, SectionHead } from "./primitives";

const GATES = [
  {
    name: "Margin Guard",
    checks: "Маржа КП против порога организации",
    without: "КП с «тонкой» маржой уходит клиенту — узнают по итогам квартала",
    inSystem:
      "КП ниже порога не уходит: требуется решение FINANCIAL / OWNER — с причиной, в аудите. Согласование не зависает: SLA-таймер и эскалация по сроку",
  },
  {
    name: "Quote Send Check",
    checks: "Критические условия перед отправкой клиенту",
    without: "«Кажется, мы всё учли» — и уезжает не та версия или не полный состав",
    inSystem:
      "Отправка только с закрытым чеклистом; версия фиксируется при согласовании",
  },
  {
    name: "Procurement Gate",
    checks: "Путь от потребности до заказа поставщику",
    without: "Заказ оформлен «по звонку» — мимо согласования и бюджета",
    inSystem:
      "Заказ создаётся только из согласованной заявки; обход статусной машины закрыт",
  },
  {
    name: "Delivery Audit",
    checks: "Факт поставки против потребности и спецификации",
    without: "Склад принял «примерно то» — расхождение всплывёт на монтаже",
    inSystem:
      "Недопоставка, пересорт и несогласованная замена фиксируются как расхождение — автоматически",
  },
  {
    name: "Material Gates",
    checks: "Готовность материалов к этапу монтажа",
    without: "Бригада на объекте, материалов нет — простой и перенос сроков",
    inSystem:
      "Монтаж не начнётся без подтверждённого материала; материалы приходят из складского учёта — оприходованные остатки и резервы по проекту; превышение — только осознанный override",
  },
  {
    name: "Closure Gate",
    checks: "Открытые блокеры перед закрытием проекта",
    without: "Проект «закрыт», а незакрытые проблемы переданы следующему поколению",
    inSystem:
      "Закрытие с блокерами невозможно без причины по каждому — и все они видны",
  },
];

export function Gates() {
  return (
    <Section id="gates" labelledBy="gates-title" className="bg-zinc-950 text-white">
      <SectionHead
        id="gates-title"
        eyebrow="Контроль вместо «заборов после»"
        title="Моменты, где система не даёт ошибке пройти"
        lead="MODULCONTROL контролирует не только данные — система контролирует критические решения. Ворота встроены в сами переходы процесса."
        dark
      />
      <div className="mt-12 grid gap-4 md:grid-cols-2 lg:grid-cols-3">
        {GATES.map((g) => (
          <article
            key={g.name}
            className="flex flex-col rounded-2xl border border-zinc-800 bg-zinc-900/70 p-6 transition-colors hover:border-zinc-600"
          >
            <div className="flex items-center gap-2.5">
              <span className="flex h-9 w-9 items-center justify-center rounded-lg bg-emerald-500/10 text-emerald-400">
                <ShieldCheck className="h-5 w-5" aria-hidden />
              </span>
              <h3 className="text-base font-semibold text-white">{g.name}</h3>
            </div>
            <p className="mt-4 text-xs font-semibold uppercase tracking-wider text-zinc-500">
              Проверяет
            </p>
            <p className="mt-1 text-sm leading-relaxed text-zinc-300">{g.checks}</p>
            <p className="mt-4 flex items-start gap-2 text-xs font-semibold uppercase tracking-wider text-zinc-600">
              <Ban className="mt-0.5 h-3.5 w-3.5 shrink-0 text-red-400/70" aria-hidden />
              Без системы
            </p>
            <p className="mt-1 text-sm leading-relaxed text-zinc-500">{g.without}</p>
            <div className="mt-4 rounded-lg border border-emerald-500/20 bg-emerald-500/[0.07] p-3.5">
              <p className="text-xs font-semibold uppercase tracking-wider text-emerald-400">
                В MODULCONTROL
              </p>
              <p className="mt-1 text-sm leading-relaxed text-zinc-200">{g.inSystem}</p>
            </div>
          </article>
        ))}
      </div>
    </Section>
  );
}
