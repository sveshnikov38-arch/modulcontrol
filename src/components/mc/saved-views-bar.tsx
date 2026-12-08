"use client";

/**
 * Панель сохранённых видов (saved views, ТЗ PART 6 UX): общий тулбар для списков
 * коммерции (RFQ, КП). Рядом с фильтрами: Select видов + «Сохранить вид» + удаление.
 * API: GET /saved-views?resource={r} → {data: SavedView[]};
 *      POST /saved-views {resource, name, filters, sort, is_default?} → {data: SavedView};
 *      PATCH /saved-views/{id}; DELETE /saved-views/{id}.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from "@/components/ui/select";
import { api } from "@/lib/mc-api";
import { cn } from "@/lib/utils";
import { BookmarkPlus, Loader2, Star, Trash2 } from "lucide-react";
import { useToast } from "@/hooks/use-toast";

export interface SavedView {
  id: string;
  resource: string;
  name: string;
  filters: Record<string, unknown>;
  sort?: Record<string, unknown> | null;
  is_default?: boolean;
  created_at?: string;
}

export interface SavedViewSelection {
  filters: Record<string, unknown>;
  sort?: Record<string, unknown>;
}

interface SavedViewsBarProps {
  resource: string;
  /** Снимок текущих фильтров списка (собирается в родителе из его state'ов). */
  filters: Record<string, unknown>;
  sort?: Record<string, unknown>;
  /** Применить вид: родитель раскладывает filters/sort обратно в свои state'ы. */
  onApply: (view: SavedViewSelection) => void;
  /** Сброс к «Все» (родитель очищает свои фильтры). */
  onClear: () => void;
}

const EMPTY = "all";

/** R-06-049: область видимости сохранённых видов.
 *  БЭКЕНД: SavedView (app/models/collaboration.py) НЕ имеет поля scope/visibility —
 *  вид строго личная (user_id). Поэтому честно: MY работает на /saved-views;
 *  TEAM/COMPANY показывают пустой список + бейдж «scope требует backend-схемы (W15-D)»,
 *  сохранение с TEAM/COMPANY блокируется тем же сообщением. Никакого фейка.
 *  Потребность схемы зафиксирована в дельте W15-B1. */
type ViewScope = "my" | "team" | "company";

const SCOPE_OPTIONS: { value: ViewScope; label: string }[] = [
  { value: "my", label: "Мои" },
  { value: "team", label: "Команда" },
  { value: "company", label: "Компания" },
];
const SCOPE_BACKEND_NOTE = "scope требует backend-схемы (W15-D)";

function sameSnapshot(a: Record<string, unknown>, b: Record<string, unknown>): boolean {
  return JSON.stringify(a ?? {}) === JSON.stringify(b ?? {});
}

export function SavedViewsBar({ resource, filters, sort, onApply, onClear }: SavedViewsBarProps) {
  const { toast } = useToast();
  const [views, setViews] = useState<SavedView[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [name, setName] = useState("");
  const [isDefault, setIsDefault] = useState(false);
  // R-06-049: область видов (MY работает; TEAM/COMPANY — честная заглушка до схемы W15-D)
  const [scope, setScope] = useState<ViewScope>("my");

  const load = useCallback(() => {
    api<SavedView[]>(`/saved-views?resource=${encodeURIComponent(resource)}`)
      .then((d) => setViews(Array.isArray(d) ? d : []))
      .catch(() => setViews([]));
  }, [resource]);
  useEffect(() => { load(); }, [load]);

  const scopeReady = scope === "my";

  /** Активный вид — чей снимок фильтров совпадает с текущим состоянием списка. */
  const activeId = useMemo(() => {
    if (!views) return EMPTY;
    const found = views.find(
      (v) => sameSnapshot(v.filters ?? {}, filters) && sameSnapshot((v.sort ?? {}) as Record<string, unknown>, sort ?? {}),
    );
    return found?.id ?? EMPTY;
  }, [views, filters, sort]);

  const activeView = views?.find((v) => v.id === activeId) ?? null;

  function applyView(v: SavedView) {
    onApply({ filters: v.filters ?? {}, sort: (v.sort ?? undefined) as SavedViewSelection["sort"] });
  }

  async function save() {
    const trimmed = name.trim();
    if (!trimmed || busy) return;
    setBusy(true);
    try {
      const body: Record<string, unknown> = {
        resource,
        name: trimmed,
        filters: { ...filters },
        sort: sort ?? null,
      };
      if (isDefault) body.is_default = true;
      const created = await api<SavedView>("/saved-views", { method: "POST", body });
      toast({ title: "Вид сохранён", description: `«${trimmed}» · фильтры зафиксированы${isDefault ? " · по умолчанию" : ""}` });
      setDialogOpen(false);
      setName("");
      setIsDefault(false);
      load();
      if (created?.id) applyView(created);
    } catch (e) {
      toast({ title: "Вид не сохранён", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally {
      setBusy(false);
    }
  }

  /** Звёздочка: сделать видом по умолчанию (PATCH) / снять флаг. */
  async function toggleDefault(v: SavedView) {
    if (busy) return;
    setBusy(true);
    try {
      await api(`/saved-views/${v.id}`, { method: "PATCH", body: { is_default: !v.is_default } });
      toast({ title: !v.is_default ? "Вид по умолчанию обновлён" : "Признак «по умолчанию» снят", description: `«${v.name}»` });
      load();
    } catch (e) {
      toast({ title: "Не удалось обновить вид", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally {
      setBusy(false);
    }
  }

  async function remove(v: SavedView) {
    if (busy) return;
    setBusy(true);
    try {
      await api(`/saved-views/${v.id}`, { method: "DELETE" });
      toast({ title: "Вид удалён", description: `«${v.name}»` });
      load();
      onClear();
    } catch (e) {
      toast({ title: "Не удалось удалить вид", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {/* R-06-049: селектор области MY/TEAM/COMPANY (§6.48 Saved Views) */}
      <Select value={scope} onValueChange={(v) => setScope(v as ViewScope)}>
        <SelectTrigger size="sm" className="w-[130px]" aria-label="Область сохранённых видов">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {SCOPE_OPTIONS.map((s) => (
            <SelectItem key={s.value} value={s.value}>{s.label}</SelectItem>
          ))}
        </SelectContent>
      </Select>

      {scopeReady ? (
        <>
          <Select
            value={activeId}
            onValueChange={(id) => {
              if (id === EMPTY) { onClear(); return; }
              const v = views?.find((x) => x.id === id);
              if (v) applyView(v);
            }}
          >
            <SelectTrigger size="sm" className="w-[190px]" aria-label="Сохранённые виды">
              <SelectValue placeholder="Виды" />
            </SelectTrigger>
            <SelectContent className="max-h-72 overflow-y-auto">
              <SelectItem value={EMPTY}>Все</SelectItem>
              {(views ?? []).map((v) => (
                <SelectItem key={v.id} value={v.id}>
                  <span className="flex items-center gap-1.5">
                    {v.is_default && <Star aria-hidden className="h-3 w-3 fill-amber-400 text-amber-400" />}
                    <span className="truncate">{v.name}</span>
                  </span>
                </SelectItem>
              ))}
            </SelectContent>
          </Select>

          {activeView && (
            <>
              <Button
                size="icon"
                variant="ghost"
                className={cn("h-8 w-8", activeView.is_default ? "text-amber-500" : "text-zinc-400 hover:text-amber-500")}
                disabled={busy}
                onClick={() => toggleDefault(activeView)}
                aria-label={activeView.is_default ? "Снять «по умолчанию»" : "Сделать видом по умолчанию"}
                title={activeView.is_default ? "Вид по умолчанию (нажмите, чтобы снять)" : "Сделать видом по умолчанию"}
              >
                <Star className={cn("h-4 w-4", activeView.is_default && "fill-amber-400")} />
              </Button>
              <Button
                size="icon"
                variant="ghost"
                className="h-8 w-8 text-red-500 hover:bg-red-50 hover:text-red-600"
                disabled={busy}
                onClick={() => remove(activeView)}
                aria-label={`Удалить вид «${activeView.name}»`}
                title={`Удалить вид «${activeView.name}»`}
              >
                {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Trash2 className="h-4 w-4" />}
              </Button>
            </>
          )}

          <Button size="sm" variant="outline" disabled={busy} onClick={() => { setName(""); setIsDefault(false); setDialogOpen(true); }}>
            <BookmarkPlus className="mr-1.5 h-3.5 w-3.5" /> Сохранить вид
          </Button>
        </>
      ) : (
        <>
          {/* Честная деградация: список пуст — общих/командных видов в схеме нет */}
          <Select value={EMPTY} onValueChange={() => onClear()} disabled>
            <SelectTrigger size="sm" className="w-[190px]" aria-label="Сохранённые виды (область без backend-схемы)">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={EMPTY}>Нет общих видов</SelectItem>
            </SelectContent>
          </Select>
          <Badge variant="outline" className="border-amber-300 bg-amber-50 text-[10px] text-amber-800" title={`GET/POST /saved-views${scope === "team" ? " (TEAM)" : " (COMPANY)"}: ${SCOPE_BACKEND_NOTE}`}>
            {SCOPE_BACKEND_NOTE}
          </Badge>
          {/* Сохранение в TEAM/COMPANY блокировано честно: модель/эндпоинт не принимают scope */}
          <Button
            size="sm"
            variant="outline"
            disabled
            title={`Сохранение видов с областью «${SCOPE_OPTIONS.find((s) => s.value === scope)?.label}» недоступно: ${SCOPE_BACKEND_NOTE}`}
          >
            <BookmarkPlus className="mr-1.5 h-3.5 w-3.5" /> Сохранить вид
          </Button>
        </>
      )}

      <Dialog open={dialogOpen} onOpenChange={(o) => { if (!busy) setDialogOpen(o); }}>
        <DialogContent className="sm:max-w-sm">
          <DialogHeader>
            <DialogTitle>Сохранить вид</DialogTitle>
            <DialogDescription>
              Текущие фильтры списка будут сохранены под именем — их можно быстро включать из Select.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <div className="space-y-1.5">
              <Label htmlFor="saved-view-name">Название</Label>
              <Input
                id="saved-view-name"
                value={name}
                onChange={(e) => setName(e.target.value)}
                onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); void save(); } }}
                placeholder="Например: Активные RFQ"
                autoFocus
              />
            </div>
            <label className="flex items-center gap-2 text-sm">
              <Checkbox checked={isDefault} onCheckedChange={(v) => setIsDefault(v === true)} />
              Вид по умолчанию
            </label>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setDialogOpen(false)} disabled={busy}>Отмена</Button>
            <Button onClick={() => void save()} disabled={busy || !name.trim()}>
              {busy ? <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" /> : <BookmarkPlus className="mr-1.5 h-3.5 w-3.5" />}
              Сохранить
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
