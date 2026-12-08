"use client";

import {
  ArrowDownRight,
  Bell,
  Eye,
  Fingerprint,
  Landmark,
  Link2,
  Lock,
  ScrollText,
  Search,
  ShieldCheck,
  UserCheck,
} from "lucide-react";
import { Chip, Section, SectionHead } from "./primitives";

const LOOP = [
  {
    step: "Signal",
    text: "расхождение зафиксировано системой при сверке приёмки с заказом — само, а не «кто-то заметил»",
    example: "заказано 20, принято 18 — Delivery Audit фиксирует недопоставку",
  },
  {
    step: "Evidence",
    text: "источники — исходный заказ и документ поставки с привязкой к позиции; расхождение записано в аудите",
    example: "Issue создан автоматически — с привязкой к позиции и заказу",
  },
  {
    step: "Impact",
    text: "что это затронуло: дефицит относительно заказанного количества — виден до монтажа, а не на объекте",
    example: "не хватает 2 единиц из заказанных 20",
  },
  {
    step: "Action",
    text: "дефицит требует решения — его принимает человек с полномочиями; решение и причина остаются в аудите",
    example: "проверить дефицит и принять решение — без «тихого принятия»",
  },
];

const TRUST = [
  {
    icon: ScrollText,
    title: "Аудит действий",
    text: "кто, что, когда и с какими причинами — единая точка записи; редактирование записей контуром не предусмотрено, спорные решения всегда с обоснованием",
  },
  {
    icon: Lock,
    title: "RBAC: 117 прав, 13 ролей",
    text: "согласования и override-решения закреплены за ролями: финансовые решения — не у менеджера по продажам",
  },
  {
    icon: Fingerprint,
    title: "Изоляция организаций",
    text: "данные каждой организации закрыты на уровне объектов — чужой тенант их не видит",
  },
  {
    icon: Landmark,
    title: "Бэкапы с верификацией",
    text: "БД и бизнес-документы вместе; целостность проверяется, восстановление — по проверенной процедуре",
  },
  {
    icon: Eye,
    title: "Честный статус системы",
    text: "health-мониторинг: «всё хорошо» при мёртвом воркере система показать не может",
  },
  {
    icon: Search,
    title: "Глобальный поиск и трассировка",
    text: "командная палитра находит любой объект с Ctrl+K; каждое число раскрывается в цепочку источников; реестры и отчёты выгружаются в Excel/PDF",
  },
  {
    icon: Bell,
    title: "Уведомления в момент события",
    text: "назначенные согласования, эскалации и риски сроков приходят в центр уведомлений с настройкой предпочтений; доставка во внешние каналы — при подключённых интеграциях контура",
  },
  {
    icon: UserCheck,
    title: "Человек утверждает критические решения",
    text: "AI анализирует и рекомендует: критические бизнес-решения, финансовые согласования и разрешённые overrides остаются за ответственными пользователями. Автоматические проверки, уведомления и предусмотренные workflow выполняются системой самостоятельно",
  },
];

export function Trust() {
  return (
    <Section id="trust" labelledBy="trust-title" className="bg-white">
      <SectionHead
        id="trust-title"
        eyebrow="Доверие"
        title="Каждое расхождение проходит один и тот же путь"
        lead="Не «поверьте нам» — а проверяемый след: от сигнала до решённого действия."
      />

      {/* Signal → Evidence → Impact → Action на верифицированном примере недопоставки */}
      <div className="mt-10 rounded-2xl border border-zinc-200 bg-zinc-50 p-6 sm:p-8">
        <div className="flex flex-wrap items-center gap-3 text-sm font-medium">
          {[
            { label: "Заказано: 20 единиц", tone: "border-zinc-200 bg-white text-zinc-700" },
            { label: "Принято: 18 единиц", tone: "border-amber-200 bg-amber-50 text-amber-800" },
            { label: "Недопоставка: 2 единицы", tone: "border-red-200 bg-red-50 text-red-700" },
          ].map((s, i, arr) => (
            <span key={s.label} className="flex items-center gap-3">
              <span className={"rounded-lg border px-3.5 py-2 " + s.tone}>{s.label}</span>
              {i < arr.length - 1 && (
                <ArrowDownRight className="h-4 w-4 text-zinc-400" aria-hidden />
              )}
            </span>
          ))}
          <span className="ml-auto">
            <Chip tone="warn">Демонстрационный сценарий</Chip>
          </span>
        </div>

        <div className="mt-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {LOOP.map((l, i) => (
            <div key={l.step} className="rounded-xl border border-zinc-200 bg-white p-5">
              <p className="font-mono text-xs font-bold uppercase tracking-widest text-emerald-600">
                {String(i + 1).padStart(2, "0")} · {l.step}
              </p>
              <p className="mt-2.5 text-sm leading-relaxed text-zinc-700">{l.text}</p>
              <p className="mt-3 border-t border-zinc-100 pt-3 text-xs leading-relaxed text-zinc-500">
                <span className="font-semibold text-zinc-600">В примере: </span>
                {l.example}
              </p>
            </div>
          ))}
        </div>

        <p className="mt-4 text-xs text-zinc-500">
          Пример демонстрационного сценария. Данные условные.
        </p>
      </div>

      <div className="mt-12 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {TRUST.map((t) => (
          <div
            key={t.title}
            className="rounded-xl border border-zinc-200 p-5 transition-shadow hover:shadow-sm"
          >
            <div className="flex items-center gap-2.5">
              <t.icon className="h-5 w-5 text-zinc-700" aria-hidden />
              <p className="font-semibold text-zinc-950">{t.title}</p>
            </div>
            <p className="mt-2 text-sm leading-relaxed text-zinc-600">{t.text}</p>
          </div>
        ))}
      </div>

      {/* Почему не CRM / ERP */}
      <div className="mt-16 rounded-2xl border border-zinc-200 bg-zinc-50 p-6 sm:p-8">
        <p className="text-xs font-semibold uppercase tracking-[0.2em] text-zinc-400">
          Спокойно про отличие
        </p>
        <h3 className="mt-3 text-xl font-bold tracking-tight text-zinc-950 sm:text-2xl">
          MODULCONTROL — не «ещё одна CRM» и не «упрощённая ERP»
        </h3>
        <div className="mt-6 grid gap-4 lg:grid-cols-3">
          <div className="rounded-xl bg-white p-5">
            <Chip>CRM</Chip>
            <p className="mt-3 text-sm leading-relaxed text-zinc-600">
              Хорошо хранит клиентов и сделки. Заканчивается там, где начинается
              исполнение поставки.
            </p>
          </div>
          <div className="rounded-xl bg-white p-5">
            <Chip>ERP</Chip>
            <p className="mt-3 text-sm leading-relaxed text-zinc-600">
              Хорошо управляет учётом и ресурсами. Не про сквозную логику
              технического проекта.
            </p>
          </div>
          <div className="rounded-xl border-emerald-300 bg-white p-5 ring-1 ring-emerald-200">
            <Chip tone="ok">
              <Link2 className="h-3 w-3" aria-hidden />
              MODULCONTROL
            </Chip>
            <p className="mt-3 text-sm leading-relaxed text-zinc-700">
              Контролирует{" "}
              <span className="font-semibold text-zinc-950">
                сквозную связь между техническим запросом, коммерческим решением,
                проектом, поставкой и финансовым результатом
              </span>
              .
            </p>
          </div>
        </div>
        <p className="mt-5 flex items-center gap-2 text-sm text-zinc-500">
          <ShieldCheck className="h-4 w-4 shrink-0 text-emerald-600" aria-hidden />
          Данные о клиентах — ровно в объёме, который нужен контуру исполнения. Не
          больше.
        </p>
      </div>
    </Section>
  );
}
