"use client";

/**
 * Wave 3 (направление D1/D2): дополнительные разделы аналитики —
 * «Поставки», «Поставщики», «Клиенты», «AI» (ТЗ 6.39, 46-49 ч.2).
 *
 * Каждая карточка: смысл показателя, методика и выборка (от backend),
 * источник данных, ограничения; переходы к подтверждающим разделам.
 * Ошибки честные (err + повтор), отсутствие данных/прав — честные.
 * Никаких фиктивных прогнозов: только агрегаты фактических данных.
 */

import { useEffect, useState } from "react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, can, type Me } from "@/lib/mc-api";
import { fmtMoney, fmtPercent } from "@/lib/mc-format";
import { cn } from "@/lib/utils";
import { BarChart3, Factory, RefreshCw, Truck, Users } from "lucide-react";
import { toneBadge } from "./dashboard";

interface SupplyAnalytics {
  deliveries_total: number; by_status: Record<string, number>;
  on_time_rate: number | null; late_deliveries: number; on_time_evaluable: number;
  audits_total: number; audits_with_deviations: number; deviations_by_check: Record<string, number>;
  shortages: { open: number; closed: number };
  methodology: Record<string, string>; note: string;
}
interface SuppliersAnalytics {
  suppliers_total: number; suppliers_with_orders: number;
  rows: { supplier_id: string; supplier_name: string | null; orders_count: number; deliveries_count: number;
          total_value: number; on_time_rate: number | null; avg_delay_days: number | null;
          shortage_rate: number | null; claims_count: number }[];
  truncated: boolean; methodology: Record<string, string>; note: string;
}
interface ClientsAnalytics {
  clients_total: number; clients_with_activity: number;
  rows: { client_id: string; client_name: string | null; rfq_count: number; quote_count: number;
          contracts_count: number; win_rate_percent: number | null; avg_quote_amount: number | null;
          total_contract_value: number; avg_deal_cycle_days: number | null }[];
  truncated: boolean; methodology: Record<string, string>; note: string;
}
interface AiAnalytics {
  runs: { id: string; agent: string | null; provider: string; model: string; status: string;
          tokens: number; cost: number | null; latency_ms: number | null }[];
  total_cost: number; cost_by_agent: Record<string, number>;
}
interface EvalRunRow {
  id: string; agent_code: string; cases_total: number; cases_passed: number;
  score_percent: number; trigger: string; created_at: string;
}

const DELIVERY_CHECK_LABELS: Record<string, string> = {
  quantity_status: "количество", equipment_status: "оборудование", document_status: "документы",
  substitution_status: "подмена", overdelivery_status: "сверхпоставка", schedule_status: "срок",
  price_status: "цена",
};

export function AnalyticsExtraSections({ me, onNavigate }: {
  me?: Me;
  onNavigate?: (v: string) => void;
}) {
  const [supply, setSupply] = useState<SupplyAnalytics | null>(null);
  const [suppliers, setSuppliers] = useState<SuppliersAnalytics | null>(null);
  const [clients, setClients] = useState<ClientsAnalytics | null>(null);
  const [ai, setAi] = useState<AiAnalytics | null>(null);
  const [evalRuns, setEvalRuns] = useState<EvalRunRow[] | null>(null);
  const [errSupply, setErrSupply] = useState<string | null>(null);
  const [errSuppliers, setErrSuppliers] = useState<string | null>(null);
  const [errClients, setErrClients] = useState<string | null>(null);
  const [errAi, setErrAi] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    let alive = true;
    api<SupplyAnalytics>("/analytics/supply")
      .then((r) => { if (alive) { setSupply(r); setErrSupply(null); } })
      .catch((e) => { if (alive) setErrSupply(e instanceof Error ? e.message : "Ошибка загрузки"); });
    api<SuppliersAnalytics>("/analytics/suppliers")
      .then((r) => { if (alive) { setSuppliers(r); setErrSuppliers(null); } })
      .catch((e) => { if (alive) setErrSuppliers(e instanceof Error ? e.message : "Ошибка загрузки"); });
    api<ClientsAnalytics>("/analytics/clients")
      .then((r) => { if (alive) { setClients(r); setErrClients(null); } })
      .catch((e) => { if (alive) setErrClients(e instanceof Error ? e.message : "Ошибка загрузки"); });
    // AI-аналитика: /ai/runs требует admin.ai — без права показываем честное «скрыто правами»
    if (me && can(me.permissions, "admin.ai")) {
      api<AiAnalytics>("/ai/runs")
        .then((r) => { if (alive) { setAi(r); setErrAi(null); } })
        .catch((e) => { if (alive) setErrAi(e instanceof Error ? e.message : "Ошибка загрузки"); });
      api<EvalRunRow[]>("/ai/evaluation/runs?limit=10")
        .then((r) => { if (alive) setEvalRuns(Array.isArray(r) ? r : []); })
        .catch(() => { if (alive) setEvalRuns(null); });
    }
    return () => { alive = false; };
  }, [retry, me]);

  const aiNoAccess = !me || !can(me.permissions, "admin.ai");

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h2 className="text-lg font-semibold tracking-tight">Дополнительные разделы (Wave 3, ТЗ 6.39)</h2>
        <Button size="sm" variant="outline" onClick={() => setRetry((n) => n + 1)} aria-label="Обновить разделы">
          <RefreshCw className="mr-1 h-3.5 w-3.5" /> Обновить
        </Button>
      </div>
      <div className="grid gap-4 xl:grid-cols-2">
        {/* Поставки */}
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base"><Truck className="h-4 w-4" /> Поставки</CardTitle>
            <CardDescription>Своевременность, отклонения аудита, дефициты — фактические агрегаты</CardDescription>
          </CardHeader>
          <CardContent>
            {errSupply && <SectionError text={errSupply} onRetry={() => setRetry((n) => n + 1)} />}
            {!supply && !errSupply && <Skeleton className="h-36" />}
            {supply && (
              <div className="space-y-3 text-sm">
                <div className="grid grid-cols-2 gap-3">
                  <div><div className="text-xs text-zinc-500">Поставок всего</div>
                    <div className="font-semibold">{supply.deliveries_total}</div></div>
                  <div>
                    <div className="text-xs text-zinc-500" title={supply.methodology?.on_time_rate}>В срок (on-time)</div>
                    <div className="font-semibold">{fmtPercent(supply.on_time_rate, 1)}
                      <span className="ml-1 text-[10px] text-zinc-400">из {supply.on_time_evaluable} с обеими датами</span>
                    </div>
                  </div>
                  <div><div className="text-xs text-zinc-500">Поздних поставок</div>
                    <div className={cn("font-semibold", supply.late_deliveries > 0 && "text-amber-600")}>{supply.late_deliveries}</div></div>
                  <div>
                    <div className="text-xs text-zinc-500">Дефициты (открыто / закрыто)</div>
                    <div className={cn("font-semibold", supply.shortages.open > 0 && "text-amber-600")}>
                      {supply.shortages.open} / {supply.shortages.closed}
                    </div>
                  </div>
                </div>
                <div>
                  <div className="mb-1 text-zinc-500">Статусы поставок</div>
                  <div className="flex flex-wrap gap-1.5">
                    {Object.keys(supply.by_status).length === 0 && <span className="text-xs text-zinc-400">Поставок нет</span>}
                    {Object.entries(supply.by_status).map(([s, n]) => (
                      <Badge key={s} variant="outline" className={toneBadge(s)}>{s}: {n}</Badge>
                    ))}
                  </div>
                </div>
                <div>
                  <div className="mb-1 text-zinc-500" title={supply.methodology?.deviations_by_check}>
                    Отклонения аудита приёмки (аудитов: {supply.audits_total}, с отклонениями: {supply.audits_with_deviations})
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {Object.keys(supply.deviations_by_check).length === 0 && (
                      <span className="text-xs text-zinc-400">Отклонений не зафиксировано</span>
                    )}
                    {Object.entries(supply.deviations_by_check).map(([k, n]) => (
                      <Badge key={k} variant="outline" className="border-amber-200 bg-amber-50 text-amber-700">
                        {DELIVERY_CHECK_LABELS[k] ?? k}: {n}
                      </Badge>
                    ))}
                  </div>
                </div>
                {onNavigate && (
                  <button type="button" className="text-xs text-zinc-500 underline-offset-2 hover:underline"
                          onClick={() => onNavigate("supply")}>
                    Открыть раздел «Поставки» →
                  </button>
                )}
                <p className="text-xs text-zinc-400">{supply.note}</p>
              </div>
            )}
          </CardContent>
        </Card>

        {/* Поставщики */}
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base"><Users className="h-4 w-4" /> Поставщики</CardTitle>
            <CardDescription>Заказы, своевременность, недопоставки, claims (методика supplier intelligence)</CardDescription>
          </CardHeader>
          <CardContent className="p-0">
            {errSuppliers && <div className="p-4"><SectionError text={errSuppliers} onRetry={() => setRetry((n) => n + 1)} /></div>}
            {!suppliers && !errSuppliers && <div className="p-4"><Skeleton className="h-36" /></div>}
            {suppliers && (
              <>
                <div className="max-h-64 overflow-y-auto px-0">
                  <Table>
                    <TableHeader className="sticky top-0 bg-white">
                      <TableRow>
                        <TableHead>Поставщик</TableHead>
                        <TableHead className="text-right">Заказы</TableHead>
                        <TableHead className="text-right">В срок</TableHead>
                        <TableHead className="text-right">Ср. задержка</TableHead>
                        <TableHead className="text-right">Недопоставки</TableHead>
                        <TableHead className="text-right">Claims</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {suppliers.rows.map((r) => (
                        <TableRow key={r.supplier_id}>
                          <TableCell className="font-medium">{r.supplier_name ?? r.supplier_id}</TableCell>
                          <TableCell className="text-right">{r.orders_count}</TableCell>
                          <TableCell className="text-right">{fmtPercent(r.on_time_rate, 0)}</TableCell>
                          <TableCell className="text-right">{r.avg_delay_days ?? "—"}</TableCell>
                          <TableCell className={cn("text-right", (r.shortage_rate ?? 0) > 0 && "text-amber-600")}>
                            {fmtPercent(r.shortage_rate, 0)}
                          </TableCell>
                          <TableCell className="text-right">{r.claims_count}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                  {suppliers.rows.length === 0 && (
                    <div className="py-6 text-center text-sm text-zinc-400">Заказов поставщикам нет</div>
                  )}
                </div>
                <div className="space-y-1 p-4 pt-2 text-xs text-zinc-400">
                  <p>{suppliers.note}{suppliers.truncated ? " (показаны топ-20)" : ""}</p>
                  {onNavigate && (
                    <button type="button" className="text-zinc-500 underline-offset-2 hover:underline"
                            onClick={() => onNavigate("catalog")}>
                      Карточки поставщиков с полной intelligence — в «Каталоге» →
                    </button>
                  )}
                </div>
              </>
            )}
          </CardContent>
        </Card>

        {/* Клиенты */}
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base"><Users className="h-4 w-4" /> Клиенты</CardTitle>
            <CardDescription>Запросы, КП, конверсия, средний чек, цикл сделки (методика client intelligence)</CardDescription>
          </CardHeader>
          <CardContent className="p-0">
            {errClients && <div className="p-4"><SectionError text={errClients} onRetry={() => setRetry((n) => n + 1)} /></div>}
            {!clients && !errClients && <div className="p-4"><Skeleton className="h-36" /></div>}
            {clients && (
              <>
                <div className="max-h-64 overflow-y-auto">
                  <Table>
                    <TableHeader className="sticky top-0 bg-white">
                      <TableRow>
                        <TableHead>Клиент</TableHead>
                        <TableHead className="text-right">RFQ</TableHead>
                        <TableHead className="text-right">КП</TableHead>
                        <TableHead className="text-right">Win-rate</TableHead>
                        <TableHead className="text-right">Ср. КП</TableHead>
                        <TableHead className="text-right">Цикл, дн.</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {clients.rows.map((r) => (
                        <TableRow key={r.client_id}>
                          <TableCell className="font-medium">{r.client_name ?? r.client_id}</TableCell>
                          <TableCell className="text-right">{r.rfq_count}</TableCell>
                          <TableCell className="text-right">{r.quote_count}</TableCell>
                          <TableCell className="text-right">{fmtPercent(r.win_rate_percent, 0)}</TableCell>
                          <TableCell className="text-right">{r.avg_quote_amount !== null ? fmtMoney(r.avg_quote_amount) : "—"}</TableCell>
                          <TableCell className="text-right">{r.avg_deal_cycle_days ?? "—"}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                  {clients.rows.length === 0 && (
                    <div className="py-6 text-center text-sm text-zinc-400">Активности по клиентам нет</div>
                  )}
                </div>
                <div className="space-y-1 p-4 pt-2 text-xs text-zinc-400">
                  <p>{clients.note}{clients.truncated ? " (показаны топ-20)" : ""}</p>
                  {onNavigate && (
                    <button type="button" className="text-zinc-500 underline-offset-2 hover:underline"
                            onClick={() => onNavigate("catalog")}>
                      Карточки клиентов с полной intelligence — в «Каталоге» →
                    </button>
                  )}
                </div>
              </>
            )}
          </CardContent>
        </Card>

        {/* AI-аналитика */}
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base"><BarChart3 className="h-4 w-4" /> AI</CardTitle>
            <CardDescription>Прогоны агентов, стоимость, качество (evaluation) — ТЗ 46 ч.2, 11.57</CardDescription>
          </CardHeader>
          <CardContent>
            {aiNoAccess && (
              <Alert>
                <AlertDescription className="text-xs">
                  AI-аналитика требует права admin.ai — для вашей роли раздел скрыт (честное ограничение прав).
                </AlertDescription>
              </Alert>
            )}
            {errAi && <SectionError text={errAi} onRetry={() => setRetry((n) => n + 1)} />}
            {!ai && !aiNoAccess && !errAi && <Skeleton className="h-36" />}
            {ai && (
              <div className="space-y-3 text-sm">
                <div className="grid grid-cols-2 gap-3">
                  <div><div className="text-xs text-zinc-500">Прогонов (последние 50)</div>
                    <div className="font-semibold">{ai.runs.length}</div></div>
                  <div><div className="text-xs text-zinc-500">Суммарная стоимость</div>
                    <div className="font-semibold">${ai.total_cost.toFixed(4)}</div></div>
                </div>
                <div>
                  <div className="mb-1 text-zinc-500">Стоимость по агентам</div>
                  <div className="flex flex-wrap gap-1.5">
                    {Object.keys(ai.cost_by_agent).length === 0 && <span className="text-xs text-zinc-400">Вызовов не было</span>}
                    {Object.entries(ai.cost_by_agent).map(([a, c]) => (
                      <Badge key={a} variant="outline">{a}: ${c.toFixed(4)}</Badge>
                    ))}
                  </div>
                </div>
                {evalRuns && evalRuns.length > 0 && (
                  <div>
                    <div className="mb-1 text-zinc-500">Evaluation (качество агентов, реальные прогоны)</div>
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Агент</TableHead>
                          <TableHead className="text-right">Кейсы</TableHead>
                          <TableHead className="text-right">Score</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {evalRuns.slice(0, 5).map((r) => (
                          <TableRow key={r.id}>
                            <TableCell className="text-xs font-medium">{r.agent_code}</TableCell>
                            <TableCell className="text-right text-xs">{r.cases_passed}/{r.cases_total}</TableCell>
                            <TableCell className={cn("text-right text-xs font-semibold",
                              r.score_percent >= 90 ? "text-emerald-600" : r.score_percent >= 70 ? "text-amber-600" : "text-red-600")}>
                              {r.score_percent.toFixed(0)}%
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </div>
                )}
                {evalRuns && evalRuns.length === 0 && (
                  <p className="text-xs text-zinc-400">Evaluation-прогонов не выполнялось — качество не заявляется без фактической оценки (ТЗ 11.47)</p>
                )}
              </div>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

function SectionError({ text, onRetry }: { text: string; onRetry: () => void }) {
  return (
    <Alert variant="destructive">
      <AlertDescription className="flex items-center justify-between gap-2">
        <span>{text}</span>
        <Button size="sm" variant="outline" className="h-7 shrink-0" onClick={onRetry}>
          <RefreshCw className="mr-1 h-3 w-3" /> Повторить
        </Button>
      </AlertDescription>
    </Alert>
  );
}
