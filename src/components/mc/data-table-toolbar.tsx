"use client";

/**
 * R-06-048 (ТЗ ч.6): переиспользуемый тулбар таблиц + row-selection обвязка.
 * Композиция поверх shadcn/ui и помощников data-table.tsx:
 *  - поиск (SearchBox, дебаунс на вызывающей стороне);
 *  - выбор колонок (ColumnPicker из data-table.tsx, DropdownMenu+Checkbox);
 *  - row selection (useRowSelection + чекбокс-колонка, тач-таргет ≥44px);
 *  - bulk-панель (BulkActionsBar: действия передаются пропсами; для documents —
 *    серверный bulk `POST /{resource}/bulk-action` (whitelist: documents→reprocess),
 *    безопасный минимум — экспорт выбранных строк в CSV);
 *  - пейджер (PaginationBar из data-table.tsx: page/pageSize поверх API-пейджинга).
 *
 * Деградация без ошибок: колонок < 3 → пикер колонок не рендерится; действий нет →
 * в bulk-панели остаётся только «Снять выделение»; rows=[] → выбор пуст.
 */

import { useCallback, useState } from "react";
import type { LucideIcon } from "lucide-react";
import { Checkbox } from "@/components/ui/checkbox";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  ColumnPicker, PaginationBar, exportRowsCsv,
  useVisibleColumns, SortHead, sortRows, nextSortDir,
  type ColumnDef, type SortDir,
} from "@/components/mc/data-table";
import { Search, X } from "lucide-react";
import { cn } from "@/lib/utils";

/* --------------------------- Row selection --------------------------- */

/** Хук выбора строк таблицы (Set id). rows — ТЕКУЩАЯ страница (серверный пейджинг):
 *  чекбокс в шапке управляет только видимыми строками; при смене страницы
 *  вызывающий сбрасывает выбор через clear(). */
export function useRowSelection<T>(rows: T[], getId: (row: T) => string): {
  selectedIds: Set<string>;
  selectedRows: T[];
  count: number;
  isSelected: (id: string) => boolean;
  toggle: (id: string, on: boolean) => void;
  /** Чекбокс в шапке: все видимые выбраны → снять, иначе — выделить все видимые. */
  toggleAllVisible: () => void;
  allVisibleSelected: boolean;
  someVisibleSelected: boolean;
  clear: () => void;
} {
  const [ids, setIds] = useState<Set<string>>(new Set());

  const toggle = useCallback((id: string, on: boolean) => {
    setIds((prev) => {
      if (prev.has(id) === on) return prev; // нет изменения — тот же Set (без ререндера)
      const next = new Set(prev);
      if (on) next.add(id); else next.delete(id);
      return next;
    });
  }, []);

  const allVisible = rows.length > 0 && rows.every((r) => ids.has(getId(r)));
  const someVisible = rows.some((r) => ids.has(getId(r)));
  const selectedRows = rows.filter((r) => ids.has(getId(r)));

  const toggleAllVisible = useCallback(() => {
    setIds((prev) => {
      const everySelected = rows.length > 0 && rows.every((r) => prev.has(getId(r)));
      const next = new Set(prev);
      if (everySelected) {
        for (const r of rows) next.delete(getId(r));
      } else {
        for (const r of rows) next.add(getId(r));
      }
      return next;
    });
  }, [rows, getId]);

  const clear = useCallback(() => setIds(new Set()), []);

  return {
    selectedIds: ids,
    selectedRows,
    count: selectedRows.length,
    isSelected: (id) => ids.has(id),
    toggle,
    toggleAllVisible,
    allVisibleSelected: allVisible,
    someVisibleSelected: someVisible && !allVisible,
    clear,
  };
}

/* --------------------------- Чекбокс-колонка --------------------------- */

/** Чекбокс в шапке (th): выбрать/снять все видимые строки. */
export function SelectionHeaderCheckbox({ checked, indeterminate, onToggle, label }: {
  checked: boolean;
  indeterminate?: boolean;
  onToggle: () => void;
  label: string;
}) {
  return (
    <Checkbox
      checked={indeterminate ? "indeterminate" : checked}
      onCheckedChange={() => onToggle()}
      aria-label={label}
      className="h-5 w-5"
    />
  );
}

/** Чекбокс строки: крупный тач-таргет; клик не всплывает в строку-ссылку. */
export function SelectionCellCheckbox({ checked, onToggle, rowLabel }: {
  checked: boolean;
  onToggle: () => void;
  rowLabel: string;
}) {
  return (
    <Checkbox
      checked={checked}
      onCheckedChange={() => onToggle()}
      aria-label={`Выбрать: ${rowLabel}`}
      className="h-5 w-5"
      onClick={(e) => e.stopPropagation()}
    />
  );
}

/* ------------------------------ Поиск ------------------------------ */

export function SearchBox({ value, onChange, placeholder, ariaLabel, className }: {
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
  ariaLabel: string;
  className?: string;
}) {
  return (
    <div className={cn("relative min-w-56 max-w-sm flex-1", className)}>
      <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-zinc-400" aria-hidden />
      <Input
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder ?? "Поиск…"}
        aria-label={ariaLabel}
        className="h-11 pl-9"
      />
    </div>
  );
}

/* --------------------------- Bulk actions --------------------------- */

/** Действие над выбранными строками (передаётся пропсами — тулбар не знает ресурс).
 *  run(clearSelection): вызывающий сам замыкает выбранные строки своего списка. */
export interface BulkAction<T = unknown> {
  id: string;
  label: string;
  icon?: LucideIcon;
  /** Деструктивное действие — красная кнопка. */
  destructive?: boolean;
  run: (clearSelection: () => void) => void | Promise<void>;
}

/** Появляется при выборе; тач-таргеты ≥44px (min-h-11). */
export function BulkActionsBar({ count, unitLabel, actions, onClear, busy }: {
  count: number;
  unitLabel?: string;
  actions: BulkAction[];
  onClear: () => void;
  busy?: boolean;
}) {
  if (count === 0) return null;
  return (
    <div
      role="toolbar"
      aria-label={`Массовые действия: выбрано ${count}`}
      className="flex flex-wrap items-center gap-2 rounded-lg border border-sky-200 bg-sky-50 px-3 py-2"
    >
      <span className="mr-1 text-sm font-medium text-sky-900" aria-live="polite">
        Выбрано: {count}{unitLabel ? ` ${unitLabel}` : ""}
      </span>
      {actions.map((a) => (
        <Button
          key={a.id}
          size="sm"
          variant={a.destructive ? "destructive" : "outline"}
          disabled={busy}
          className="min-h-11"
          onClick={() => void Promise.resolve(a.run(onClear))}
        >
          {a.icon && <a.icon className="mr-1.5 h-4 w-4" aria-hidden />}
          {a.label}
        </Button>
      ))}
      <Button
        size="sm"
        variant="ghost"
        disabled={busy}
        className="min-h-11 text-zinc-500"
        onClick={onClear}
        aria-label="Снять выделение"
      >
        <X className="mr-1.5 h-4 w-4" aria-hidden /> Снять выделение
      </Button>
    </div>
  );
}

/* --------------------------- Составной тулбар --------------------------- */

/** Единый тулбар списка: bulk-панель (при выборе) + ряд «поиск · колонки · фильтры».
 *  Колонок < 3 → пикер скрыт (деградация без ошибок). */
export function DataTableToolbar({
  columns, visible, onToggleColumn,
  searchValue, onSearchChange, searchPlaceholder, searchLabel,
  selectedCount, unitLabel, bulkActions, bulkBusy, onClearSelection,
  children,
}: {
  columns: { key: string; label: string }[];
  visible: Set<string>;
  onToggleColumn: (key: string, next: boolean) => void;
  searchValue?: string;
  onSearchChange?: (v: string) => void;
  searchPlaceholder?: string;
  searchLabel?: string;
  selectedCount?: number;
  unitLabel?: string;
  bulkActions?: BulkAction[];
  bulkBusy?: boolean;
  onClearSelection?: () => void;
  children?: React.ReactNode;
}) {
  const hasSearch = searchValue !== undefined && !!onSearchChange;
  const hasBulk = (selectedCount ?? 0) > 0 && !!onClearSelection;
  return (
    <div className="space-y-2">
      {hasBulk && (
        <BulkActionsBar
          count={selectedCount ?? 0}
          unitLabel={unitLabel}
          actions={bulkActions ?? []}
          onClear={onClearSelection ?? (() => {})}
          busy={bulkBusy}
        />
      )}
      <div className="flex flex-wrap items-center gap-2">
        {hasSearch && (
          <SearchBox
            value={searchValue ?? ""}
            onChange={onSearchChange ?? (() => {})}
            placeholder={searchPlaceholder}
            ariaLabel={searchLabel ?? "Поиск по списку"}
          />
        )}
        {columns.length >= 3 && <ColumnPicker columns={columns} visible={visible} onToggle={onToggleColumn} />}
        {children}
      </div>
    </div>
  );
}

/* --------------------- Реэкспорт помощников data-table --------------------- */

export {
  ColumnPicker, PaginationBar, exportRowsCsv, useVisibleColumns,
  SortHead, sortRows, nextSortDir,
  type ColumnDef, type SortDir,
};
