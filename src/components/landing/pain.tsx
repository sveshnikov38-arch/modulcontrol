"use client";

import { ArrowDownRight, ArrowRight, FileSpreadsheet, Mail, MessageSquare, BrainCircuit } from "lucide-react";
import { Section, SectionHead, track } from "./primitives";
import { Button } from "@/components/ui/button";

const REALITY = [
  "Требования живут в почте и переписке — к моменту КП полное ТЗ уже не собрать",
  "КП согласовали, потом «немного поправили» — и никто не помнит, какая версия ушла клиенту",
  "Закупка — в отдельной таблице: что заказано, а что в планах, знает только закупщик",
  "Поставили не то или не всё — расхождение обнаруживается на монтаже",
  "Изменение проверяют вручную по закупке, поставке и марже — или не проверяют совсем",
  "Критическое — в голове менеджера: человек недоступен, проект стоит",
];

const TOOLS = [
  { icon: FileSpreadsheet, label: "Excel-таблицы" },
  { icon: Mail, label: "Почта" },
  { icon: MessageSquare, label: "Мессенджеры" },
  { icon: BrainCircuit, label: "Память сотрудников" },
];

const CHAIN = ["Запрос", "КП", "Договор", "Проект", "Закупка", "Поставка", "Выполнение"];

const LOSSES = [
  { title: "Потеря требований", text: "часть ТЗ остаётся в переписке и не попадает ни в КП, ни в закупку" },
  { title: "Ошибки в КП", text: "цена посчитана по устаревшим позициям, маржа выясняется после подписания" },
  { title: "Неконтролируемые изменения", text: "правка спецификации не доходит до закупки и поставки" },
  { title: "Потеря маржи", text: "расходы растут после фиксации цены — заметно это ближе к закрытию" },
  { title: "Недопоставки", text: "«18 из 20» замечают, когда монтажная бригада уже на объекте" },
  { title: "Несогласованные замены", text: "поставщик привёз аналог — никто не утверждал и не проверил совместимость" },
  { title: "Срывы сроков", text: "переделки и ожидания съедят график — план существует отдельно от факта" },
  { title: "Невосстановимая история", text: "почему решили именно так — уже не ответит никто" },
];

export function Pain() {
  return (
    <>
      {/* 2. Знакомая реальность */}
      <Section id="pain" labelledBy="pain-title" className="bg-white">
        <SectionHead
          id="pain-title"
          eyebrow="Знакомо?"
          title="Проект есть. Цепочки, которая его связывает, — нет"
          lead="Технический цикл проходит через людей, таблицы и переписку. Каждый стык — место, где теряется информация."
        />
        <div className="mt-12 grid gap-8 lg:grid-cols-[1.15fr_1fr]">
          <ul className="space-y-3">
            {REALITY.map((r) => (
              <li
                key={r}
                className="flex items-start gap-3 rounded-xl border border-zinc-200 bg-zinc-50 p-4 text-[15px] leading-relaxed text-zinc-700"
              >
                <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-amber-500" aria-hidden />
                {r}
              </li>
            ))}
          </ul>
          <div className="flex flex-col justify-center rounded-2xl border border-zinc-200 bg-zinc-950 p-8 text-white">
            <p className="text-sm font-medium text-zinc-400">
              На самом деле проект «живёт» здесь:
            </p>
            <ul className="mt-6 space-y-4">
              {TOOLS.map((t) => (
                <li key={t.label} className="flex items-center gap-3 text-lg">
                  <t.icon className="h-5 w-5 text-zinc-500" aria-hidden />
                  <span className="text-zinc-300">{t.label}</span>
                </li>
              ))}
            </ul>
            <div className="mt-8 border-t border-zinc-800 pt-6">
              <p className="text-sm leading-relaxed text-zinc-500">
                Запрос → КП → Договор → Проект → Закупка → Поставка → Выполнение —
                формальная цепочка есть. Но соединяют её куски вручную.
              </p>
              <div className="mt-5 flex flex-wrap items-center gap-x-2 gap-y-2 text-sm">
                {CHAIN.map((c, i) => (
                  <span key={c} className="flex items-center gap-2">
                    <span className="rounded-md bg-zinc-800 px-2.5 py-1 text-zinc-300">{c}</span>
                    {i < CHAIN.length - 1 && (
                      <ArrowRight className="h-3.5 w-3.5 text-zinc-600" aria-hidden />
                    )}
                  </span>
                ))}
              </div>
            </div>
          </div>
        </div>
        <div className="mt-10">
          <Button
            variant="outline"
            onClick={() => {
              track("section_cta", { from: "pain" });
              document.getElementById("how")?.scrollIntoView({ behavior: "smooth" });
            }}
          >
            Показать, как это работает
            <ArrowRight className="ml-2 h-4 w-4" />
          </Button>
        </div>
      </Section>

      {/* 3. Что теряет компания */}
      <Section labelledBy="loss-title" className="border-y bg-zinc-50">
        <SectionHead
          id="loss-title"
          eyebrow="Цена отсутствия контроля"
          title="Маленькое расхождение никогда не остаётся маленьким"
          lead="Типовая траектория: расхождение обнаруживается поздно → переделка → задержка → потеря маржи. Каждое звено этой цепочки — деньги и сроки."
        />
        <div className="mt-10 flex flex-wrap items-center gap-3 text-sm font-medium">
          {["Расхождение", "Позднее обнаружение", "Переделка", "Задержка", "Потеря маржи"].map(
            (s, i, arr) => (
              <span key={s} className="flex items-center gap-3">
                <span
                  className={
                    "rounded-lg border px-3.5 py-2 " +
                    (i === arr.length - 1
                      ? "border-red-200 bg-red-50 text-red-700"
                      : "border-amber-200 bg-amber-50 text-amber-800")
                  }
                >
                  {s}
                </span>
                {i < arr.length - 1 && (
                  <ArrowDownRight className="h-4 w-4 text-zinc-400" aria-hidden />
                )}
              </span>
            ),
          )}
        </div>
        <div className="mt-10 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {LOSSES.map((l) => (
            <div
              key={l.title}
              className="rounded-xl border border-zinc-200 bg-white p-5 transition-shadow hover:shadow-md"
            >
              <p className="font-semibold text-zinc-900">{l.title}</p>
              <p className="mt-2 text-sm leading-relaxed text-zinc-600">{l.text}</p>
            </div>
          ))}
        </div>
      </Section>
    </>
  );
}
