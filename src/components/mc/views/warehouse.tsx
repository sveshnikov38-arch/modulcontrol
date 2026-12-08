"use client";

/**
 * Wave 3 (направление B): складской учёт внутри раздела «Поставки» (ТЗ 6.62,
 * Part 2 §1: SUPPLY = Shipments/Deliveries/Warehouse/Shortages).
 *
 * РЕАЛЬНЫЙ ОБЪЁМ backend (аудит GAP-071, Q12): справочники складов (/warehouses),
 * остатки (/stock: quantity/reserved/available), позиции (/stock-items).
 * Поступления из приёмки, списания, резервы и перемещения НЕ реализованы в
 * backend — поэтому здесь ПРОСМОТР, без имитации операций. Прямых связей
 * остатков с поставками/проектами в модели нет (честная пометка в карточке).
 */

import { useEffect, useMemo, useState } from "react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, apiList, can, type Me } from "@/lib/mc-api";
import { fmtDateTime } from "@/lib/mc-format";
import { cn } from "@/lib/utils";
import { Boxes, Info, RefreshCw, Search } from "lucide-react";
import { toneBadge } from "./dashboard";

interface WarehouseRow {
  id: string; name: string; address?: string | null; status: string;
}

interface StockRow {
  id: string;
  warehouse_id: string; warehouse: string | null;
  equipment_id: string; equipment: string | null;
  quantity: number; reserved: number; available: number;
  updated_at: string | null;
}

export function WarehouseSection({ me }: { me?: Me }) {
  const canRead = !me || can(me.permissions, "warehouse.read");

  const [warehouses, setWarehouses] = useState<WarehouseRow[] | null>(null);
  const [stock, setStock] = useState<StockRow[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  const [busy, setBusy] = useState(false);

  const [whFilter, setWhFilter] = useState<string>("ALL");
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState<StockRow | null>(null);

  useEffect(() => {
    if (!canRead) return;
    let alive = true;
    apiList<WarehouseRow>("/warehouses?page_size=100")
      .then((r) => { if (alive) setWarehouses(r.rows); })
      .catch((e) => { if (alive) setErr(e instanceof Error ? e.message : "Ошибка загрузки складов"); });
    api<StockRow[]>("/stock")
      .then((r) => { if (alive) { setStock(r); setErr(null); } })
      .catch((e) => { if (alive) setErr(e instanceof Error ? e.message : "Ошибка загрузки остатков"); });
    return () => { alive = false; };
  }, [retry, canRead]);

  const filtered = useMemo(() => {
    let rows = stock ?? [];
    if (whFilter !== "ALL") rows = rows.filter((s) => s.warehouse_id === whFilter);
    if (search.trim()) {
      const q = search.trim().toLowerCase();
      rows = rows.filter((s) =>
        (s.equipment ?? "").toLowerCase().includes(q) || (s.warehouse ?? "").toLowerCase().includes(q));
    }
    return rows;
  }, [stock, whFilter, search]);

  if (!canRead) {
    return (
      <div className="rounded-xl border border-amber-200 bg-amber-50 p-8 text-center">
        <p className="font-medium text-amber-800">Недостаточно прав (warehouse.read)</p>
        <p className="mt-1 text-sm text-amber-700">Складские остатки доступны ролям с правом warehouse.read.</p>
      </div>
    );
  }

  const whName = (id: string) => warehouses?.find((w) => w.id === id)?.name ?? null;

  return (
    <div className="space-y-6">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h2 className="text-lg font-semibold tracking-tight">Склад</h2>
          <p className="text-sm text-zinc-500">
            Справочники складов и остатки (quantity / reserved / available). Данные — из backend
            (/warehouses, /stock). Свежесть позиции видна по updated_at (ТЗ 12.85: устаревшие
            данные не выдаются за актуальные).
          </p>
        </div>
        <Button size="sm" variant="outline" disabled={busy} onClick={() => setRetry((n) => n + 1)} aria-label="Обновить склад">
          <RefreshCw className={cn("mr-1 h-3.5 w-3.5", busy && "animate-spin")} /> Обновить
        </Button>
      </div>

      {err && (
        <Alert variant="destructive">
          <AlertDescription className="flex items-center justify-between gap-2">
            <span>{err}</span>
            <Button size="sm" variant="outline" className="h-7 shrink-0" onClick={() => setRetry((n) => n + 1)}>
              <RefreshCw className="mr-1 h-3 w-3" /> Повторить
            </Button>
          </AlertDescription>
        </Alert>
      )}

      {/* Справочник складов */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base"><Boxes className="h-4 w-4" /> Склады</CardTitle>
          <CardDescription>Справочник мест хранения (organization-scoped)</CardDescription>
        </CardHeader>
        <CardContent className="p-0">
          {!warehouses && !err && <div className="p-4"><Skeleton className="h-16" /></div>}
          {warehouses && warehouses.length === 0 && (
            <div className="py-6 text-center text-sm text-zinc-400">Складов нет — создаются через API/seed</div>
          )}
          {warehouses && warehouses.length > 0 && (
            <div className="flex flex-wrap gap-2 p-4">
              {warehouses.map((w) => (
                <div key={w.id} className="rounded-lg border border-zinc-200 px-3 py-2">
                  <div className="flex items-center gap-2 text-sm font-medium">
                    {w.name}
                    <Badge variant="outline" className={cn("px-1 py-0 text-[10px]", toneBadge(w.status))}>{w.status}</Badge>
                  </div>
                  {w.address && <div className="text-xs text-zinc-500">{w.address}</div>}
                  <div className="text-[10px] text-zinc-400">
                    позиций: {stock?.filter((s) => s.warehouse_id === w.id).length ?? "…"}
                  </div>
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      {/* Остатки */}
      <Card>
        <CardHeader className="gap-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <CardTitle className="text-base">Остатки по позициям</CardTitle>
              <CardDescription>
                available = quantity − reserved. Клик по строке — карточка позиции.
              </CardDescription>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Select value={whFilter} onValueChange={setWhFilter}>
                <SelectTrigger className="h-8 w-48" aria-label="Фильтр по складу"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="ALL">Все склады</SelectItem>
                  {(warehouses ?? []).map((w) => (
                    <SelectItem key={w.id} value={w.id}>{w.name}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <div className="relative">
                <Search className="absolute left-2 top-2.5 h-3.5 w-3.5 text-zinc-400" />
                <Input value={search} onChange={(e) => setSearch(e.target.value)}
                       placeholder="Позиция или склад…" className="h-8 w-48 pl-7" aria-label="Поиск по остаткам" />
              </div>
            </div>
          </div>
        </CardHeader>
        <CardContent className="p-0">
          {!stock && !err && <div className="p-4"><Skeleton className="h-40" /></div>}
          {stock && (
            <div className="max-h-96 overflow-y-auto">
              <Table>
                <TableHeader className="sticky top-0 bg-white">
                  <TableRow>
                    <TableHead>Позиция (оборудование)</TableHead>
                    <TableHead>Склад</TableHead>
                    <TableHead className="text-right">Всего</TableHead>
                    <TableHead className="text-right">Резерв</TableHead>
                    <TableHead className="text-right">Доступно</TableHead>
                    <TableHead>Обновлено</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {filtered.map((s) => (
                    <TableRow key={s.id} className="cursor-pointer hover:bg-zinc-50" onClick={() => setSelected(s)}>
                      <TableCell className="font-medium">{s.equipment ?? s.equipment_id}</TableCell>
                      <TableCell>{s.warehouse ?? whName(s.warehouse_id) ?? s.warehouse_id}</TableCell>
                      <TableCell className="text-right">{s.quantity}</TableCell>
                      <TableCell className="text-right">{s.reserved}</TableCell>
                      <TableCell className={cn("text-right font-semibold", s.available <= 0 && "text-amber-600")}>{s.available}</TableCell>
                      <TableCell className="whitespace-nowrap text-xs text-zinc-500">{s.updated_at ? fmtDateTime(s.updated_at) : "—"}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              {filtered.length === 0 && (
                <div className="py-8 text-center text-sm text-zinc-400">
                  {stock.length === 0
                    ? "Остатков нет: приёмка поставок не наполняет склад автоматически (GAP-071, владелец — решение Q12); позиции ведутся вручную"
                    : "По фильтру ничего не найдено"}
                </div>
              )}
            </div>
          )}
        </CardContent>
      </Card>

      {/* Карточка позиции */}
      <Dialog open={!!selected} onOpenChange={(o) => !o && setSelected(null)}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>Складская позиция</DialogTitle>
            <DialogDescription>Просмотр доступных сведений и связей</DialogDescription>
          </DialogHeader>
          {selected && (
            <div className="space-y-3 text-sm">
              <div className="grid grid-cols-2 gap-2">
                <Field label="Оборудование" value={selected.equipment ?? selected.equipment_id} />
                <Field label="Склад" value={selected.warehouse ?? whName(selected.warehouse_id) ?? selected.warehouse_id} />
                <Field label="Всего (quantity)" value={String(selected.quantity)} />
                <Field label="Резерв (reserved)" value={String(selected.reserved)} />
                <Field label="Доступно (available)" value={String(selected.available)} />
                <Field label="Обновлено" value={selected.updated_at ? fmtDateTime(selected.updated_at) : "—"} />
              </div>
              <Alert>
                <Info className="h-4 w-4" />
                <AlertDescription className="text-xs">
                  Прямые связи с поставками/проектами в модели остатков отсутствуют: потребность проектов
                  в этом оборудовании видна в «Закупках» (Demand Engine, источник STOCK), движение запасов
                  из приёмки не автоматизировано (GAP-071). Операции поступления/списания/резерва/перемещения
                  в backend не реализованы — в интерфейсе не имитируются.
                </AlertDescription>
              </Alert>
            </div>
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
}

function Field({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div className="text-xs text-zinc-500">{label}</div>
      <div className="font-medium">{value}</div>
    </div>
  );
}
