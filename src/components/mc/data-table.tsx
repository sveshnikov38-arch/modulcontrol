"use client";

/**
 * Переиспользуемые элементы таблиц (R-06-048: sorting/filtering/column selection/
 * pagination/search/export + bulk). Клиентские помощники поверх shadcn Table:
 * выбор колонок с запоминанием в localStorage, пейджер по meta.total, экспорт CSV
 * текущей выборки (для ресурсов без серверного /export/{resource}).
 */

import { useState } from "react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu, DropdownMenuCheckboxItem, DropdownMenuContent,
  DropdownMenuLabel, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from "@/components/ui/select";
import { cn } from "@/lib/utils";
import { ChevronLeft, ChevronRight, Columns3, Download } from "lucide-react";

/* ----------------------------- Выбор колонок ----------------------------- */

export interface ColumnDef<T> {
  key: string;
  label: string;
  /** Значение ячейки для CSV-экспорта (строка по умолчанию — String(value)). */
  value?: (row: T) => string | number | null;
}

const COLS_KEY = "mc_columns";

function loadCols(resource: string): string[] | null {
  try {
    const raw = localStorage.getItem(`${COLS_KEY}:${resource}`);
    return raw ? (JSON.parse(raw) as string[]) : null;
  } catch {
    return null;
  }
}

/** Видимые колонки списка с персистом в localStorage. Ресурс фиксирован для
 *  экземпляра компонента: при смене набора колонок используйте remount по key. */
export function useVisibleColumns(resource: string, allKeys: string[]): [Set<string>, (key: string, visible: boolean) => void] {
  const [visible, setVisible] = useState<Set<string>>(() => {
    const saved = loadCols(resource);
    return new Set(saved && saved.length > 0 ? saved.filter((k) => allKeys.includes(k)) : allKeys);
  });
  function toggle(key: string, next: boolean) {
    setVisible((prev) => {
      const nextSet = new Set(next ? [...prev, key] : [...prev].filter((k) => k !== key));
      // Нельзя скрыть все колонки — хотя бы одна остаётся
      if (nextSet.size === 0) return prev;
      try { localStorage.setItem(`${COLS_KEY}:${resource}`, JSON.stringify([...nextSet])); } catch { /* noop */ }
      return nextSet;
    });
  }
  return [visible, toggle];
}

export function ColumnPicker({ columns, visible, onToggle }: {
  columns: { key: string; label: string }[];
  visible: Set<string>;
  onToggle: (key: string, visible: boolean) => void;
}) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button size="sm" variant="outline" aria-label="Колонки таблицы" title="Показ колонок">
          <Columns3 className="mr-1.5 h-3.5 w-3.5" /> Колонки
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="max-h-80 overflow-y-auto">
        <DropdownMenuLabel>Колонки таблицы</DropdownMenuLabel>
        {columns.map((c) => (
          <DropdownMenuCheckboxItem
            key={c.key}
            checked={visible.has(c.key)}
            onCheckedChange={(v) => onToggle(c.key, v === true)}
            onSelect={(e) => e.preventDefault()}
            aria-label={`Колонка ${c.label}`}
          >
            {c.label}
          </DropdownMenuCheckboxItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/* -------------------------------- Пейджер -------------------------------- */

export function PaginationBar({ page, pageSize, total, onPage, onPageSize }: {
  page: number;
  pageSize: number;
  total: number;
  onPage: (page: number) => void;
  onPageSize: (size: number) => void;
}) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  const from = total === 0 ? 0 : (page - 1) * pageSize + 1;
  const to = Math.min(total, page * pageSize);
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 border-t px-4 py-2.5 text-sm text-zinc-500">
      <span aria-live="polite">
        Показано {from}–{to} из {total}
      </span>
      <div className="flex items-center gap-2">
        <Select value={String(pageSize)} onValueChange={(v) => onPageSize(Number(v))} aria-label="Строк на странице">
          <SelectTrigger size="sm" className="w-[130px]"><SelectValue /></SelectTrigger>
          <SelectContent>
            {[25, 50, 100].map((n) => (
              <SelectItem key={n} value={String(n)}>{n} / стр.</SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Button size="icon" variant="outline" className="h-8 w-8" disabled={page <= 1}
                onClick={() => onPage(page - 1)} aria-label="Предыдущая страница">
          <ChevronLeft className="h-4 w-4" />
        </Button>
        <span className="min-w-16 text-center text-xs" title={`Страница ${page} из ${pages}`}>
          {page} / {pages}
        </span>
        <Button size="icon" variant="outline" className="h-8 w-8" disabled={page >= pages}
                onClick={() => onPage(page + 1)} aria-label="Следующая страница">
          <ChevronRight className="h-4 w-4" />
        </Button>
      </div>
    </div>
  );
}

/* ------------------------- Экспорт CSV (клиент) ------------------------- */

/** CSV для текущей (отфильтрованной/отсортированной) выборки. BOM — Excel-совместимость. */
export function exportRowsCsv<T>(rows: T[], columns: ColumnDef<T>[], filename: string): void {
  const esc = (v: string | number | null) => {
    const s = v === null || v === undefined ? "" : String(v);
    return /[",;\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  const head = columns.map((c) => esc(c.label)).join(";");
  const body = rows.map((r) => columns.map((c) => esc(c.value ? c.value(r) : String((r as Record<string, unknown>)[c.key] ?? ""))).join(";"));
  const csv = "\uFEFF" + [head, ...body].join("\n");
  const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

export function ExportCsvButton<T>({ rows, columns, filename, label = "Экспорт CSV" }: {
  rows: T[];
  columns: ColumnDef<T>[];
  filename: string;
  label?: string;
}) {
  return (
    <Button size="sm" variant="outline" onClick={() => exportRowsCsv(rows, columns, filename)}
            aria-label={label} title="Выгрузить текущую выборку в CSV">
      <Download className="mr-1.5 h-3.5 w-3.5" /> {label}
    </Button>
  );
}

/* --------------------- Клиентская сортировка списков --------------------- */

export type SortDir = "asc" | "desc" | null;

/** Переключатель сортировки asc → desc → null (как внастольных таблицах). */
export function nextSortDir(current: SortDir): SortDir {
  return current === null ? "asc" : current === "asc" ? "desc" : null;
}

export function sortRows<T>(rows: T[], key: string | null, dir: SortDir): T[] {
  if (!key || !dir) return rows;
  const sorted = [...rows].sort((a, b) => {
    const av = (a as Record<string, unknown>)[key];
    const bv = (b as Record<string, unknown>)[key];
    const an = typeof av === "number" ? av : av == null ? NaN : Number(av);
    const bn = typeof bv === "number" ? bv : bv == null ? NaN : Number(bv);
    let cmp: number;
    if (!Number.isNaN(an) && !Number.isNaN(bn) && av !== "" && bv !== "") cmp = an - bn;
    else cmp = String(av ?? "").localeCompare(String(bv ?? ""), "ru");
    return dir === "asc" ? cmp : -cmp;
  });
  return sorted;
}

/** Кнопка-заголовок с индикатором сортировки (a11y: aria-sort на уровне ячейки задаёт вызывающий). */
export function SortHead({ label, dir, onClick, className }: {
  label: string;
  dir: SortDir;
  onClick: () => void;
  className?: string;
}) {
  return (
    <button type="button" onClick={onClick}
            className={cn("inline-flex items-center gap-1 text-left hover:text-zinc-900", className)}
            aria-label={`Сортировать по «${label}»`}>
      {label}
      <span className={cn("text-[10px]", dir ? "text-zinc-900" : "text-zinc-300")} aria-hidden>
        {dir === "asc" ? "▲" : dir === "desc" ? "▼" : "↕"}
      </span>
    </button>
  );
}
