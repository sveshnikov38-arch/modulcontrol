"use client";

/**
 * Command Palette (Ctrl/Cmd+K) — R-06-005 + R-06-051 (ТЗ 6.5, 6.50).
 * cmdk (ui/command): команды «Создать» (существующие диалоги CreateMenu через
 * событие mc:create), переходы по разделам (onNavigate), действия, глобальный
 * поиск /search (тот же эндпоинт, что был в поисковом диалоге), и секция
 * «Горячие клавиши» — документация клавиш в самой палитре.
 */

import { useEffect, useMemo, useRef, useState } from "react";
import {
  CommandDialog, CommandEmpty, CommandGroup, CommandInput, CommandItem,
  CommandList, CommandSeparator, CommandShortcut,
} from "@/components/ui/command";
import { Badge } from "@/components/ui/badge";
import { api, can, type Me } from "@/lib/mc-api";
import { cn } from "@/lib/utils";
import { START_TOUR_EVENT } from "@/lib/mc-onboarding";
import type { ViewKey } from "@/components/mc/app-shell";
import {
  BadgeCheck, Building2, ClipboardList, Crown, Factory, FileInput, FileText, FolderOpen,
  FolderPlus, Keyboard, LayoutDashboard, PackageSearch, PlayCircle, Search, Settings,
  ShieldAlert, Sparkles, Siren, Truck, Upload, UserPlus, Wallet,
} from "lucide-react";

/* ---- Типы результатов серверного поиска (тот же контракт, что был в app-shell) ---- */
interface SearchHit {
  entity_type: string;
  entity_id: string;
  title: string;
  subtitle: string | null;
  matched_by?: string;
}

type CreateKind = "lead" | "rfq" | "project" | "issue" | "contract" | "client";

/** Раздел → сущность быстрого создания по клавише «n» (R-06-051: контекст раздела). */
export function createKindForView(v: ViewKey): CreateKind | null {
  switch (v) {
    case "commercial": return "lead";
    case "projects": return "project";
    case "control": return "issue";
    case "dashboard": return "lead";
    case "procurement": return "rfq";
    default: return null;
  }
}

const SEARCH_TYPES: { key: string | null; label: string }[] = [
  { key: null, label: "Все" },
  { key: "project", label: "Проекты" },
  { key: "client", label: "Клиенты" },
  { key: "rfq", label: "RFQ" },
  { key: "equipment", label: "Оборудование" },
  { key: "document", label: "Документы" },
  { key: "contract", label: "Договоры" },
  { key: "purchase_order", label: "Закупки" },
  { key: "delivery", label: "Поставки" },
  { key: "issue", label: "Issues" },
  { key: "task", label: "Задачи" },
];

const NAV_ITEMS: { key: ViewKey; label: string; icon: React.ElementType; perm: string }[] = [
  { key: "dashboard", label: "Дашборд", icon: LayoutDashboard, perm: "project.read" },
  { key: "attention", label: "Центр внимания", icon: ShieldAlert, perm: "project.read" },
  { key: "commercial", label: "Коммерческий", icon: FileText, perm: "rfq.read" },
  { key: "projects", label: "Проекты", icon: ClipboardList, perm: "project.read" },
  { key: "procurement", label: "Закупки", icon: PackageSearch, perm: "procurement.read" },
  { key: "supply", label: "Поставки", icon: Truck, perm: "supply.read" },
  { key: "execution", label: "Исполнение", icon: Factory, perm: "execution.read" },
  { key: "finance", label: "Финансы", icon: Wallet, perm: "finance.read" },
  { key: "control", label: "Контроль", icon: ShieldAlert, perm: "issue.read" },
  { key: "documents", label: "Документы", icon: FolderOpen, perm: "document.read" },
  { key: "analytics", label: "Аналитика", icon: BadgeCheck, perm: "analytics.read" },
  { key: "assistant", label: "AI-ассистент", icon: Sparkles, perm: "ai.run" },
  { key: "learn", label: "Обучение", icon: PlayCircle, perm: "*" },
  { key: "catalog", label: "Каталог", icon: PackageSearch, perm: "equipment.read" },
  { key: "admin", label: "Настройки", icon: Settings, perm: "admin.settings" },
];

const HOTKEYS: { keys: string; label: string }[] = [
  { keys: "Ctrl/Cmd K", label: "Открыть/закрыть палитру команд" },
  { keys: "/", label: "Открыть палитру (фокус в поиск)" },
  { keys: "N", label: "Создать: сущность текущего раздела" },
  { keys: "Esc", label: "Закрыть палитру / диалог" },
  { keys: "Enter", label: "Открыть выбранный результат" },
  { keys: "↑ ↓", label: "Навигация по списку" },
];

export function CommandPalette({ open, onOpenChange, me, currentView, onNavigate }: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  me: Me;
  currentView: ViewKey;
  onNavigate: (v: ViewKey) => void;
}) {
  const [query, setQuery] = useState("");
  const [searchType, setSearchType] = useState<string | null>(null);
  const [results, setResults] = useState<SearchHit[]>([]);
  const [searchErr, setSearchErr] = useState<string | null>(null);
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Сброс состояния — через remount по key в app-shell (searchOpen), setState в эффекте запрещён

  // Серверный поиск с дебаунсом — только при непустом запросе (C-14: фильтр по типу);
  // setState только внутри таймаута/промиса — без синхронных вызовов в теле эффекта
  useEffect(() => {
    if (!open) return;
    const q = query.trim();
    if (debounceRef.current) clearTimeout(debounceRef.current);
    debounceRef.current = setTimeout(async () => {
      if (q.length < 2) { setResults([]); setSearchErr(null); return; }
      try {
        const typeQs = searchType ? `&entity_type=${encodeURIComponent(searchType)}` : "";
        const rows = await api<SearchHit[]>(`/search?q=${encodeURIComponent(q)}${typeQs}`);
        setResults(Array.isArray(rows) ? rows.slice(0, 8) : []);
        setSearchErr(null);
      } catch (e) {
        setResults([]);
        setSearchErr(e instanceof Error ? e.message : "Поиск недоступен");
      }
    }, 250);
    return () => { if (debounceRef.current) clearTimeout(debounceRef.current); };
  }, [query, open, searchType]);

  const q = query.trim().toLowerCase();

  const navItems = useMemo(
    () => NAV_ITEMS.filter((n) => (n.perm === "*" || can(me.permissions, n.perm))
      && (!q || n.label.toLowerCase().includes(q) || n.key.includes(q))),
    [me.permissions, q],
  );

  const createItems = useMemo(() => {
    const all: { kind: CreateKind; label: string; icon: React.ElementType; perm: string }[] = [
      { kind: "lead", label: "Лид", icon: UserPlus, perm: "lead.create" },
      { kind: "client", label: "Клиент", icon: Building2, perm: "client.create" },
      { kind: "rfq", label: "RFQ", icon: FileInput, perm: "rfq.create" },
      { kind: "project", label: "Проект", icon: FolderPlus, perm: "project.create" },
      { kind: "contract", label: "Договор", icon: FileText, perm: "contract.create" },
      { kind: "issue", label: "Проблема", icon: ShieldAlert, perm: "issue.create" },
    ];
    return all.filter((c) => can(me.permissions, c.perm) && (!q || `создать ${c.label}`.toLowerCase().includes(q)));
  }, [me.permissions, q]);

  const contextKind = createKindForView(currentView);
  const showHotkeys = !q || "горячие клавиши hotkeys keyboard".includes(q);

  function runCreate(kind: CreateKind) {
    onOpenChange(false);
    window.dispatchEvent(new CustomEvent("mc:create", { detail: kind }));
  }

  function gotoResult(hit: SearchHit) {
    onOpenChange(false);
    // Проект — одно history-событие: mc:open-project в page.tsx ставит view + hash #/projects/<id>
    if (hit.entity_type === "project") {
      window.dispatchEvent(new CustomEvent("mc:open-project", { detail: hit.entity_id }));
      return;
    }
    if (hit.entity_type === "issue") {
      window.dispatchEvent(new CustomEvent("mc:open-issue", { detail: hit.entity_id }));
      return;
    }
    const map: Record<string, ViewKey> = {
      rfq: "commercial", quote: "commercial", client: "commercial",
      purchase_order: "procurement", delivery: "supply", equipment: "catalog",
      document: "documents", document_chunk: "documents", contract: "projects", task: "execution",
    };
    onNavigate(map[hit.entity_type] ?? "dashboard");
  }

  return (
    <CommandDialog
      open={open}
      onOpenChange={onOpenChange}
      title="Command Palette"
      description="Команды, разделы, создание записей и глобальный поиск"
      shouldFilter={false}
      className="[&_[cmdk-group-heading]]:text-zinc-400"
    >
      <CommandInput
        placeholder="Команда, раздел или поиск: номер, название, артикул…"
        value={query}
        onValueChange={setQuery}
        aria-label="Палитра команд и поиск"
      />
      {/* Фильтр по типу объекта (C-14, ТЗ 6.4) — сохранён из поискового диалога W13 */}
      <div className="flex flex-wrap gap-1 border-b px-3 py-2" role="group" aria-label="Фильтр по типу объекта">
        {SEARCH_TYPES.map((t) => (
          <button
            key={t.key ?? "all"}
            type="button"
            onClick={() => setSearchType(t.key)}
            aria-pressed={searchType === t.key}
            className={cn(
              "cursor-pointer rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition-colors",
              searchType === t.key
                ? "border-zinc-900 bg-zinc-900 text-white"
                : "border-zinc-200 bg-white text-zinc-600 hover:bg-zinc-100",
            )}
          >
            {t.label}
          </button>
        ))}
      </div>
      <CommandList className="max-h-[380px]">
        <CommandEmpty>
          {q.length >= 2 && !searchErr ? "Ничего не найдено" : "Введите команду или поисковый запрос"}
        </CommandEmpty>

        {/* --- Результаты серверного поиска (R-02-014/053: агрегатор по списочным API) --- */}
        {searchErr && (
          <div className="mx-2 my-1 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700" role="alert">
            {searchErr}
          </div>
        )}
        {results.length > 0 && (
          <CommandGroup heading="Результаты поиска">
            {results.map((r) => (
              <CommandItem key={`${r.entity_type}-${r.entity_id}`} value={`search-${r.entity_type}-${r.entity_id}`}
                           onSelect={() => gotoResult(r)}>
                <Search className="shrink-0 text-zinc-400" />
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-medium">{r.title}</span>
                  {r.subtitle && <span className="block truncate text-xs text-zinc-400">{r.subtitle}</span>}
                </span>
                <Badge variant="outline" className="ml-auto shrink-0 text-[10px]">
                  {r.matched_by === "vector" ? "по смыслу" : r.entity_type}
                </Badge>
              </CommandItem>
            ))}
          </CommandGroup>
        )}
        {results.length > 0 && <CommandSeparator />}

        {/* --- Создать (R-06-062: пункты CreateMenu, те же диалоги) --- */}
        {createItems.length > 0 && (
          <CommandGroup heading="Создать">
            {createItems.map((c) => (
              <CommandItem key={c.kind} value={`create-${c.kind}`} onSelect={() => runCreate(c.kind)}>
                <c.icon className="shrink-0 text-zinc-400" />
                <span>Создать: {c.label}</span>
                {contextKind === c.kind && (
                  <CommandShortcut className="text-emerald-600">текущий раздел</CommandShortcut>
                )}
              </CommandItem>
            ))}
          </CommandGroup>
        )}

        {/* --- Переходы по разделам --- */}
        {navItems.length > 0 && (
          <CommandGroup heading="Переходы">
            {navItems.map((n) => (
              <CommandItem key={n.key} value={`nav-${n.key}`}
                           onSelect={() => { onOpenChange(false); onNavigate(n.key); }}>
                <n.icon className="shrink-0 text-zinc-400" />
                <span>{n.label}</span>
                {currentView === n.key && <CommandShortcut>вы здесь</CommandShortcut>}
              </CommandItem>
            ))}
          </CommandGroup>
        )}

        {/* --- Действия --- */}
        {(!q || "действия действия actions тур тариф обновить документ оборудование найти загрузить проблемы проекты аудит".includes(q)) && (
          <CommandGroup heading="Действия">
            {/* ТЗ 6.5: типовые команды палитры */}
            <CommandItem value="action-upload-document" onSelect={() => { onOpenChange(false); onNavigate("documents"); }}>
              <Upload className="shrink-0 text-zinc-400" /> Загрузить документ
            </CommandItem>
            <CommandItem value="action-find-equipment" onSelect={() => { onOpenChange(false); onNavigate("catalog"); }}>
              <PackageSearch className="shrink-0 text-zinc-400" /> Найти оборудование (каталог)
            </CommandItem>
            <CommandItem value="action-attention" onSelect={() => { onOpenChange(false); onNavigate("attention"); }}>
              <Siren className="shrink-0 text-zinc-400" /> Открыть проблемные проекты (центр внимания)
            </CommandItem>
            <CommandItem value="action-tour" onSelect={() => { onOpenChange(false); window.dispatchEvent(new CustomEvent(START_TOUR_EVENT)); }}>
              <PlayCircle className="shrink-0 text-zinc-400" /> Запустить вводный тур
            </CommandItem>
            <CommandItem value="action-billing" onSelect={() => { onOpenChange(false); window.dispatchEvent(new CustomEvent("mc:open-billing")); }}>
              <Crown className="shrink-0 text-zinc-400" /> Тариф и оплата
            </CommandItem>
          </CommandGroup>
        )}

        {/* --- Горячие клавиши (R-06-051: документация в палитре) --- */}
        {showHotkeys && (
          <CommandGroup heading="Горячие клавиши">
            {HOTKEYS.map((h) => (
              <CommandItem key={h.keys} disabled value={`hotkey-${h.keys}`}
                           className="aria-disabled:pointer-events-none aria-disabled:opacity-80">
                <Keyboard className="shrink-0 text-zinc-400" />
                <span className="text-zinc-600">{h.label}</span>
                <CommandShortcut className={cn("ml-auto font-mono")}>{h.keys}</CommandShortcut>
              </CommandItem>
            ))}
          </CommandGroup>
        )}
      </CommandList>
    </CommandDialog>
  );
}
