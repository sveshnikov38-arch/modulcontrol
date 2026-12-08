"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel,
  DropdownMenuSeparator, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Separator } from "@/components/ui/separator";
import { api, apiBlob, can, type Me } from "@/lib/mc-api";
import { fmtDateTime, statusLabel, statusTone } from "@/lib/mc-format";
import { aiSourceLabel, useAiProvider } from "@/hooks/use-ai-provider";
import { CreateMenu } from "@/components/mc/create-menu";
import { CommandPalette, createKindForView } from "@/components/mc/command-palette";
import { PeriodPicker } from "@/components/mc/period-picker";
import { OnboardingTour } from "@/components/mc/onboarding/tour";
import { BillingDialog, PlanBadge, TrialBanner, TrialReminder, trialCounterText } from "@/components/mc/billing";
import { NotificationPrefsDialog } from "@/components/mc/notification-prefs-dialog";
import { useDomainEvents } from "@/lib/mc-live";
import { cn } from "@/lib/utils";
import { START_TOUR_EVENT } from "@/lib/mc-onboarding";
import {
  BarChart3, Bell, Boxes, Building2, ClipboardList, Crown, Factory, FileText, FolderOpen,
  GraduationCap, LayoutDashboard, LogOut, Menu, PackageSearch, PlayCircle,
  Search, Settings, ShieldAlert, Siren, Sparkles, Truck, Wallet, X,
} from "lucide-react";

export type ViewKey =
  | "dashboard" | "attention" | "commercial" | "projects" | "procurement" | "supply"
  | "execution" | "finance" | "control" | "documents" | "analytics" | "assistant"
  | "catalog" | "learn" | "admin";

const NAV_ITEM: Record<ViewKey, { label: string; icon: React.ElementType; perm: string }> = {
  dashboard: { label: "Дашборд", icon: LayoutDashboard, perm: "project.read" },
  attention: { label: "Центр внимания", icon: Siren, perm: "project.read" },
  commercial: { label: "Коммерческий", icon: FileText, perm: "rfq.read" },
  projects: { label: "Проекты", icon: ClipboardList, perm: "project.read" },
  procurement: { label: "Закупки", icon: PackageSearch, perm: "procurement.read" },
  supply: { label: "Поставки", icon: Truck, perm: "supply.read" },
  execution: { label: "Исполнение", icon: Factory, perm: "execution.read" },
  finance: { label: "Финансы", icon: Wallet, perm: "finance.read" },
  control: { label: "Контроль", icon: ShieldAlert, perm: "issue.read" },
  documents: { label: "Документы", icon: FolderOpen, perm: "document.read" },
  analytics: { label: "Аналитика", icon: BarChart3, perm: "analytics.read" },
  assistant: { label: "AI-ассистент", icon: Sparkles, perm: "ai.run" },
  learn: { label: "Обучение", icon: GraduationCap, perm: "*" },
  catalog: { label: "Каталог", icon: Boxes, perm: "equipment.read" },
  admin: { label: "Настройки", icon: Settings, perm: "admin.settings" },
};

/** Группы сайдбара по ТЗ ч.2 (R-06-063): OVERVIEW/COMMERCIAL/PROJECTS/PROCUREMENT/
 *  SUPPLY/EXECUTION/FINANCE/CONTROL/KNOWLEDGE/ANALYTICS/AI/ADMIN. Подпункты групп
 *  (Leads/RFQ/…) — вкладками внутри разделов, как и было. */
const NAV_GROUPS: { label: string; keys: ViewKey[] }[] = [
  { label: "OVERVIEW", keys: ["dashboard", "attention"] },
  { label: "COMMERCIAL", keys: ["commercial"] },
  { label: "PROJECTS", keys: ["projects", "documents"] },
  { label: "PROCUREMENT", keys: ["procurement", "supply"] },
  { label: "EXECUTION", keys: ["execution"] },
  { label: "FINANCE", keys: ["finance"] },
  { label: "CONTROL", keys: ["control"] },
  { label: "KNOWLEDGE", keys: ["catalog"] },
  { label: "ANALYTICS", keys: ["analytics"] },
  { label: "AI", keys: ["assistant"] },
  { label: "ADMIN", keys: ["learn", "admin"] },
];

interface NotificationItem {
  id: string;
  type: string;
  severity: string;
  title: string;
  message: string | null;
  entity_type: string | null;
  entity_id: string | null;
  read_at: string | null;
  created_at: string;
}

const SEV_TONE: Record<string, string> = {
  CRITICAL: "bg-red-500", WARNING: "bg-amber-500", ACTION: "bg-sky-500", INFO: "bg-zinc-400",
};

export function AppShell({ me, current, onNavigate, onLogout, onRefreshMe, onCreateIntent, banner, children }: {
  me: Me;
  current: ViewKey;
  onNavigate: (v: ViewKey) => void;
  onLogout: () => void;
  onRefreshMe?: () => void;
  /** R-06-062: создание контекстных сущностей из глобального меню (заявка/заказ). */
  onCreateIntent?: (kind: "pr" | "po") => void;
  banner?: React.ReactNode;
  children: React.ReactNode;
}) {
  const aiProvider = useAiProvider();
  const [mobileOpen, setMobileOpen] = useState(false);
  // Command Palette (R-06-005): единая точка поиска + команд (открытие: Ctrl/Cmd+K, «/»)
  const [searchOpen, setSearchOpen] = useState(false);
  const [notifs, setNotifs] = useState<NotificationItem[]>([]);
  const [notifOpen, setNotifOpen] = useState(false);
  const [billingOpen, setBillingOpen] = useState(false);
  const [notifPrefsOpen, setNotifPrefsOpen] = useState(false);

  const unread = notifs.filter((n) => !n.read_at).length;

  // Свежая функция обновления уведомлений — для поллинга и SSE-триггеров
  const refreshNotifsRef = useRef<() => void>(() => {});

  useEffect(() => {
    let alive = true;
    const run = async () => {
      try {
        const rows = await api<NotificationItem[]>("/notifications");
        if (alive) setNotifs(rows);
      } catch {
        /* ignore */
      }
    };
    refreshNotifsRef.current = run;
    run();
    const t = setInterval(run, 30000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, []);

  // Realtime (ТЗ 5.47, 8.13 — SSE): критичные доменные события доставляются мгновенно,
  // не дожидаясь 30-секундного поллинга. Разрыв потока — тихий reconnect хука.
  useDomainEvents(
    useCallback(() => {
      refreshNotifsRef.current();
    }, []),
    ["ISSUE_CREATED", "JOB_FAILED", "SYSTEM_ALERT", "APPROVAL_REQUESTED", "APPROVAL_DECIDED"]
  );

  useEffect(() => {
    const down = (e: KeyboardEvent) => {
      // R-06-051: Ctrl/Cmd+K — палитра; «/» — фокус в поиск (вне полей ввода);
      // «n» — создать сущность текущего раздела (вне полей ввода, без модификаторов)
      if (e.key === "k" && (e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        setSearchOpen((open) => !open);
        return;
      }
      const target = e.target as HTMLElement | null;
      const editable = !!target && (
        target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.tagName === "SELECT"
        || target.isContentEditable || target.closest("[role=dialog], [cmdk-root]") !== null
      );
      if (editable || e.altKey || e.ctrlKey || e.metaKey) return;
      if (e.key === "/") {
        e.preventDefault();
        setSearchOpen(true);
      } else if (e.key.toLowerCase() === "n" || e.key.toLowerCase() === "т") {
        const kind = createKindForView(current);
        if (kind) {
          e.preventDefault();
          window.dispatchEvent(new CustomEvent("mc:create", { detail: kind }));
        }
      }
    };
    document.addEventListener("keydown", down);
    return () => document.removeEventListener("keydown", down);
  }, [current]);

  // Действия палитры команд (CommandPalette dispatches): тариф
  useEffect(() => {
    const handler = () => setBillingOpen(true);
    window.addEventListener("mc:open-billing", handler);
    return () => window.removeEventListener("mc:open-billing", handler);
  }, []);

  async function markRead(id: string) {
    try {
      await api(`/notifications/${id}/read`, { method: "POST" });
      setNotifs((prev) => prev.map((n) => (n.id === id ? { ...n, read_at: new Date().toISOString() } : n)));
    } catch { /* ignore */ }
  }

  async function markAllRead() {
    try {
      await api("/notifications/read-all", { method: "POST" });
      setNotifs((prev) => prev.map((n) => ({ ...n, read_at: n.read_at ?? new Date().toISOString() })));
    } catch { /* ignore */ }
  }

  const canAi = can(me.permissions, "ai.run");
  const navItems = NAV_GROUPS.map((g) => ({
    label: g.label,
    items: g.keys.map((k) => ({ key: k, ...NAV_ITEM[k] })).filter((n) => n.perm === "*" || can(me.permissions, n.perm)),
  })).filter((g) => g.items.length > 0);
  const initials = (me.user.first_name?.[0] ?? "") + (me.user.last_name?.[0] ?? "");

  const navList = (
    <nav className="flex flex-col gap-1 px-3" data-tour="nav" aria-label="Разделы">
      {navItems.map((g) => (
        <div key={g.label} className="mt-2 first:mt-0">
          <div className="px-3 pb-1 text-[10px] font-semibold tracking-widest text-zinc-500">{g.label}</div>
          {g.items.map((n) => (
            <button
              key={n.key}
              onClick={() => { onNavigate(n.key); setMobileOpen(false); }}
              data-tour={n.key === "assistant" ? "assistant" : undefined}
              aria-current={current === n.key ? "page" : undefined}
              className={cn(
                "flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors",
                current === n.key
                  ? "bg-zinc-800 text-white"
                  : "text-zinc-400 hover:bg-zinc-800/60 hover:text-zinc-100"
              )}
            >
              <n.icon className="h-4 w-4 shrink-0" />
              {n.label}
            </button>
          ))}
        </div>
      ))}
    </nav>
  );

  return (
    <div className="flex min-h-screen bg-zinc-50">
      {/* Desktop sidebar */}
      <aside className="sticky top-0 hidden h-screen w-60 shrink-0 flex-col border-r border-zinc-800 bg-zinc-900 lg:flex">
        <div className="flex items-center gap-2 px-5 py-5">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-emerald-500 text-zinc-950">
            <Boxes className="h-4 w-4" />
          </div>
          <div className="min-w-0">
            <div className="text-sm font-bold text-white">MODULCONTROL</div>
            <div className="truncate text-[10px] text-zinc-400" title={me.organization.billing?.plan_label}>
              {me.organization.is_demo
                ? "Демо-стенд"
                : (() => {
                    const b = me.organization.billing;
                    const showCounter = b && !b.expired && b.hours_left != null && (b.plan === "TRIAL" || b.plan.startsWith("PRO"));
                    return `${b?.plan_label_short ?? me.organization.plan}${showCounter ? ` · ${trialCounterText(b)}` : ""}`;
                  })()}
            </div>
          </div>
        </div>
        <Separator className="bg-zinc-800" />
        <ScrollArea className="flex-1 py-3">
          {navList}
        </ScrollArea>
        <Separator className="bg-zinc-800" />
        <button
          type="button"
          onClick={() => setBillingOpen(true)}
          className="mx-3 mb-3 flex items-center justify-between gap-2 rounded-lg border border-zinc-700 bg-zinc-800/60 px-3 py-2 text-left text-xs text-zinc-300 transition-colors hover:bg-zinc-800"
        >
          <span className="flex items-center gap-2"><Crown className="h-3.5 w-3.5 text-emerald-400" /> Тариф и оплата</span>
          <PlanBadge me={me} />
        </button>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        {/* Header */}
        <header className="sticky top-0 z-30 border-b bg-white">
          {/* gap-2 на mobile: правый кластер топбара (иконки) не сжимается ниже 164px,
              поиск сжимается до min-content — без уменьшения gap строка даёт +20px на 390px */}
          <div className="flex h-14 items-center gap-2 px-4 sm:gap-3 sm:px-6">
            <Sheet open={mobileOpen} onOpenChange={setMobileOpen}>
              <SheetTrigger asChild>
                <Button variant="ghost" size="icon" className="lg:hidden">
                  <Menu className="h-5 w-5" />
                </Button>
              </SheetTrigger>
              <SheetContent side="left" className="w-64 border-zinc-800 bg-zinc-900 p-0 text-white">
                <SheetHeader className="sr-only">
                  <SheetTitle>Навигация по разделам</SheetTitle>
                  <SheetDescription>Меню разделов MODULCONTROL</SheetDescription>
                </SheetHeader>
                <div className="flex items-center gap-2 px-5 py-5">
                  <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-emerald-500 text-zinc-950">
                    <Boxes className="h-4 w-4" />
                  </div>
                  <span className="text-sm font-bold">MODULCONTROL</span>
                </div>
                {navList}
              </SheetContent>
            </Sheet>

            <button
              onClick={() => setSearchOpen(true)}
              data-tour="search"
              className="flex h-9 w-full max-w-md items-center gap-2 rounded-lg border bg-zinc-50 px-3 text-sm text-zinc-400 transition-colors hover:bg-zinc-100"
            >
              <Search className="h-4 w-4" />
              <span className="hidden sm:inline">Поиск и команды: разделы, создание…</span>
              <span className="sm:hidden">Поиск и команды…</span>
              <kbd className="ml-auto hidden rounded border bg-white px-1.5 text-[10px] text-zinc-400 sm:inline-block">Ctrl+K</kbd>
            </button>

            <div className="ml-auto flex items-center gap-1">
              {/* R-02-002 (ТЗ 2.1): организация в верхней панели. Мультикомпания
                  (R-02-061): эндпоинта списка организаций нет — доступна одна
                  организация сессии, переключатель не показывается (честно). */}
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  {/* hidden ниже sm: на mobile остаётся только иконка-дубль (имя организации
                      скрыто ниже xl); информация доступна в меню пользователя и подзаголовке
                      дашборда — без этого топбар не помещается в 390px (+20px переполнения) */}
                  <Button variant="ghost" size="sm" className="hidden gap-1.5 px-2 sm:inline-flex" aria-label="Организация"
                          title={me.organization.name}>
                    <Building2 className="h-4 w-4 shrink-0" />
                    <span className="hidden max-w-40 truncate text-xs xl:inline">{me.organization.name}</span>
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="start" className="w-64">
                  <DropdownMenuLabel>
                    <div className="truncate">{me.organization.name}</div>
                    <div className="text-xs font-normal text-zinc-500">
                      {me.organization.org_code ? `Код: ${me.organization.org_code} · ` : ""}{me.organization.plan}
                    </div>
                  </DropdownMenuLabel>
                  <DropdownMenuSeparator />
                  <div className="px-2 py-1.5 text-xs text-zinc-500">
                    Мультикомпания (holding → компании): в сессии доступна одна организация —
                    переключатель появится вместе с API списка организаций.
                  </div>
                </DropdownMenuContent>
              </DropdownMenu>
              {/* R-02-002: период (контекст аналитики) */}
              <PeriodPicker />
              {canAi && (
                <Button variant="ghost" size="icon" onClick={() => onNavigate("assistant")}
                        aria-label="AI-ассистент" title="AI-ассистент" data-tour="assistant-top">
                  <Sparkles className="h-5 w-5" />
                </Button>
              )}
              <CreateMenu me={me} onNavigate={onNavigate} onCreateIntent={onCreateIntent} />
              <DropdownMenu open={notifOpen} onOpenChange={setNotifOpen}>
                <DropdownMenuTrigger asChild>
                  <Button variant="ghost" size="icon" className="relative" aria-label="Уведомления" data-tour="notifications">
                    <Bell className="h-5 w-5" />
                    {unread > 0 && (
                      <span className="absolute -right-0.5 -top-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-red-500 px-1 text-[10px] font-bold text-white">
                        {unread}
                      </span>
                    )}
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end" className="w-96">
                  <DropdownMenuLabel className="flex items-center justify-between">
                    Уведомления
                    {unread > 0 && (
                      <Button variant="ghost" size="sm" className="h-7 text-xs" onClick={markAllRead}>
                        Прочитать все
                      </Button>
                    )}
                  </DropdownMenuLabel>
                  <DropdownMenuSeparator />
                  <ScrollArea className="max-h-96">
                    {notifs.length === 0 && (
                      <div className="px-4 py-8 text-center text-sm text-zinc-400">Пока нет уведомлений</div>
                    )}
                    {notifs.map((n) => (
                      <div key={n.id} className={cn("flex gap-3 px-4 py-3 text-sm hover:bg-zinc-50", !n.read_at && "bg-sky-50/50")}>
                        <span className={cn("mt-1.5 h-2 w-2 shrink-0 rounded-full", SEV_TONE[n.severity] ?? "bg-zinc-400")} />
                        <div className="min-w-0">
                          <div className="font-medium">{n.title}</div>
                          {n.message && <div className="text-xs text-zinc-500">{n.message}</div>}
                          <div className="mt-1 text-[11px] text-zinc-400">{fmtDateTime(n.created_at)}</div>
                        </div>
                        {!n.read_at && (
                          <Button variant="ghost" size="icon" className="ml-auto h-6 w-6 shrink-0" onClick={() => markRead(n.id)} aria-label="Прочитать">
                            <X className="h-3.5 w-3.5" />
                          </Button>
                        )}
                      </div>
                    ))}
                  </ScrollArea>
                  <DropdownMenuSeparator />
                  {/* Настройки уведомлений (ТЗ 6.43, задача 26-g) */}
                  <DropdownMenuItem onClick={() => { setNotifOpen(false); setNotifPrefsOpen(true); }}>
                    <Settings className="mr-2 h-4 w-4" />
                    Настройки уведомлений
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>

              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button variant="ghost" className="gap-2 px-2" data-tour="user-menu">
                    <span className="flex h-7 w-7 items-center justify-center rounded-full bg-zinc-900 text-xs font-bold text-white">
                      {initials || "U"}
                    </span>
                    <span className="hidden text-sm sm:inline">{me.user.full_name || me.user.email}</span>
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end" className="w-64">
                  <DropdownMenuLabel>
                    <div>{me.user.full_name || me.user.email}</div>
                    <div className="text-xs font-normal text-zinc-500">{me.user.email}</div>
                  </DropdownMenuLabel>
                  <DropdownMenuSeparator />
                  <div className="px-2 py-1.5 text-xs text-zinc-500">
                    <div className="truncate">{me.organization.name}</div>
                    <div className="mt-1 flex flex-wrap items-center gap-1">
                      {me.roles.slice(0, 2).map((r) => (
                        <Badge key={r} variant="secondary" className="text-[10px]">{r}</Badge>
                      ))}
                      {me.organization.is_demo && <Badge className="bg-amber-100 text-amber-700 hover:bg-amber-100 text-[10px]">ДЕМО</Badge>}
                    </div>
                    {/* Тариф и счётчик пробного периода / подписки (запрос 12.1) */}
                    <div className="mt-2 flex items-center justify-between gap-2 rounded-md border bg-zinc-50 px-2 py-1.5">
                      <span className="flex items-center gap-1.5 font-medium text-zinc-700">
                        <Crown className="h-3.5 w-3.5 text-emerald-600" /> Тариф
                      </span>
                      <PlanBadge me={me} />
                    </div>
                  </div>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem onClick={() => setBillingOpen(true)}>
                    <Crown className="mr-2 h-4 w-4" />
                    {me.organization.billing?.expired || me.organization.billing?.plan === "FREE"
                      ? "Подключить тариф"
                      : "Тариф и оплата"}
                  </DropdownMenuItem>
                  <DropdownMenuItem onClick={() => onNavigate("learn")}>
                    <GraduationCap className="mr-2 h-4 w-4" /> Обучение и справка
                  </DropdownMenuItem>
                  <DropdownMenuItem onClick={() => window.dispatchEvent(new CustomEvent(START_TOUR_EVENT))}>
                    <PlayCircle className="mr-2 h-4 w-4" /> Вводный тур
                  </DropdownMenuItem>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem onClick={onLogout} className="text-red-600">
                    <LogOut className="mr-2 h-4 w-4" /> Выйти
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            </div>
          </div>
          {me.organization.billing?.expired && !me.organization.is_demo && (
            <TrialBanner me={me} onOpenBilling={() => setBillingOpen(true)} />
          )}
          {banner}
        </header>

        {/* Content */}
        <main className="min-w-0 flex-1 px-4 py-6 sm:px-6 lg:px-8">
          <div className="mx-auto max-w-7xl">{children}</div>
        </main>

        {/* Footer sticky bottom */}
        <footer className="mt-auto border-t bg-white">
          <div className="mx-auto flex max-w-7xl flex-col items-center justify-between gap-2 px-4 py-4 text-xs text-zinc-400 sm:flex-row sm:px-6">
            <span>MODULCONTROL · сквозной контроль коммерческого и проектного цикла</span>
            <span>Backend: FastAPI · UI: Next.js · AI: {aiSourceLabel(aiProvider)}</span>
          </div>
        </footer>
      </div>

      {/* Command Palette (R-06-005/051): команды создания, переходы, действия,
          глобальный поиск с фильтром типа (C-14) и секция «Горячие клавиши» */}
      <CommandPalette
        key={searchOpen ? "palette-open" : "palette-closed"}
        open={searchOpen}
        onOpenChange={setSearchOpen}
        me={me}
        currentView={current}
        onNavigate={onNavigate}
      />

      {/* Вводный тур (автозапуск при первом входе) */}
      <OnboardingTour me={me} />

      {/* Биллинг: диалог тарифов + напоминание за 24 ч до конца пробного периода (запрос 12.1) */}
      <BillingDialog open={billingOpen} onOpenChange={setBillingOpen} me={me} onChanged={onRefreshMe} />
      <TrialReminder me={me} onChanged={onRefreshMe} />

      {/* Предпочтения уведомлений: матрица каналы×категории (ТЗ 6.43, R-06-044); me — для бейджей подключения каналов */}
      <NotificationPrefsDialog open={notifPrefsOpen} onOpenChange={setNotifPrefsOpen} me={me} />
    </div>
  );
}

export function DemoBanner({ readOnly }: { readOnly?: boolean }) {
  return (
    <div className="flex items-center justify-center gap-2 bg-amber-400 px-4 py-1.5 text-xs font-medium text-amber-950">
      <Sparkles className="h-3.5 w-3.5" />
      {readOnly
        ? "Демо-режим: данные «Северного завода», доступ только для чтения."
        : "Демо-режим: данные «Северного завода». Изменения не влияют на продуктивную среду."}
    </div>
  );
}

export { statusLabel, statusTone };
