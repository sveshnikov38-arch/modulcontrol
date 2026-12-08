"use client";

import { Boxes } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Hero } from "@/components/landing/hero";
import { Pain } from "@/components/landing/pain";
import { Chain } from "@/components/landing/chain";
import { Gates } from "@/components/landing/gates";
import { Truth } from "@/components/landing/truth";
import { Impact } from "@/components/landing/impact";
import { Scenario } from "@/components/landing/scenario";
import { Trust } from "@/components/landing/trust";
import { AiBlock } from "@/components/landing/ai-block";
import { Audience } from "@/components/landing/audience";
import { Pilot } from "@/components/landing/pilot";
import { Pricing } from "@/components/landing/pricing";
import { FaqContact, LandingFooter } from "@/components/landing/faq-contact";
import { track } from "@/components/landing/primitives";

const NAV = [
  { href: "#how", label: "Как это работает" },
  { href: "#gates", label: "Ворота" },
  { href: "#scenario", label: "Сценарий" },
  { href: "#pilot", label: "Пилот" },
  { href: "#pricing", label: "Тарифы" },
  { href: "#faq", label: "FAQ" },
];

/**
 * Публичный лендинг MODULCONTROL.
 * Контракт с page.tsx неизменен: onDemo / onLogin / onRegister.
 * Все утверждения выверены по замороженным контрактам (docs/*) — см. docs/LANDING_CHANGE_SCOPE.md.
 */
export function Landing({
  onDemo,
  onLogin,
  onRegister,
}: {
  onDemo: () => void;
  onLogin: () => void;
  onRegister: () => void;
}) {
  return (
    <div className="flex min-h-screen flex-col bg-white">
      <header className="sticky top-0 z-40 border-b border-zinc-200 bg-white/90 backdrop-blur">
        <div className="mx-auto flex h-16 max-w-7xl items-center justify-between gap-4 px-4 sm:px-6">
          <a href="#top" className="flex items-center gap-2.5" aria-label="MODULCONTROL — на главную">
            <span className="flex h-9 w-9 items-center justify-center rounded-lg bg-zinc-950 text-emerald-400">
              <Boxes className="h-5 w-5" aria-hidden />
            </span>
            <span>
              <span className="block text-sm font-bold tracking-tight text-zinc-950">
                MODULCONTROL
              </span>
              <span className="block text-[10px] uppercase tracking-[0.18em] text-zinc-400">
                Операционный слой
              </span>
            </span>
          </a>
          <nav aria-label="Разделы" className="hidden items-center gap-6 text-sm text-zinc-600 lg:flex">
            {NAV.map((n) => (
              <a key={n.href} href={n.href} className="transition-colors hover:text-zinc-950">
                {n.label}
              </a>
            ))}
          </nav>
          <div className="flex shrink-0 items-center gap-1.5 sm:gap-2">
            <Button
              variant="ghost"
              size="sm"
              className="px-2.5 sm:px-4"
              onClick={() => { track("header_login"); onLogin(); }}
            >
              Войти
            </Button>
            <Button
              size="sm"
              className="px-2.5 text-xs sm:h-10 sm:px-4 sm:text-sm"
              onClick={() => { track("header_register"); onRegister(); }}
            >
              Регистрация
            </Button>
          </div>
        </div>
      </header>

      <main id="top" className="flex-1">
        <Hero onDemo={onDemo} onRegister={onRegister} />
        <Pain />
        <Chain />
        <Gates />
        <Truth />
        <Impact />
        <Scenario />
        <Trust />
        <AiBlock />
        <Audience />
        <Pilot />
        <Pricing onDemo={onDemo} />
        <FaqContact onDemo={onDemo} />
      </main>

      <LandingFooter />
    </div>
  );
}
