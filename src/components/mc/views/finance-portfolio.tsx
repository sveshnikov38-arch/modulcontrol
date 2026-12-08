"use client";

/**
 * Wave 3 (направление A): полноценная рабочая область «Финансы».
 *
 * Портфельная сводка из ЕДИНОГО канона (/finance/portfolio — Planned/Committed/
 * Actual/Forecast раздельно) + переходы к проектам (карточка → вкладка «Финансы»)
 * и к первоисточникам записей затрат/выручки (/costs, /revenues — generic CRUD).
 *
 * Инварианты: никаких новых формул во frontend; прогноз помечается «прогноз,
 * не факт»; незакрытые обязательства (COMMITTED) не смешиваются с фактом (ACTUAL);
 * ошибки честные (err-контракт с повтором), пустые состояния — честные.
 */

import { useEffect, useMemo, useState } from "react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, apiList, can, type Me } from "@/lib/mc-api";
import { fmtDate, fmtMoney, fmtPercent, statusLabel } from "@/lib/mc-format";
import { cn } from "@/lib/utils";
import { AlertTriangle, ExternalLink, RefreshCw, Wallet } from "lucide-react";
import { toneBadge } from "./dashboard";

/* --------------------------- типы ответов backend --------------------------- */

interface PortfolioRow {
  project: { id: string; number: string; name: string; status: string; health_status: string };
  planned: { revenue: number | null; cost: number | null; margin: number | null; percent: number | null };
  baseline: { revenue: number; cost: number; margin: number; name: string } | null;
  committed: { total: number | null; open: number | null };
  actual: { cost: number | null; revenue: number | null; margin: number | null; percent: number | null; complete: boolean | null };
  current: { cost: number | null; margin: number | null; percent: number | null };
  forecast: { amount: number | null; percent: number | null; complete: boolean | null; revenue_basis: string | null };
  has_facts: boolean;
  warnings: { type: string; note?: string; [k: string]: unknown }[];
}

interface PortfolioData {
  rows: PortfolioRow[];
  totals: {
    planned_revenue: number; planned_cost: number; committed_total: number; committed_open: number;
    actual_cost: number; recognized_revenue: number; current_cost: number; current_margin: number;
    forecast_margin: number; forecast_complete_projects: number;
    projects_total: number; projects_with_facts: number; projects_with_warnings: number;
  };
  methodology: Record<string, string>;
  note: string | null;
}

interface FinRecordRow {
  id: string; project_id: string; category?: string; amount: number; currency: string;
  status: string; date: string | null; source_type: string | null; source_id: string | null;
  source_label?: string | null; description: string | null;
}

/* --------------- переход к разделу-первоисточнику (с учётом прав UI) --------------- */

const SOURCE_VIEW: Record<string, { view: string; label: string }> = {
  PURCHASE_ORDER: { view: "procurement", label: "Закупки" },
  DELIVERY: { view: "supply", label: "Поставки" },
  ACT: { view: "execution", label: "Исполнение" },
  CONTRACT: { view: "projects", label: "Проекты" },
  QUOTE: { view: "commercial", label: "Коммерческий" },
};

export function FinanceWorkspaceView({ me, onOpenProject }: {
  me: Me;
  onOpenProject?: (projectId: string, tab?: string) => void;
}) {
  const [portfolio, setPortfolio] = useState<PortfolioData | null>(null);
  const [errPortfolio, setErrPortfolio] = useState<string | null>(null);
  const [costs, setCosts] = useState<FinRecordRow[] | null>(null);
  const [revenues, setRevenues] = useState<FinRecordRow[] | null>(null);
  const [errCosts, setErrCosts] = useState<string | null>(null);
  const [errRevenues, setErrRevenues] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  const [busy, setBusy] = useState(false);

  // Фильтры
  const [search, setSearch] = useState("");
  const [onlyFacts, setOnlyFacts] = useState(false);
  const [onlyWarnings, setOnlyWarnings] = useState(false);
  const [recStatus, setRecStatus] = useState<string>("ALL");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");

  const canReadFinance = can(me.permissions, "finance.read");

  useEffect(() => {
    if (!canReadFinance) return;
    let alive = true;
    api<PortfolioData>("/finance/portfolio")
      .then((r) => { if (alive) { setPortfolio(r); setErrPortfolio(null); } })
      .catch((e) => { if (alive) setErrPortfolio(e instanceof Error ? e.message : "Ошибка загрузки"); });
    // Портфельные записи затрат/выручки: последние 100 каждой (честная выборка)
    apiList<FinRecordRow>("/costs?page_size=100")
      .then((r) => { if (alive) { setCosts(r.rows); setErrCosts(null); } })
      .catch((e) => { if (alive) setErrCosts(e instanceof Error ? e.message : "Ошибка загрузки"); });
    apiList<FinRecordRow>("/revenues?page_size=100")
      .then((r) => { if (alive) { setRevenues(r.rows); setErrRevenues(null); } })
      .catch((e) => { if (alive) setErrRevenues(e instanceof Error ? e.message : "Ошибка загрузки"); });
    return () => { alive = false; };
  }, [retry, canReadFinance]);

  const rows = useMemo(() => {
    let rs = portfolio?.rows ?? [];
    if (search.trim()) {
      const q = search.trim().toLowerCase();
      rs = rs.filter((r) =>
        r.project.name.toLowerCase().includes(q) || r.project.number.toLowerCase().includes(q));
    }
    if (onlyFacts) rs = rs.filter((r) => r.has_facts);
    if (onlyWarnings) rs = rs.filter((r) => (r.warnings ?? []).length > 0);
    return rs;
  }, [portfolio, search, onlyFacts, onlyWarnings]);

  const byId = useMemo(() => {
    const m = new Map<string, PortfolioRow>();
    (portfolio?.rows ?? []).forEach((r) => m.set(r.project.id, r));
    return m;
  }, [portfolio]);

  const filterRecords = (list: FinRecordRow[] | null) => {
    if (!list) return null;
    return list.filter((c) => {
      if (recStatus !== "ALL" && c.status !== recStatus) return false;
      if (dateFrom && c.date && c.date < dateFrom) return false;
      if (dateTo && c.date && c.date > dateTo) return false;
      return true;
    });
  };

  const filteredCosts = filterRecords(costs);
  const filteredRevenues = filterRecords(revenues);

  if (!canReadFinance) {
    return (
      <div className="space-y-6">
        <Header onRefresh={null} busy={false} />
        <div className="rounded-xl border border-amber-200 bg-amber-50 p-8 text-center">
          <p className="font-medium text-amber-800">Недостаточно прав (finance.read)</p>
          <p className="mt-1 text-sm text-amber-700">Финансовые данные доступны ролям с правом finance.read. Обратитесь к администратору организации.</p>
        </div>
      </div>
    );
  }

  const totals = portfolio?.totals;

  return (
    <div className="space-y-6">
      <Header busy={busy} onRefresh={() => setRetry((n) => n + 1)} />

      {errPortfolio && (
        <Alert variant="destructive">
          <AlertDescription className="flex items-center justify-between gap-2">
            <span>Портфельная сводка: {errPortfolio}</span>
            <Button size="sm" variant="outline" className="h-7 shrink-0" onClick={() => setRetry((n) => n + 1)}>
              <RefreshCw className="mr-1 h-3 w-3" /> Повторить
            </Button>
          </AlertDescription>
        </Alert>
      )}

      {/* --- KPI портфеля: Planned / Committed / Actual / Forecast раздельно --- */}
      {!portfolio && !errPortfolio && <Skeleton className="h-28" />}
      {totals && (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <Kpi
            label="План (PLANNED)"
            value={fmtMoney(totals.planned_revenue)}
            sub={`затраты по плану: ${fmtMoney(totals.planned_cost)}`}
            hint={portfolio?.methodology?.planned}
          />
          <Kpi
            label="Обязательства (COMMITTED)"
            value={fmtMoney(totals.committed_total)}
            sub={`незакрыто: ${fmtMoney(totals.committed_open)}`}
            hint={portfolio?.methodology?.committed}
            accent="text-amber-700"
          />
          <Kpi
            label="Факт (ACTUAL)"
            value={fmtMoney(totals.recognized_revenue)}
            sub={`факт-затраты: ${fmtMoney(totals.actual_cost)}`}
            hint={portfolio?.methodology?.actual}
            accent="text-emerald-700"
          />
          <Kpi
            label="Текущая маржа / Прогноз"
            value={fmtMoney(totals.current_margin)}
            sub={`прогноз маржи: ${fmtMoney(totals.forecast_margin)} (прогноз, не факт)`}
            hint={portfolio?.methodology?.forecast}
            accent={totals.current_margin >= 0 ? undefined : "text-red-600"}
          />
        </div>
      )}
      {portfolio?.note && (
        <Alert>
          <AlertDescription className="text-sm">{portfolio.note}</AlertDescription>
        </Alert>
      )}

      {/* --- Проекты: финансовая сводка с drill-down --- */}
      <Card>
        <CardHeader className="gap-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <CardTitle className="flex items-center gap-2 text-base">
                <Wallet className="h-4 w-4" /> Проекты: Planned / Committed / Actual / Forecast
              </CardTitle>
              <CardDescription>
                Канон по каждому проекту; клик по строке — карточка проекта, вкладка «Финансы».
                Проектов с фактами: {totals?.projects_with_facts ?? 0} из {totals?.projects_total ?? 0};
                с предупреждениями канона: {totals?.projects_with_warnings ?? 0}.
              </CardDescription>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Поиск проекта…"
                     className="h-8 w-40" aria-label="Поиск проекта" />
              <label className="flex items-center gap-1 text-xs text-zinc-500">
                <input type="checkbox" checked={onlyFacts} onChange={(e) => setOnlyFacts(e.target.checked)} />
                только с фактами
              </label>
              <label className="flex items-center gap-1 text-xs text-zinc-500">
                <input type="checkbox" checked={onlyWarnings} onChange={(e) => setOnlyWarnings(e.target.checked)} />
                только с предупреждениями
              </label>
            </div>
          </div>
        </CardHeader>
        <CardContent className="p-0">
          <div className="max-h-[28rem] overflow-y-auto">
            <Table>
              <TableHeader className="sticky top-0 bg-white">
                <TableRow>
                  <TableHead>Проект</TableHead>
                  <TableHead className="text-right">План выручки</TableHead>
                  <TableHead className="text-right">Обязательства (открыто)</TableHead>
                  <TableHead className="text-right">Факт затрат</TableHead>
                  <TableHead className="text-right">Признанная выручка</TableHead>
                  <TableHead className="text-right">Маржа (текущая)</TableHead>
                  <TableHead className="text-right">Прогноз маржи</TableHead>
                  <TableHead />
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((r) => (
                  <TableRow key={r.project.id}
                            className="cursor-pointer hover:bg-zinc-50"
                            onClick={() => onOpenProject?.(r.project.id, "finance")}>
                    <TableCell>
                      <div className="font-medium">{r.project.name}</div>
                      <div className="flex items-center gap-1 text-xs text-zinc-500">
                        {r.project.number}
                        <Badge variant="outline" className={cn("px-1 py-0 text-[10px]", toneBadge(r.project.status))}>
                          {statusLabel(r.project.status)}
                        </Badge>
                        {!r.has_facts && (
                          <Badge variant="outline" className="border-amber-200 bg-amber-50 px-1 py-0 text-[10px] text-amber-700">план, фактов нет</Badge>
                        )}
                      </div>
                    </TableCell>
                    <TableCell className="text-right">{fmtMoney(r.planned.revenue ?? 0)}{r.baseline && <div className="text-[10px] text-zinc-400" title={`Бюджет ACTIVE: ${r.baseline.name}`}>базис: {fmtMoney(r.baseline.revenue)}</div>}</TableCell>
                    <TableCell className="text-right">{fmtMoney(r.committed.total ?? 0)}<div className="text-[10px] text-zinc-400">открыто {fmtMoney(r.committed.open ?? 0)}</div></TableCell>
                    <TableCell className="text-right">{fmtMoney(r.actual.cost ?? 0)}</TableCell>
                    <TableCell className="text-right">{fmtMoney(r.actual.revenue ?? 0)}</TableCell>
                    <TableCell className={cn("text-right font-semibold", (r.current.margin ?? 0) < 0 && "text-red-600")}>
                      {fmtMoney(r.current.margin ?? 0)}
                      <div className="text-[10px] font-normal text-zinc-400">{fmtPercent(r.current.percent)}</div>
                    </TableCell>
                    <TableCell className="text-right" title="Прогноз, не факт (канон)">
                      {fmtMoney(r.forecast.amount ?? 0)}
                      {!r.forecast.complete && <div className="text-[10px] text-amber-600">неполный базис</div>}
                    </TableCell>
                    <TableCell className="text-right">
                      {(r.warnings ?? []).length > 0 ? (
                        <Badge variant="outline" className="border-amber-200 bg-amber-50 text-amber-700"
                               title={(r.warnings ?? []).map((w) => `${w.type}: ${w.note ?? ""}`).join("; ")}>
                          <AlertTriangle className="mr-1 h-3 w-3" />{r.warnings.length}
                        </Badge>
                      ) : null}
                      <ExternalLink className="ml-1 inline h-3 w-3 text-zinc-400" />
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            {portfolio && rows.length === 0 && (
              <div className="py-6 text-center text-sm text-zinc-400">Проектов по фильтру нет</div>
            )}
          </div>
        </CardContent>
      </Card>

      {/* --- Записи затрат и выручки портфеля (drill-down к первоисточникам) --- */}
      <div className="grid gap-4 xl:grid-cols-2">
        <RecordsCard
          title="Затраты портфеля"
          description="Последние 100 записей (generic /costs). Статусы раздельно; источник — связь с первичной записью."
          rows={filteredCosts}
          err={errCosts}
          onRetry={() => setRetry((n) => n + 1)}
          byId={byId}
          onOpenProject={onOpenProject}
          emptyText="Записей затрат нет"
          showCategory
        />
        <RecordsCard
          title="Выручка портфеля"
          description="Последние 100 записей (generic /revenues). Признанная выручка — только акты APPROVED; авансы не выручка."
          rows={filteredRevenues}
          err={errRevenues}
          onRetry={() => setRetry((n) => n + 1)}
          byId={byId}
          onOpenProject={onOpenProject}
          emptyText="Записей выручки нет"
          showCategory={false}
        />
      </div>

      {/* Период/статус — общие фильтры записей */}
      <Card>
        <CardHeader>
          <CardTitle className="text-sm">Фильтры записей (период и статус)</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-wrap items-end gap-3">
          <div className="space-y-1">
            <Label className="text-xs">Период с</Label>
            <Input type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} className="h-8 w-40" />
          </div>
          <div className="space-y-1">
            <Label className="text-xs">по</Label>
            <Input type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} className="h-8 w-40" />
          </div>
          <div className="space-y-1">
            <Label className="text-xs">Статус записи</Label>
            <Select value={recStatus} onValueChange={setRecStatus}>
              <SelectTrigger className="h-8 w-44"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="ALL">Все статусы</SelectItem>
                <SelectItem value="PLANNED">PLANNED (план)</SelectItem>
                <SelectItem value="COMMITTED">COMMITTED (обязательство)</SelectItem>
                <SelectItem value="ACTUAL">ACTUAL (факт)</SelectItem>
              </SelectContent>
            </Select>
          </div>
          {(dateFrom || dateTo || recStatus !== "ALL") && (
            <Button size="sm" variant="ghost" className="h-8" onClick={() => { setDateFrom(""); setDateTo(""); setRecStatus("ALL"); }}>
              Сбросить
            </Button>
          )}
          <p className="text-xs text-zinc-400">
            Фильтр применяется к загруженным записям (последние 100 каждого типа).
          </p>
        </CardContent>
      </Card>
    </div>
  );
}

/* ------------------------------- подкомпоненты ------------------------------- */

function Header({ onRefresh, busy }: { onRefresh: (() => void) | null; busy: boolean }) {
  return (
    <div className="flex items-start justify-between gap-4">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Финансы</h1>
        <p className="text-sm text-zinc-500">
          Рабочая область портфеля: Planned / Committed / Actual / Forecast — единый канонический расчёт
          (finance_canon). Прогнозы помечены «прогноз, не факт»; авансы не признаются выручкой.
        </p>
      </div>
      {onRefresh && (
        <Button size="sm" variant="outline" disabled={busy} onClick={onRefresh} aria-label="Обновить финансы">
          <RefreshCw className={cn("mr-1 h-3.5 w-3.5", busy && "animate-spin")} /> Обновить
        </Button>
      )}
    </div>
  );
}

function Kpi({ label, value, sub, hint, accent }: {
  label: string; value: string; sub?: string; hint?: string; accent?: string;
}) {
  return (
    <Card>
      <CardContent className="p-4">
        <div className="text-xs text-zinc-500" title={hint}>{label}</div>
        <div className={cn("mt-1 text-xl font-semibold", accent)}>{value}</div>
        {sub && <div className="mt-0.5 text-xs text-zinc-400">{sub}</div>}
      </CardContent>
    </Card>
  );
}

function sourceNav(sourceType: string | null): { view: string; label: string } | null {
  if (!sourceType) return null;
  return SOURCE_VIEW[sourceType] ?? null;
}

function RecordsCard({ title, description, rows, err, onRetry, byId, onOpenProject, emptyText, showCategory }: {
  title: string;
  description: string;
  rows: FinRecordRow[] | null;
  err: string | null;
  onRetry: () => void;
  byId: Map<string, PortfolioRow>;
  onOpenProject?: (projectId: string, tab?: string) => void;
  emptyText: string;
  showCategory: boolean;
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">{title}</CardTitle>
        <CardDescription>{description}</CardDescription>
      </CardHeader>
      <CardContent className="p-0">
        {err && (
          <div className="p-4">
            <Alert variant="destructive">
              <AlertDescription className="flex items-center justify-between gap-2">
                <span>{err}</span>
                <Button size="sm" variant="outline" className="h-7 shrink-0" onClick={onRetry}>
                  <RefreshCw className="mr-1 h-3 w-3" /> Повторить
                </Button>
              </AlertDescription>
            </Alert>
          </div>
        )}
        {!rows && !err && <div className="p-4"><Skeleton className="h-40" /></div>}
        {rows && (
          <div className="max-h-80 overflow-y-auto">
            <Table>
              <TableHeader className="sticky top-0 bg-white">
                <TableRow>
                  <TableHead>Дата</TableHead>
                  <TableHead>Проект</TableHead>
                  {showCategory && <TableHead>Категория</TableHead>}
                  <TableHead>Источник</TableHead>
                  <TableHead className="text-right">Сумма</TableHead>
                  <TableHead>Статус</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((c) => {
                  const prj = byId.get(c.project_id)?.project;
                  const nav = sourceNav(c.source_type);
                  return (
                    <TableRow key={c.id}>
                      <TableCell className="whitespace-nowrap text-xs text-zinc-500">{c.date ? fmtDate(c.date) : "—"}</TableCell>
                      <TableCell>
                        <button type="button"
                                className="text-left text-xs font-medium text-zinc-700 underline-offset-2 hover:underline"
                                onClick={() => onOpenProject?.(c.project_id, "finance")}>
                          {prj ? prj.name : "Проект"}
                        </button>
                        {prj && <div className="text-[10px] text-zinc-400">{prj.number}</div>}
                      </TableCell>
                      {showCategory && <TableCell className="text-xs">{c.category ?? "—"}</TableCell>}
                      <TableCell className="text-xs">
                        {nav ? (
                          <span title={`Первичный источник: ${c.source_type} ${c.source_id ?? ""} — раздел «${nav.label}»`}>
                            {c.source_label ?? c.source_type}
                            <span className="ml-1 text-[10px] text-zinc-400">→ {nav.label}</span>
                          </span>
                        ) : (
                          <span className="text-zinc-500">{c.source_type === "MANUAL" ? (c.description ?? "Ручная запись") : (c.source_type ?? "—")}</span>
                        )}
                      </TableCell>
                      <TableCell className="text-right font-medium">{fmtMoney(c.amount)}</TableCell>
                      <TableCell>
                        <Badge variant="outline" className={cn("px-1.5 py-0 text-[10px]",
                          c.status === "ACTUAL" ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                            : c.status === "COMMITTED" ? "border-amber-200 bg-amber-50 text-amber-700" : "")}>
                          {c.status}
                        </Badge>
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
            {rows.length === 0 && <div className="py-6 text-center text-sm text-zinc-400">{emptyText}</div>}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
