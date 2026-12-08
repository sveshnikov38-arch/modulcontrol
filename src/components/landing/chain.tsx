"use client";

import { ShieldCheck } from "lucide-react";
import { Section, SectionHead } from "./primitives";

type Contour = {
  title: string;
  chain: string[];
  happens: string;
  controls: string;
  visible: string;
};

const CONTOURS: Contour[] = [
  {
    title: "Коммерческое решение",
    chain: ["Запрос", "Требования", "Подбор", "КП", "Маржа"],
    happens:
      "Запрос фиксируется как документ с версиями; позиции извлекаются и подтверждаются человеком, сопоставляются с каталогом; КП собирается из подтверждённых требований и согласуется по марже.",
    controls:
      "Происхождение каждой позиции требования; варианты подбора — совпадение, аналог, конфликт — подтверждает человек; Margin Guard и pre-send checklist: КП не уходит без решения по марже и закрытого чеклиста; согласования идут с SLA-контролем — задача не зависает, по сроку поднимается эскалация.",
    visible:
      "Потерянные и «придуманные» требования, молчаливые подмены позиций, отправка КП с проблемной маржой.",
  },
  {
    title: "Обязательства и поставка",
    chain: ["Договор", "Базлайн", "Спецификация", "Закупка", "Поставка", "Склад"],
    happens:
      "Договор создаётся из согласованного КП, из договора — проект с базлайном. Спецификация версионируется, изменения проходят только через change request. Потребность превращается в заявку, после согласования — в заказ; приёмка сверяется с потребностью. Принятая поставка оприходуется на склад: остатки и резервы под проект видны до выдачи материалов на объект.",
    controls:
      "Суммы договора — источник истины на весь жизненный цикл; базлайн — точка отсчёта всех отклонений; единственный путь к заказу — через согласованную заявку; Delivery Audit фиксирует недопоставку, пересорт и несогласованные замены; складской учёт связывает приёмку с остатками: принято → оприходовано → зарезервировано под проект.",
    visible:
      "Расхождение КП и договора, заказ в обход согласования, недопоставка, «тихо» принятая складом, расхождение между оприходованным и зарезервированным.",
  },
  {
    title: "Выполнение и результат",
    chain: ["Материалы", "Выполнение", "Акты", "Закрытие", "Финрезультат"],
    happens:
      "Монтаж по пакетам работ, верификация выполненного; акт создаёт системную выручку; handover и закрытие с финансовым итогом — плановая маржа против текущей.",
    controls:
      "Material gates: этап не начнётся без подтверждённого материала на объекте; текущая маржа пересчитывается по единой формуле; Closure gates: закрытие с блокерами — только через осознанное решение с причинами.",
    visible:
      "Монтаж без материала, отклонение маржи от базлайна с причинами, «чистое» закрытие с похороненными проблемами.",
  },
];

export function Chain() {
  return (
    <Section id="how" labelledBy="how-title" className="bg-white">
      <SectionHead
        id="how-title"
        eyebrow="Как это работает"
        title="Одна цепочка вместо десяти несвязанных процессов"
        lead="Три контура закрывают путь от запроса до финансового результата. В каждом видно: что происходит, что контролирует MODULCONTROL и какое расхождение становится видимым. Детально цепочка разобрана в сценарии ниже."
      />
      <ol className="mt-12 space-y-6">
        {CONTOURS.map((c, i) => (
          <li
            key={c.title}
            className="grid gap-5 rounded-2xl border border-zinc-200 bg-white p-5 transition-colors hover:border-emerald-300 hover:shadow-sm sm:p-6 lg:grid-cols-[minmax(0,15rem)_1fr] lg:gap-8"
          >
            <div className="lg:pt-1">
              <div className="flex items-center gap-3">
                <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-zinc-950 font-mono text-sm font-bold text-emerald-400">
                  {String(i + 1).padStart(2, "0")}
                </span>
                <p className="text-base font-semibold text-zinc-950">{c.title}</p>
              </div>
              <div className="mt-4 flex flex-wrap gap-1.5">
                {c.chain.map((s, j) => (
                  <span key={s} className="flex items-center gap-1">
                    <span className="rounded-md bg-zinc-100 px-2 py-1 text-xs font-medium text-zinc-600">
                      {s}
                    </span>
                    {j < c.chain.length - 1 && (
                      <span className="text-zinc-300" aria-hidden>
                        →
                      </span>
                    )}
                  </span>
                ))}
              </div>
            </div>
            <div className="grid gap-5 md:grid-cols-3 md:gap-6">
              <div>
                <p className="text-xs font-semibold uppercase tracking-wider text-zinc-400">
                  Что происходит
                </p>
                <p className="mt-1.5 text-sm leading-relaxed text-zinc-700">{c.happens}</p>
              </div>
              <div>
                <p className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-emerald-600">
                  <ShieldCheck className="h-3.5 w-3.5 shrink-0" aria-hidden />
                  Что контролирует MODULCONTROL
                </p>
                <p className="mt-1.5 text-sm leading-relaxed text-zinc-700">{c.controls}</p>
              </div>
              <div>
                <p className="text-xs font-semibold uppercase tracking-wider text-zinc-400">
                  Какое расхождение становится видимым
                </p>
                <p className="mt-1.5 text-sm leading-relaxed text-zinc-500">{c.visible}</p>
              </div>
            </div>
          </li>
        ))}
      </ol>
    </Section>
  );
}
