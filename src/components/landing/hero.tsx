"use client";

import { Button } from "@/components/ui/button";
import {
  AlertTriangle,
  ArrowRight,
  FileWarning,
  GitCompareArrows,
  PackageOpen,
  ScrollText,
  ShieldCheck,
} from "lucide-react";
import { Chip, track } from "./primitives";

const HERO_SIGNALS = [
  {
    icon: AlertTriangle,
    tone: "warn" as const,
    label: "Margin Guard",
    title: "Маржа КП ниже порога 18%",
    detail:
      "Отправка заблокирована. Требуется решение FINANCIAL / OWNER — с причиной, в аудите.",
    footer: "gate · margin_guard",
  },
  {
    icon: PackageOpen,
    tone: "risk" as const,
    label: "Delivery Audit",
    title: "Поставка: 18 из 20 единиц",
    detail:
      "Недопоставка зафиксирована как расхождение. Issue создан автоматически — «тихого принятия» нет.",
    footer: "gate · delivery_audit",
  },
  {
    icon: GitCompareArrows,
    tone: "risk" as const,
    label: "Project Truth",
    title: "Договор 1 040 000 ₽ ≠ Спецификация 1 120 000 ₽",
    detail:
      "Конфликт источников виден и не спрятан. Закрытие проекта заблокировано, пока он не разрешён.",
    footer: "truth · CONFLICT",
  },
  {
    icon: FileWarning,
    tone: "warn" as const,
    label: "Change Impact",
    title: "CR: позиция 10 → 14 единиц",
    detail:
      "Влияние на закупку, поставку и маржу рассчитано до применения изменения.",
    footer: "workflow · change_request",
  },
];

export function Hero({
  onDemo,
  onRegister,
}: {
  onDemo: () => void;
  onRegister: () => void;
}) {
  return (
    <section
      aria-labelledby="hero-title"
      className="relative overflow-hidden bg-zinc-950 text-white"
    >
      <div
        aria-hidden
        className="absolute inset-0 opacity-25"
        style={{
          backgroundImage:
            "radial-gradient(55% 55% at 75% 15%, rgba(16,185,129,0.28), transparent), radial-gradient(45% 45% at 15% 85%, rgba(245,158,11,0.18), transparent)",
        }}
      />
      <div
        aria-hidden
        className="absolute inset-0 opacity-[0.04]"
        style={{
          backgroundImage:
            "linear-gradient(rgba(255,255,255,0.6) 1px, transparent 1px), linear-gradient(90deg, rgba(255,255,255,0.6) 1px, transparent 1px)",
          backgroundSize: "56px 56px",
        }}
      />
      <div className="relative mx-auto max-w-7xl px-4 pb-20 pt-16 sm:px-6 lg:pb-28 lg:pt-24">
        <div className="grid items-center gap-14 lg:grid-cols-[1.05fr_1fr]">
          <div>
            <p className="text-xs font-semibold uppercase tracking-[0.22em] text-emerald-400">
              Операционный слой для технических продаж и проектных поставок
            </p>
            <h1
              id="hero-title"
              className="mt-5 text-4xl font-bold leading-[1.08] tracking-tight sm:text-5xl lg:text-[3.4rem]"
            >
              От технического запроса до финансового результата&nbsp;— под контролем
            </h1>
            <p className="mt-6 max-w-xl text-lg leading-relaxed text-zinc-400">
              MODULCONTROL связывает коммерцию, закупку, проект и финансы в один
              контролируемый контур: требования не теряются, маржа согласуется до
              отправки КП, расхождения поставок фиксируются, а каждое решение
              остаётся в аудите. Не просто хранить информацию о проекте, а
              вовремя видеть: что изменилось, что это затронуло и где нужно
              вмешаться.
            </p>
            <div className="mt-9 flex flex-wrap items-center gap-4">
              <Button
                size="lg"
                className="bg-emerald-500 text-zinc-950 hover:bg-emerald-400"
                onClick={() => {
                  track("hero_cta", { cta: "pilot" });
                  document.getElementById("contact")?.scrollIntoView({ behavior: "smooth" });
                }}
              >
                Показать на моём проекте
                <ArrowRight className="ml-2 h-4 w-4" />
              </Button>
              <Button
                size="lg"
                variant="outline"
                className="border-zinc-700 bg-transparent text-white hover:bg-zinc-800 hover:text-white"
                onClick={() => {
                  track("hero_cta", { cta: "demo" });
                  onDemo();
                }}
              >
                Посмотреть живое демо
              </Button>
            </div>
            <ul className="mt-10 flex flex-wrap gap-x-6 gap-y-2 text-sm text-zinc-500">
              {[
                "Ворота на критических переходах",
                "Аудит действий: записи не редактируются",
                "Project Truth по ключевым значениям",
                "Бэкапы БД и документов с верификацией",
              ].map((t) => (
                <li key={t} className="flex items-center gap-2">
                  <ShieldCheck className="h-4 w-4 text-emerald-500" aria-hidden />
                  {t}
                </li>
              ))}
            </ul>
          </div>

          {/* Control-room panel: реальные сигналы системы на верифицированных кейсах */}
          <div className="relative">
            <div
              aria-hidden
              className="absolute -inset-6 rounded-3xl bg-gradient-to-br from-emerald-500/10 via-transparent to-amber-500/10 blur-2xl"
            />
            <div className="relative overflow-hidden rounded-2xl border border-zinc-800 bg-zinc-900/80 shadow-2xl shadow-black/40 backdrop-blur">
              <div className="flex items-center justify-between border-b border-zinc-800 px-5 py-3">
                <div className="flex items-center gap-2.5">
                  <span className="h-2.5 w-2.5 rounded-full bg-emerald-500/80" aria-hidden />
                  <p className="text-sm font-medium text-zinc-300">
                    Проект · Техническая поставка под ключ
                  </p>
                </div>
                <Chip tone="ok" dark>
                  Требует внимания: 4
                </Chip>
              </div>
              <div className="grid gap-3 p-4 sm:grid-cols-2">
                {HERO_SIGNALS.map((s) => (
                  <div
                    key={s.label}
                    className="rounded-xl border border-zinc-800 bg-zinc-950/60 p-4 transition-colors hover:border-zinc-700"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <Chip tone={s.tone} dark>
                        <s.icon className="h-3 w-3" aria-hidden />
                        {s.label}
                      </Chip>
                    </div>
                    <p className="mt-3 text-sm font-semibold leading-snug text-zinc-100">
                      {s.title}
                    </p>
                    <p className="mt-1.5 text-xs leading-relaxed text-zinc-500">{s.detail}</p>
                    <p className="mt-3 font-mono text-[10px] uppercase tracking-wider text-zinc-600">
                      {s.footer}
                    </p>
                  </div>
                ))}
              </div>
              <div className="flex items-center gap-2 border-t border-zinc-800 px-5 py-2.5">
                <ScrollText className="h-3.5 w-3.5 text-zinc-600" aria-hidden />
                <p className="font-mono text-[10px] uppercase tracking-wider text-zinc-600">
                  evidence · документ v2, стр. 4 · источник: спецификация v3 · автор записи: аудит
                </p>
              </div>
            </div>
            <p className="mt-4 text-center text-xs text-zinc-600 lg:hidden">
              Сигналы показаны на данных контрольного сценария системы
            </p>
          </div>
        </div>
      </div>
    </section>
  );
}
