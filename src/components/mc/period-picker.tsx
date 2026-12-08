"use client";

/**
 * Период аналитики в верхней панели (R-02-002, ТЗ 2.1 «период»).
 * Выбор диапазона (пресеты + произвольные даты), сохранение в localStorage,
 * событие mc:period-changed для открытых экранов.
 *
 * Честная пометка: серверные эндпоинты /analytics/* (dashboard/commercial/
 * procurement/execution) не принимают date_from/date_to — период выводится
 * как контекст экрана аналитики, выборка не фильтруется (SKIP серверного
 * периода, см. реестр R-06-041).
 */

import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Popover, PopoverContent, PopoverTrigger,
} from "@/components/ui/popover";
import { cn } from "@/lib/utils";
import { CalendarRange, X } from "lucide-react";

export interface AnalyticsPeriod {
  /** ISO yyyy-mm-dd или null («всё время»). */
  from: string | null;
  to: string | null;
  /** Человекочитаемая подпись для чипа («30 дней», «01.02–28.02»). */
  label: string;
}

const STORAGE_KEY = "mc:analytics-period";
const PERIOD_EVENT = "mc:period-changed";

export function readStoredPeriod(): AnalyticsPeriod | null {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const p = JSON.parse(raw) as AnalyticsPeriod;
    return p && (p.from || p.to) ? p : null;
  } catch {
    return null;
  }
}

/** Хук для экранов аналитики: текущий период + подписка на изменения.
 *  Начальное значение — ленивый инициализатор (localStorage недоступен на SSR → null). */
export function useAnalyticsPeriod(): AnalyticsPeriod | null {
  const [period, setPeriod] = useState<AnalyticsPeriod | null>(() => readStoredPeriod());
  useEffect(() => {
    const handler = () => setPeriod(readStoredPeriod());
    window.addEventListener(PERIOD_EVENT, handler);
    return () => window.removeEventListener(PERIOD_EVENT, handler);
  }, []);
  return period;
}

function shiftDays(days: number): { from: string; to: string; label: string } {
  const to = new Date();
  const from = new Date();
  from.setDate(from.getDate() - days);
  const iso = (d: Date) => d.toISOString().slice(0, 10);
  return { from: iso(from), to: iso(to), label: `${days} дней` };
}

function currentMonth(): { from: string; to: string; label: string } {
  const now = new Date();
  const from = new Date(now.getFullYear(), now.getMonth(), 1);
  const to = new Date(now.getFullYear(), now.getMonth() + 1, 0);
  const iso = (d: Date) => `${String(d.getDate()).padStart(2, "0")}.${String(d.getMonth() + 1).padStart(2, "0")}`;
  return { from: from.toISOString().slice(0, 10), to: to.toISOString().slice(0, 10), label: `${iso(from)}–${iso(to)}` };
}

function fmtDate(iso: string): string {
  const [y, m, d] = iso.split("-");
  return d && m ? `${d}.${m}` : iso;
}

export function periodDisplayLabel(p: AnalyticsPeriod | null): string {
  if (!p || (!p.from && !p.to)) return "Всё время";
  return p.label || `${p.from ? fmtDate(p.from) : "…"}–${p.to ? fmtDate(p.to) : "…"}`;
}

export function PeriodPicker() {
  const [open, setOpen] = useState(false);
  // Ленивая инициализация из localStorage (SSR → null): без setState в эффекте
  const [initial] = useState<AnalyticsPeriod | null>(() => readStoredPeriod());
  const [period, setPeriod] = useState<AnalyticsPeriod | null>(initial);
  const [from, setFrom] = useState(initial?.from ?? "");
  const [to, setTo] = useState(initial?.to ?? "");

  const apply = useCallback((p: AnalyticsPeriod | null) => {
    try {
      if (p) localStorage.setItem(STORAGE_KEY, JSON.stringify(p));
      else localStorage.removeItem(STORAGE_KEY);
    } catch { /* noop */ }
    setPeriod(p);
    setFrom(p?.from ?? "");
    setTo(p?.to ?? "");
    window.dispatchEvent(new CustomEvent(PERIOD_EVENT));
  }, []);

  const preset = (p: { from: string; to: string; label: string }) => {
    apply({ from: p.from, to: p.to, label: p.label });
    setOpen(false);
  };

  const applyCustom = () => {
    if (!from && !to) { apply(null); setOpen(false); return; }
    apply({ from: from || null, to: to || null, label: `${from ? fmtDate(from) : "…"}–${to ? fmtDate(to) : "…"}` });
    setOpen(false);
  };

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button variant="ghost" size="sm" className="gap-1.5 px-2" aria-label="Период аналитики"
                title="Период для аналитики (контекст экрана)">
          <CalendarRange className="h-4 w-4 shrink-0" />
          <span className="hidden text-xs lg:inline">
            Период: <span className="font-medium text-zinc-700">{periodDisplayLabel(period)}</span>
          </span>
        </Button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-72">
        <div className="space-y-3">
          <div className="text-sm font-semibold">Период аналитики</div>
          <div className="grid grid-cols-2 gap-1.5">
            <Button variant="outline" size="sm" className="min-h-11 justify-start" onClick={() => preset(shiftDays(7))}>7 дней</Button>
            <Button variant="outline" size="sm" className="min-h-11 justify-start" onClick={() => preset(shiftDays(30))}>30 дней</Button>
            <Button variant="outline" size="sm" className="min-h-11 justify-start" onClick={() => preset(shiftDays(90))}>90 дней</Button>
            <Button variant="outline" size="sm" className="min-h-11 justify-start" onClick={() => preset(currentMonth())}>Этот месяц</Button>
          </div>
          <div className="grid grid-cols-2 gap-2">
            <div className="space-y-1">
              <Label htmlFor="period-from" className="text-xs">С</Label>
              <Input id="period-from" type="date" value={from} onChange={(e) => setFrom(e.target.value)} aria-label="Дата начала периода" />
            </div>
            <div className="space-y-1">
              <Label htmlFor="period-to" className="text-xs">По</Label>
              <Input id="period-to" type="date" value={to} onChange={(e) => setTo(e.target.value)} aria-label="Дата конца периода" />
            </div>
          </div>
          <div className="flex items-center gap-2">
            <Button size="sm" className="min-h-11 flex-1" onClick={applyCustom}>Применить</Button>
            <Button size="sm" variant="ghost" className={cn("min-h-11 gap-1")} onClick={() => { apply(null); setOpen(false); }}>
              <X className="h-3.5 w-3.5" /> Сбросить
            </Button>
          </div>
          <p className="text-xs leading-relaxed text-zinc-400">
            Контекст экрана аналитики. Серверные метрики считаются по всей базе организации —
            ограничение выборки периодом появится вместе с параметрами date_from/date_to в API.
          </p>
        </div>
      </PopoverContent>
    </Popover>
  );
}
