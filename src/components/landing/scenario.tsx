"use client";

import { useState } from "react";
import { ArrowRight, ChevronLeft, ChevronRight, ShieldCheck } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Chip, Section, track } from "./primitives";
import { cn } from "@/lib/utils";

type Step = {
  stage: string;
  story: string;
  system: string[];
  outcome: { label: string; tone: "ok" | "warn" | "risk" };
};

const STEPS: Step[] = [
  {
    stage: "Технический запрос",
    story:
      "Клиент прислал запрос поставки оборудования с монтажом — таблицей XLSX. Запрос регистрируется как RFQ с документом и версией.",
    system: [
      "Позиции извлечены из таблицы — каждая с привязкой к документу и версии",
      "Нераспознанные позиции внесены вручную и честно помечены ручным вводом",
      "Вопросы по запросу зафиксированы для уточнения у клиента",
    ],
    outcome: { label: "Требования с источниками", tone: "ok" },
  },
  {
    stage: "КП и Margin Guard",
    story:
      "КП собрано из подтверждённых требований и подобранных позиций каталога. Перед отправкой выясняется: маржа ниже порога 18%.",
    system: [
      "Margin Guard блокирует отправку — проблемная маржа не уходит клиенту незаметно",
      "Согласование LOW_MARGIN уходит финансовому руководителю",
      "Решение принято как margin.override — с причиной и автором в аудите",
    ],
    outcome: { label: "Осознанное решение по марже", tone: "warn" },
  },
  {
    stage: "Договор → Проект → Базлайн",
    story:
      "КП принято. Договор создаётся из согласованной версии, из договора — проект. Фиксируется базлайн: плановая маржа и сроки.",
    system: [
      "Суммы договора зафиксированы как источник истины",
      "Базлайн — точка отсчёта для всех будущих отклонений",
      "Связи КП ↔ договор ↔ проект сохранены в Project Truth",
    ],
    outcome: { label: "План зафиксирован", tone: "ok" },
  },
  {
    stage: "Спецификация и закупка",
    story:
      "Спецификация превращается в потребность, потребность — в заявки на закупку. Закупщик согласует и заказывает у поставщика.",
    system: [
      "Заказ создаётся только из согласованной заявки — обход статусной машины закрыт",
      "Попытка оформить заказ мимо согласования отклоняется системой",
      "Покрытие потребности поставками отслеживается по каждой позиции",
    ],
    outcome: { label: "Закупка без байпасов", tone: "ok" },
  },
  {
    stage: "Поставка и приёмка",
    story:
      "Поставка пришла — но не вся. Приёмка сверяется с потребностью: 18 из 20 единиц.",
    system: [
      "Недопоставка зафиксирована как расхождение delivery audit",
      "Issue создан автоматически — с привязкой к позиции и заказу",
      "«Тихое принятие» невозможно: расхождение видно руководителю",
    ],
    outcome: { label: "Расхождение поймано", tone: "risk" },
  },
  {
    stage: "Изменение",
    story:
      "Клиент просит изменить объём: позиция 10 → 14 единиц. Раньше это было правкой в таблице и перепиской на три дня.",
    system: [
      "Change Request → анализ влияния: закупка, поставка, стоимость, маржа",
      "Влияние в деньгах показано до применения изменения",
      "После решения — новая версия спецификации и точечная перегенерация потребности",
    ],
    outcome: { label: "Изменение управляемо", tone: "warn" },
  },
  {
    stage: "Монтаж и акт",
    story:
      "Материалы на объекте, бригада приступает. Работы верифицируются, подписывается акт.",
    system: [
      "Material gate: монтаж не начался бы без подтверждённого материала",
      "Акт создаёт системную выручку — финансовая картина обновляется сама",
      "Текущая маржа проекта пересчитана по единой формуле",
    ],
    outcome: { label: "Финансы актуальны", tone: "ok" },
  },
  {
    stage: "Закрытие",
    story:
      "Пора закрывать проект. Но система показывает: договор и спецификация расходятся — 1 040 000 ₽ против 1 120 000 ₽.",
    system: [
      "Closure gate отклоняет закрытие со структурным списком блокеров",
      "Конфликт источников виден и не может быть «потерян»",
      "После разрешения конфликта проект закрыт — каждое решение в аудите",
    ],
    outcome: { label: "Чистое закрытие", tone: "ok" },
  },
];

export function Scenario() {
  const [step, setStep] = useState(0);
  const current = STEPS[step];

  const go = (next: number) => {
    const clamped = Math.max(0, Math.min(STEPS.length - 1, next));
    setStep(clamped);
    track("scenario_step", { step: clamped + 1, stage: STEPS[clamped].stage });
  };

  return (
    <Section id="scenario" labelledBy="scenario-title" className="bg-zinc-950 text-white">
      <div className="mx-auto max-w-4xl">
        <p className="text-xs font-semibold uppercase tracking-[0.2em] text-emerald-400">
          Реальный сценарий
        </p>
        <h2
          id="scenario-title"
          className="mt-4 text-3xl font-bold tracking-tight sm:text-4xl"
        >
          Вот проект. Смотрите, что делает система
        </h2>
        <p className="mt-4 text-lg leading-relaxed text-zinc-400">
          Полный цикл «Техническая поставка под ключ» — тот же, на котором система
          проходит контрольный прогон. Пролистайте шаги.
        </p>

        {/* Step chips */}
        <div className="mt-8 flex flex-wrap gap-2" role="tablist" aria-label="Шаги сценария">
          {STEPS.map((s, i) => (
            <button
              key={s.stage}
              type="button"
              role="tab"
              aria-selected={i === step}
              onClick={() => go(i)}
              className={cn(
                "rounded-full border px-3.5 py-1.5 text-xs font-medium transition-colors",
                i === step
                  ? "border-emerald-500 bg-emerald-500/15 text-emerald-300"
                  : "border-zinc-800 text-zinc-500 hover:border-zinc-600 hover:text-zinc-300",
              )}
            >
              {i + 1}. {s.stage}
            </button>
          ))}
        </div>

        {/* Step card */}
        <div className="mt-6 rounded-2xl border border-zinc-800 bg-zinc-900/70 p-6 sm:p-8" aria-live="polite">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="font-mono text-xs uppercase tracking-widest text-zinc-500">
              Шаг {step + 1} из {STEPS.length}
            </p>
            <Chip tone={current.outcome.tone} dark>
              <ShieldCheck className="h-3 w-3" aria-hidden />
              {current.outcome.label}
            </Chip>
          </div>
          <h3 className="mt-3 text-xl font-bold tracking-tight sm:text-2xl">
            {current.stage}
          </h3>
          <p className="mt-3 text-[15px] leading-relaxed text-zinc-300">{current.story}</p>
          <ul className="mt-6 space-y-2.5 border-t border-zinc-800 pt-6">
            {current.system.map((s) => (
              <li key={s} className="flex items-start gap-3 text-sm leading-relaxed text-zinc-400">
                <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-emerald-500" aria-hidden />
                {s}
              </li>
            ))}
          </ul>
        </div>

        {/* Controls */}
        <div className="mt-6 flex items-center justify-between gap-4">
          <Button
            variant="outline"
            onClick={() => go(step - 1)}
            disabled={step === 0}
            className="border-zinc-700 bg-transparent text-white hover:bg-zinc-800 hover:text-white disabled:opacity-40"
          >
            <ChevronLeft className="mr-1 h-4 w-4" aria-hidden /> Назад
          </Button>
          <div className="hidden gap-1.5 sm:flex" aria-hidden>
            {STEPS.map((_, i) => (
              <span
                key={i}
                className={cn(
                  "h-1.5 rounded-full transition-all",
                  i === step ? "w-7 bg-emerald-500" : "w-3 bg-zinc-700",
                )}
              />
            ))}
          </div>
          {step < STEPS.length - 1 ? (
            <Button
              onClick={() => go(step + 1)}
              className="bg-emerald-500 text-zinc-950 hover:bg-emerald-400"
            >
              Дальше <ChevronRight className="ml-1 h-4 w-4" aria-hidden />
            </Button>
          ) : (
            <Button
              onClick={() => {
                track("section_cta", { from: "scenario_end" });
                document.getElementById("contact")?.scrollIntoView({ behavior: "smooth" });
              }}
              className="bg-emerald-500 text-zinc-950 hover:bg-emerald-400"
            >
              Показать на моём кейсе <ArrowRight className="ml-2 h-4 w-4" aria-hidden />
            </Button>
          )}
        </div>
      </div>
    </Section>
  );
}
