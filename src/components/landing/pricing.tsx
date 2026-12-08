"use client";

import { useState } from "react";
import { ArrowRight, Check, Minus, PackageSearch, Users } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { Section, SectionHead, track } from "./primitives";

/**
 * Тарифный блок публичного лендинга.
 * Правила зафиксированы в docs/LANDING_CHANGE_SCOPE.md §9:
 * - цены — стартовые условия раннего доступа (не договорные обязательства);
 * - лимиты «до N пользователей / до N проектов» — предлагаемый коммерческий
 *   объём, НЕ техническая функция: enforcement не реализуется;
 * - CTA: FREE → существующий onDemo; платные → существующий #contact;
 * - покупка/подписка не имитируются, новые API не подключаются.
 */

type Billing = "month" | "year";

type Plan = {
  id: string;
  name: string;
  tagline: string;
  recommended?: boolean;
  scope: string;
  priceMonth: string;
  priceYear: string;
  yearNote?: string;
  features: string[];
  limits?: string[];
  cta: "demo" | "contact";
};

const PLANS: Plan[] = [
  {
    id: "free",
    name: "FREE — Демо",
    tagline: "Демонстрационный стенд на реальном сценарии",
    scope: "Демо-данные «Северного завода»",
    priceMonth: "0 ₽",
    priceYear: "0 ₽",
    features: [
      "Просмотр демонстрационного проекта",
      "Знакомство с интерфейсом системы",
      "Примеры Project Truth: статусы и источники значений",
      "Примеры контрольных ворот",
      "Примеры расхождений в техническом проекте",
    ],
    limits: [
      "Только демонстрационные данные",
      "Без эксплуатации на реальных проектах",
      "Без загрузки конфиденциальных клиентских документов",
      "Без обещания производственной поддержки",
      "Без автономной AI-обработки",
    ],
    cta: "demo",
  },
  {
    id: "kontur",
    name: "КОНТУР",
    tagline: "Один контролируемый контур поставки под ключ",
    recommended: true,
    scope: "До 5 пользователей · до 3 активных проектов",
    priceMonth: "19 900 ₽",
    priceYear: "199 000 ₽",
    yearNote: "≈ 16 583 ₽/месяц · экономия 39 800 ₽ в год (−16,7%)",
    features: [
      "Технический запрос и требования с источниками",
      "Подготовка и контроль коммерческого предложения",
      "Margin Guard: решение по марже до отправки КП",
      "Проверка КП перед отправкой (pre-send checklist)",
      "Проект, договор и спецификация с базлайном",
      "Закупка и поставка: потребность → заказ → приёмка",
      "Контроль расхождений поставки",
      "Складской учёт: оприходование поставок, остатки и резервы под проект",
      "Согласования с SLA-контролем и эскалациями по срокам",
      "Project Truth: статусы ключевых значений",
      "Сравнение версий документов построчно",
      "Глобальный поиск (командная палитра) и экспорт реестров в Excel/PDF",
      "Центр уведомлений с настройкой предпочтений",
      "AI-агенты как аналитический помощник: извлечение требований, поиск расхождений, объяснения с источниками — с подтверждением человека",
      "Аудит событий и доказательств решений",
      "Контролируемое закрытие проекта",
      "Вводный тур и ролевые сценарии для команды",
    ],
    cta: "contact",
  },
  {
    id: "komanda",
    name: "КОМАНДА",
    tagline: "Тот же контур — на объём команды и нескольких проектов",
    scope: "До 10 пользователей · до 10 активных проектов",
    priceMonth: "39 900 ₽",
    priceYear: "399 000 ₽",
    yearNote: "≈ 33 250 ₽/месяц · экономия 79 800 ₽ в год (−16,7%)",
    features: [
      "Всё из тарифа «Контур»",
      "Координация нескольких проектов",
      "Согласованная работа нескольких подразделений",
      "Несколько организаций на одном стенде: изоляция на уровне объектов",
      "Контроль изменений и их влияния на закупку, поставку, стоимость и сроки",
      "Расширенный объём согласованного сопровождения",
      "Настройка порогов правил и ролевой модели в рамках возможностей текущей версии",
    ],
    cta: "contact",
  },
];

function BillingSwitch({
  billing,
  onChange,
}: {
  billing: Billing;
  onChange: (b: Billing) => void;
}) {
  const options: Array<{ value: Billing; label: string }> = [
    { value: "month", label: "Ежемесячно" },
    { value: "year", label: "За год" },
  ];
  return (
    <div
      role="group"
      aria-label="Период оплаты"
      className="inline-flex rounded-full border border-zinc-200 bg-zinc-100 p-1"
    >
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          aria-pressed={billing === o.value}
          onClick={() => {
            track("pricing_billing", { mode: o.value });
            onChange(o.value);
          }}
          className={cn(
            "rounded-full px-5 py-2 text-sm font-medium transition-colors",
            billing === o.value
              ? "bg-zinc-950 text-white shadow-sm"
              : "text-zinc-600 hover:text-zinc-950",
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function Pricing({ onDemo }: { onDemo: () => void }) {
  const [billing, setBilling] = useState<Billing>("month");

  const goContact = (plan: string) => {
    track("pricing_plan_cta", { plan, billing });
    document.getElementById("contact")?.scrollIntoView({ behavior: "smooth" });
  };

  return (
    <Section id="pricing" labelledBy="pricing-title" className="border-t bg-white">
      <SectionHead
        id="pricing-title"
        eyebrow="Тарифы"
        title="Стартовые условия раннего доступа"
        lead="Один и тот же контролируемый контур — от демо-стенда до команды. Цены раннего доступа; объём использования и сопровождения фиксируется в согласованном предложении."
        center
      />

      <div className="mt-8 flex justify-center">
        <BillingSwitch billing={billing} onChange={setBilling} />
      </div>

      <div className="mt-10 grid items-stretch gap-6 lg:grid-cols-3">
        {PLANS.map((p) => (
          <article
            key={p.id}
            className={cn(
              "relative flex flex-col rounded-2xl border p-6 transition-colors sm:p-7",
              p.recommended
                ? "border-emerald-500 shadow-[0_0_0_1px_rgba(16,185,129,0.5)]"
                : "border-zinc-200 hover:border-zinc-300",
            )}
          >
            {p.recommended ? (
              <span className="absolute -top-3 left-6 rounded-full bg-emerald-500 px-3 py-1 text-xs font-semibold text-zinc-950">
                Рекомендуемая точка входа
              </span>
            ) : null}

            <h3 className="text-lg font-bold tracking-tight text-zinc-950">{p.name}</h3>
            <p className="mt-1.5 text-sm leading-relaxed text-zinc-600">{p.tagline}</p>

            <div className="mt-5 flex items-baseline gap-1.5">
              <span className="text-3xl font-bold tracking-tight text-zinc-950 sm:text-4xl">
                {billing === "month" ? p.priceMonth : p.priceYear}
              </span>
              <span className="text-sm font-medium text-zinc-500">
                {billing === "month" ? "/месяц" : "/год"}
              </span>
            </div>
            {billing === "year" && p.yearNote ? (
              <p className="mt-2 text-sm leading-relaxed text-emerald-700">{p.yearNote}</p>
            ) : null}

            <p className="mt-4 flex items-center gap-2 text-sm font-medium text-zinc-700">
              <Users className="h-4 w-4 shrink-0 text-zinc-400" aria-hidden />
              {p.scope}
            </p>

            <ul className="mt-5 flex-1 space-y-2.5">
              {p.features.map((f) => (
                <li key={f} className="flex items-start gap-2.5 text-sm leading-relaxed text-zinc-700">
                  <Check className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" aria-hidden />
                  {f}
                </li>
              ))}
              {p.limits?.map((l) => (
                <li key={l} className="flex items-start gap-2.5 text-sm leading-relaxed text-zinc-400">
                  <Minus className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
                  {l}
                </li>
              ))}
            </ul>

            <div className="mt-7">
              {p.cta === "demo" ? (
                <Button
                  variant="outline"
                  className="w-full"
                  onClick={() => {
                    track("pricing_plan_cta", { plan: p.id, billing });
                    onDemo();
                  }}
                >
                  <PackageSearch className="mr-2 h-4 w-4" aria-hidden />
                  Посмотреть демо
                </Button>
              ) : (
                <Button
                  className="w-full bg-emerald-500 text-zinc-950 hover:bg-emerald-400"
                  onClick={() => goContact(p.id)}
                >
                  Обсудить пилот
                  <ArrowRight className="ml-2 h-4 w-4" aria-hidden />
                </Button>
              )}
            </div>
          </article>
        ))}
      </div>

      <p className="mx-auto mt-8 max-w-3xl text-center text-xs leading-relaxed text-zinc-500">
        Объём проектов, пользователей и сопровождения фиксируется в согласованном
        предложении. Возможность подключения подтверждается после разбора задачи
        клиента. Годовая оплата оформляется после согласования коммерческих
        условий. Все тарифы работают в рамках объявленных ограничений текущей
        версии (см. раздел «Пилот»).
      </p>

      <div className="mx-auto mt-6 max-w-3xl rounded-2xl border border-zinc-200 bg-zinc-50 p-5">
        <p className="text-sm font-semibold text-zinc-800">Внешние интеграции: что в базе, что отдельно</p>
        <p className="mt-2 text-sm leading-relaxed text-zinc-600">
          В базовую поставку входит внутренний контур системы: коммерция, закупки,
          поставки, склад, документы, финансы, уведомления, AI-агенты в
          конфигурации контура. Подключение внешних сервисов выполняется отдельно
          по согласованию: почтовый сервер организации (IMAP/SMTP), внешний
          AI-провайдер (LLM), антивирусное сканирование, интеграции с CRM/ERP/1C.
          Каждый внешний сервис включается после проверки подключения в вашем
          контуре.
        </p>
      </div>
    </Section>
  );
}
