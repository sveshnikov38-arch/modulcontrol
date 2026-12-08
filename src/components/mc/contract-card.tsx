"use client";

/**
 * Карточка договора (срез C-3): статусная дисциплина, версии, Contract Intelligence.
 *
 * Источники данных — фактические API backend (без фиктивных значений):
 * - GET /contracts/{id} — статус, разрешённые переходы (считает backend),
 *   связи (клиент/КП/утверждённая версия/проект/документ), задача подписания;
 * - GET /contracts/{id}/versions — append-only история условий (REQ-120);
 * - POST /contracts/{id}/intelligence/compare — сверка с УТВЕРЖДЁННОЙ версией КП,
 *   Contract Deviations (REQ-055/056);
 * - GET /contracts/{id}/deviations, POST .../deviations/{id}/resolve — решение
 *   человека по отклонению (без автопринятия, базлайн КП не переписывается);
 * - POST /ai/analyze (CONTRACT_AUDITOR) — контурный AI-аудит (право ai.run).
 *
 * Бизнес-правила переходов/сравнения на frontend НЕ дублируются: кнопки
 * переходов строятся из allowed_transitions backend, недоступные действия
 * скрываются по RBAC, а endpoints защищены независимо от UI.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { api, can, type Me } from "@/lib/mc-api";
import { fmtDate, fmtDateTime, fmtMoney, statusLabel } from "@/lib/mc-format";
import { cn } from "@/lib/utils";
import { useToast } from "@/hooks/use-toast";
import {
  AlertTriangle, FileText, GitCompare, Loader2, Scale, ShieldCheck, X,
} from "lucide-react";

interface AllowedTransition { to: string; permission: string | null }
interface ContractDetail {
  id: string; number: string; name: string; status: string;
  contract_type: string | null;
  contract_date: string | null; start_date: string | null; end_date: string | null;
  contract_value: number | null; currency: string;
  client: { id: string | null; name: string | null };
  quote: { id: string; number: string; title: string; status: string; currency: string; total: number } | null;
  approved_quote_version: { id: string; version_number: number; status: string; total: number } | null;
  project: { id: string; number: string; name: string; status: string } | null;
  document: { id: string; name: string; document_type: string; current_version_id: string | null; status: string } | null;
  allowed_transitions: AllowedTransition[];
  versions_count: number;
  latest_run: { id: string; mode: string; created_at: string; quote_version_id: string | null; deviations_found: number } | null;
  deviation_counts: Record<string, number>;
  open_impact: { estimated_total: number; has_unknown_impact: boolean } | null;
  signing_task: { id: string; title: string; status: string; priority: string; due_date: string | null } | null;
}
interface ContractVersionRow {
  id: string; version_number: number; is_current: boolean;
  snapshot: Record<string, unknown> | null; change_note: string | null; source: string | null;
  created_at: string;
}
interface DeviationRow {
  id: string; parameter: string; deviation_type: string; status: string;
  expected_value: { value?: unknown; difference?: number | null; severity?: string } | null;
  actual_value: { value?: unknown } | null;
  expected_ref: { kind?: string; id?: string; detail?: string; document_version_id?: string } | null;
  actual_ref: { kind?: string; id?: string; detail?: string; document_version_id?: string } | null;
  unit: string | null; currency: string | null;
  estimated_impact: number | null; impact_currency: string | null; impact_note: string | null;
  confidence: number | null;
  resolution_decision: string | null; resolution_note: string | null;
  resolved_by: string | null; resolved_at: string | null;
  created_at: string;
}
interface ParameterReport {
  parameter: string; status: string; detail: string;
  extracted?: Array<{ kind: string; value: unknown; page: number | null; confidence: number; snippet?: string; document_id?: string }>;
}
interface CompareResult {
  run_id: string; mode: string;
  quote_version: { id: string; version_number: number; status: string; total: number } | null;
  checked_positions: number; matched_lines: number; currency_mismatch?: boolean;
  parameters: ParameterReport[];
  note?: string;
  created_deviations?: number; skipped_duplicates?: number; superseded?: number;
}

const PARAMETER_LABELS: Record<string, string> = {
  QUANTITY: "Позиции и количество", PRICE: "Цены", AMOUNT: "Сумма и валюта",
  DEADLINE: "Сроки", PAYMENT_TERMS: "Условия оплаты", WARRANTY: "Гарантии",
  LIABILITY: "Ответственность/штрафы", ADDITIONAL_OBLIGATION: "Дополнительные обязательства",
  ATTACHMENTS: "Приложения", SPECIFICATIONS: "Спецификации",
};
const PARAM_STATUS_BADGE: Record<string, string> = {
  DEVIATION: "border-amber-300 text-amber-700",
  MATCHED: "border-emerald-300 text-emerald-700",
  NOT_DETECTED: "border-zinc-300 text-zinc-500",
  NOT_COMPARED: "border-zinc-300 text-zinc-500",
};
const PARAM_STATUS_LABELS: Record<string, string> = {
  DEVIATION: "Расхождение", MATCHED: "Совпадает",
  NOT_DETECTED: "Не обнаружено", NOT_COMPARED: "Нет сопоставимой базы",
};
const DEVIATION_TYPE_LABELS: Record<string, string> = {
  QUANTITY_DEVIATION: "Отклонение количества", PRICE_DEVIATION: "Отклонение цены",
  MISSING_IN_CONTRACT: "Отсутствует в договоре", EXTRA_IN_CONTRACT: "Лишняя строка в договоре",
  AMOUNT_DEVIATION: "Расхождение суммы", DEADLINE_DEVIATION: "Нарушение срока",
};
const RESOLUTION_LABELS: Record<string, string> = {
  ACCEPT_CONTRACT: "Принять договорное значение",
  KEEP_QUOTE: "Остаться на значении КП",
};
const RUN_MODE_LABELS: Record<string, string> = {
  LINE_BY_LINE: "Построчная сверка", TOTAL_ONLY: "Только сумма",
  NO_APPROVED_VERSION: "Нет утверждённого КП", NO_DOCUMENTS: "Нет распознанных строк договора",
};
const TRANSITION_LABELS: Record<string, string> = {
  INTERNAL_REVIEW: "В внутреннюю проверку", LEGAL_REVIEW: "На юридическую проверку",
  APPROVAL: "На согласование", SIGNED: "Подписан", ACTIVE: "В работу",
  COMPLETED: "Завершить", DRAFT: "Вернуть в черновик", CANCELLED: "Отменить",
};

function confidenceBadge(confidence: number | null) {
  if (confidence == null) return null;
  const low = confidence < 0.7;
  return (
    <Badge variant="outline" className={cn("text-[10px] shrink-0",
      low ? "border-amber-300 text-amber-700" : "border-zinc-300 text-zinc-500")}
      title={low ? "Низкая уверенность извлечения — требует проверки человеком" : "Уверенность извлечения"}>
      уверенность {Math.round(confidence * 100)}%
    </Badge>
  );
}

function RefLine({ source, side }: { source: DeviationRow["expected_ref"]; side: "expected" | "actual" }) {
  // проп source (не "ref"): имя ref конфликтует с реактовым референсом (react-hooks/refs)
  const r = source;
  if (!r) return <span className="text-zinc-400">{side === "expected" ? "нет в базе сравнения" : "нет в документе"}</span>;
  return (
    <span>
      {r.detail ?? r.kind}
      {r.id ? <span className="ml-1 text-[10px] text-zinc-400">({r.kind}: {String(r.id).slice(0, 8)})</span> : null}
    </span>
  );
}

export function ContractCard({ contractId, me, onOpenChange }: {
  contractId: string;
  me?: Me;
  onOpenChange: (open: boolean) => void;
}) {
  const { toast } = useToast();
  const [detail, setDetail] = useState<ContractDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [transitionTo, setTransitionTo] = useState<AllowedTransition | null>(null);
  const [transitionReason, setTransitionReason] = useState("");
  const [versions, setVersions] = useState<ContractVersionRow[] | null>(null);
  const [deviations, setDeviations] = useState<DeviationRow[] | null>(null);
  const [devStatusFilter, setDevStatusFilter] = useState<string>("REVIEW_REQUIRED");
  const [compare, setCompare] = useState<CompareResult | null>(null);
  const [compareBusy, setCompareBusy] = useState(false);
  const [resolveDev, setResolveDev] = useState<DeviationRow | null>(null);
  const [resolveDecision, setResolveDecision] = useState("KEEP_QUOTE");
  const [resolveNote, setResolveNote] = useState("");
  const [aiBusy, setAiBusy] = useState(false);
  const [aiStatus, setAiStatus] = useState<string | null>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const canUpdate = me ? can(me.permissions, "contract.update") : false;
  const canAi = me ? can(me.permissions, "ai.run") : false;

  const reload = useCallback(async () => {
    try {
      const d = await api<ContractDetail>(`/contracts/${contractId}`);
      setDetail(d);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Не удалось загрузить договор");
    }
  }, [contractId]);

  useEffect(() => {
    setDetail(null); setError(null); setVersions(null); setDeviations(null);
    setCompare(null); setAiStatus(null);
    void reload();
    return () => { if (pollRef.current) clearInterval(pollRef.current); };
  }, [contractId, reload]);

  const reloadDeviations = useCallback(async (status = devStatusFilter) => {
    try {
      const rows = await api<DeviationRow[]>(`/contracts/${contractId}/deviations?status=${status}`);
      setDeviations(rows);
    } catch {
      setDeviations([]);
    }
  }, [contractId, devStatusFilter]);

  const loadVersions = useCallback(() => {
    api<ContractVersionRow[]>(`/contracts/${contractId}/versions`)
      .then(setVersions)
      .catch(() => setVersions([]));
  }, [contractId]);

  async function doTransition() {
    if (!transitionTo || !detail) return;
    setBusy(true);
    try {
      await api(`/contracts/${detail.id}/transition`, {
        method: "POST",
        body: { to_status: transitionTo.to, reason: transitionReason.trim() || null },
      });
      toast({ title: "Статус договора изменён", description: `${detail.number} → ${statusLabel(transitionTo.to)}` });
      setTransitionTo(null);
      setTransitionReason("");
      await reload();
    } catch (e) {
      toast({ title: "Переход отклонён", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally {
      setBusy(false);
    }
  }

  async function doCompare() {
    if (!detail) return;
    setCompareBusy(true);
    setError(null);
    try {
      const result = await api<CompareResult>(`/contracts/${detail.id}/intelligence/compare`, { method: "POST", body: {} });
      setCompare(result);
      await reload();
      await reloadDeviations();
      toast({
        title: "Сверка выполнена",
        description: `Отклонений создано: ${result.created_deviations ?? 0}` +
          (result.superseded ? `, снято (данные изменились): ${result.superseded}` : ""),
      });
    } catch (e) {
      // сбой сверки честно показывается как ошибка, а не как успех (матрица №13)
      setError(e instanceof Error ? e.message : "Сверка не выполнена");
      toast({ title: "Сверка не выполнена", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally {
      setCompareBusy(false);
    }
  }

  async function doResolve() {
    if (!resolveDev || !detail) return;
    setBusy(true);
    try {
      await api(`/contracts/${detail.id}/deviations/${resolveDev.id}/resolve`, {
        method: "POST",
        body: { decision: resolveDecision, note: resolveNote.trim() },
      });
      toast({ title: "Решение зафиксировано", description: RESOLUTION_LABELS[resolveDecision] });
      setResolveDev(null);
      setResolveNote("");
      await reload();
      await reloadDeviations();
    } catch (e) {
      toast({ title: "Решение не сохранено", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally {
      setBusy(false);
    }
  }

  async function runAiAudit() {
    if (!detail) return;
    setAiBusy(true);
    setAiStatus("Задача AI-аудита создаётся…");
    try {
      const job = await api<{ id: string }>("/ai/analyze", {
        method: "POST",
        body: { agent: "CONTRACT_AUDITOR", entity_type: "contract", entity_id: detail.id, context: {} },
      });
      setAiStatus("AI-аудит выполняется (построчная сверка документа с КП)…");
      if (pollRef.current) clearInterval(pollRef.current);
      let attempts = 0;
      pollRef.current = setInterval(async () => {
        attempts += 1;
        if (attempts > 40) {
          if (pollRef.current) clearInterval(pollRef.current);
          setAiBusy(false);
          setAiStatus("Проверка задачи прервана по таймауту — статус смотрите в разделе «Аналитика».");
          return;
        }
        try {
          const j = await api<{ status: string; error: string | null; result: { mode?: string; checked_positions?: number; matched_lines?: number } | null }>(`/jobs/${job.id}`);
          if (j.status === "COMPLETED" || j.status === "FAILED") {
            if (pollRef.current) clearInterval(pollRef.current);
            setAiBusy(false);
            if (j.status === "COMPLETED") {
              const r = j.result;
              setAiStatus(`AI-аудит завершён: ${r?.mode ?? "—"}; позиций КП: ${r?.checked_positions ?? 0}, сопоставлено: ${r?.matched_lines ?? 0}. Выводы агента — в центре внимания (Findings), решения по ним через согласование.`);
            } else {
              setAiStatus(`AI-аудит завершился ошибкой: ${j.error ?? "без деталей"}`);
            }
          }
        } catch {
          /* поллинг переживает транзиентные сбои */
        }
      }, 2000);
    } catch (e) {
      setAiBusy(false);
      setAiStatus(null);
      toast({ title: "AI-аудит не запущен", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    }
  }

  const devRowsForCard = deviations;

  return (
    <Dialog open onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            {detail ? (
              <>Договор {detail.number}
                <Badge variant="outline" className="border-zinc-300 text-zinc-600">{statusLabel(detail.status)}</Badge>
              </>
            ) : (
              <Skeleton className="h-6 w-56" />
            )}
          </DialogTitle>
          <DialogDescription>
            Статусная дисциплина CONTRACT, версии условий и сверка с утверждённым КП. Правила переходов считает backend.
          </DialogDescription>
        </DialogHeader>

        {error && (
          <Alert variant="destructive">
            <AlertTriangle className="h-4 w-4" />
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}

        {!detail && !error && (
          <div className="space-y-3">
            <Skeleton className="h-20 w-full" />
            <Skeleton className="h-32 w-full" />
          </div>
        )}

        {detail && (
          <Tabs defaultValue="overview"
                onValueChange={(v) => {
                  // D-C3-5 (фикс до верификации): данные вкладок загружаются при их
                  // активации — без этого «Загрузка…» висела вечно (fetch не вызывался)
                  if (v === "versions") loadVersions();
                  if (v === "intelligence") void reloadDeviations();
                }}>
            <TabsList className="flex-wrap">
              <TabsTrigger value="overview">Обзор</TabsTrigger>
              <TabsTrigger value="versions">Версии ({detail.versions_count})</TabsTrigger>
              <TabsTrigger value="intelligence">
                Сверка с КП{(detail.deviation_counts?.REVIEW_REQUIRED ?? 0) > 0
                  ? ` (${detail.deviation_counts.REVIEW_REQUIRED})` : ""}
              </TabsTrigger>
            </TabsList>

            {/* ---------------- Обзор ---------------- */}
            <TabsContent value="overview" className="space-y-4">
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="text-sm">Условия и связи</CardTitle>
                </CardHeader>
                <CardContent className="grid gap-3 text-sm md:grid-cols-2">
                  <div>
                    <div className="text-xs text-zinc-400">Клиент</div>
                    <div>{detail.client?.name ?? "—"}</div>
                  </div>
                  <div>
                    <div className="text-xs text-zinc-400">КП (источник)</div>
                    <div>
                      {detail.quote
                        ? <>{detail.quote.number} · {statusLabel(detail.quote.status)} · {fmtMoney(detail.quote.total, detail.quote.currency)}</>
                        : "—"}
                    </div>
                    {detail.approved_quote_version && (
                      <div className="text-xs text-zinc-500">
                        Утверждённая версия: v{detail.approved_quote_version.version_number} · {fmtMoney(detail.approved_quote_version.total, detail.currency)}
                      </div>
                    )}
                  </div>
                  <div>
                    <div className="text-xs text-zinc-400">Сумма договора</div>
                    <div className="font-medium">{fmtMoney(detail.contract_value, detail.currency)}</div>
                  </div>
                  <div>
                    <div className="text-xs text-zinc-400">Сроки</div>
                    <div>{fmtDate(detail.start_date)} — {fmtDate(detail.end_date) || "—"}</div>
                  </div>
                  <div>
                    <div className="text-xs text-zinc-400">Проект</div>
                    <div>{detail.project ? `${detail.project.number} · ${statusLabel(detail.project.status)}` : "не привязан"}</div>
                  </div>
                  <div>
                    <div className="text-xs text-zinc-400">Договорной документ</div>
                    <div className="flex items-center gap-1">
                      <FileText className="h-3.5 w-3.5 text-zinc-400" />
                      {detail.document ? `${detail.document.name} (${statusLabel(detail.document.status)})` : "не приложен"}
                    </div>
                  </div>
                </CardContent>
              </Card>

              {detail.signing_task && (
                <Alert>
                  <Scale className="h-4 w-4" />
                  <AlertDescription>
                    Задача подписания: «{detail.signing_task.title}» — {detail.signing_task.status}
                    {detail.signing_task.due_date ? `, срок ${fmtDate(detail.signing_task.due_date)}` : ""}
                  </AlertDescription>
                </Alert>
              )}

              {canUpdate && detail.allowed_transitions.length > 0 && (
                <Card>
                  <CardHeader className="pb-2">
                    <CardTitle className="text-sm">Переходы по workflow CONTRACT</CardTitle>
                    <CardDescription>Доступные переходы определяет статус-машина backend; право перехода проверяется на endpoint</CardDescription>
                  </CardHeader>
                  <CardContent className="flex flex-wrap gap-2">
                    {detail.allowed_transitions.map((t) => {
                      const permitted = !t.permission || (me ? can(me.permissions, t.permission) : false);
                      if (!permitted) return null;
                      return (
                        <Button key={t.to} size="sm" variant="outline"
                          onClick={() => { setTransitionTo(t); setTransitionReason(""); }}>
                          {TRANSITION_LABELS[t.to] ?? statusLabel(t.to)}
                        </Button>
                      );
                    })}
                  </CardContent>
                </Card>
              )}

              <p className="text-xs text-zinc-400">
                Подписание (SIGNED), активация и завершение — реальные бизнес-операции с аудитом;
                юридическая подпись системой не имитируется.
              </p>
            </TabsContent>

            {/* ---------------- Версии ---------------- */}
            <TabsContent value="versions" className="space-y-3">
              <p className="text-xs text-zinc-500">
                Append-only история условий: изменение условий создаёт новую версию, прошлые снимки не переписываются (REQ-120).
              </p>
              {!versions ? (
                <div className="flex items-center gap-2 text-sm text-zinc-500">
                  <Loader2 className="h-4 w-4 animate-spin" /> Загрузка версий…
                </div>
              ) : versions.length === 0 ? (
                <p className="text-sm text-zinc-500">Версий пока нет.</p>
              ) : (
                <div className="max-h-96 overflow-y-auto rounded-md border">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Версия</TableHead>
                        <TableHead>Условия (снимок)</TableHead>
                        <TableHead>Изменение</TableHead>
                        <TableHead>Источник</TableHead>
                        <TableHead>Когда</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {versions.map((v) => (
                        <TableRow key={v.id}>
                          <TableCell className="whitespace-nowrap font-medium">
                            v{v.version_number}{v.is_current && <Badge variant="outline" className="ml-1 border-emerald-300 text-emerald-700">текущая</Badge>}
                          </TableCell>
                          <TableCell className="max-w-[240px] text-xs text-zinc-600">
                            {v.snapshot ? `${fmtMoney((v.snapshot.contract_value as number | null) ?? null, (v.snapshot.currency as string) ?? "RUB")}` : "—"}
                            {v.snapshot?.start_date ? ` · ${fmtDate(v.snapshot.start_date as string)}` : ""}
                            {v.snapshot?.end_date ? ` — ${fmtDate(v.snapshot.end_date as string)}` : ""}
                          </TableCell>
                          <TableCell className="max-w-[220px] truncate text-xs" title={v.change_note ?? ""}>{v.change_note ?? "—"}</TableCell>
                          <TableCell className="text-xs text-zinc-500">{v.source ?? "—"}</TableCell>
                          <TableCell className="whitespace-nowrap text-xs text-zinc-500">{fmtDateTime(v.created_at)}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>
              )}
            </TabsContent>

            {/* ---------------- Сверка с КП ---------------- */}
            <TabsContent value="intelligence" className="space-y-4">
              <div className="flex flex-wrap items-center gap-2">
                {canUpdate && (
                  <Button size="sm" onClick={doCompare} disabled={compareBusy}>
                    {compareBusy ? <Loader2 className="mr-1 h-4 w-4 animate-spin" /> : <GitCompare className="mr-1 h-4 w-4" />}
                    {compareBusy ? "Сверка…" : "Сверить с утверждённым КП"}
                  </Button>
                )}
                {canAi && (
                  <Button size="sm" variant="outline" onClick={runAiAudit} disabled={aiBusy}>
                    {aiBusy ? <Loader2 className="mr-1 h-4 w-4 animate-spin" /> : <ShieldCheck className="mr-1 h-4 w-4" />}
                    {aiBusy ? "AI-аудит…" : "AI-аудит договора"}
                  </Button>
                )}
                <span className="text-xs text-zinc-500">
                  {detail.latest_run
                    ? `Последняя сверка: ${fmtDateTime(detail.latest_run.created_at)} (${RUN_MODE_LABELS[detail.latest_run.mode] ?? detail.latest_run.mode})`
                    : "Сверка ещё не выполнялась"}
                </span>
              </div>

              {!detail.approved_quote_version && (
                <Alert>
                  <AlertTriangle className="h-4 w-4" />
                  <AlertDescription>
                    У утверждённого КП нет версии со статусом APPROVED — сверка ведётся только с утверждённой версией,
                    поэтому сравнение не выполняется. Это честный статус, а не ошибка.
                  </AlertDescription>
                </Alert>
              )}

              {aiStatus && <p className="text-xs text-zinc-600">{aiStatus}</p>}

              {compare && (
                <div className="space-y-2 rounded-md border bg-zinc-50 p-3 text-xs text-zinc-600">
                  <div>
                    Режим: <b>{RUN_MODE_LABELS[compare.mode] ?? compare.mode}</b>
                    {compare.quote_version ? <> · база: КП v{compare.quote_version.version_number} ({statusLabel(compare.quote_version.status)})</> : null}
                    {typeof compare.checked_positions === "number" ? <> · позиций КП: {compare.checked_positions}, сопоставлено строк: {compare.matched_lines}</> : null}
                  </div>
                  {compare.note && <div>{compare.note}</div>}
                  {typeof compare.created_deviations === "number" && (
                    <div>
                      Новых отклонений: {compare.created_deviations}
                      {compare.skipped_duplicates ? ` · уже были открыты: ${compare.skipped_duplicates}` : ""}
                      {compare.superseded ? ` · сняты (данные изменились): ${compare.superseded}` : ""}
                    </div>
                  )}
                </div>
              )}

              {(compare || detail.latest_run) && (
                <Card>
                  <CardHeader className="pb-2">
                    <CardTitle className="text-sm">10 параметров сверки</CardTitle>
                    <CardDescription>Сравниваются только сопоставимые значения; отсутствие значения — не ноль и не отклонение</CardDescription>
                  </CardHeader>
                  <CardContent className="space-y-2">
                    {(compare?.parameters ?? []).map((p) => (
                      <div key={p.parameter} className="rounded-md border p-2 text-sm">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-medium">{PARAMETER_LABELS[p.parameter] ?? p.parameter}</span>
                          <Badge variant="outline" className={cn("text-[10px]", PARAM_STATUS_BADGE[p.status] ?? "border-zinc-300 text-zinc-500")}>
                            {PARAM_STATUS_LABELS[p.status] ?? p.status}
                          </Badge>
                          <span className="text-xs text-zinc-500">{p.detail}</span>
                        </div>
                        {(p.extracted ?? []).length > 0 && (
                          <div className="mt-1 space-y-1 text-xs text-zinc-500">
                            {p.extracted!.map((t, i) => (
                              <div key={i} className="flex flex-wrap items-center gap-1">
                                <Badge variant="outline" className="text-[10px] border-zinc-300 text-zinc-500">{t.kind}</Badge>
                                <span>значение: {String(t.value ?? "—")}</span>
                                {t.page != null && <span>· стр. {t.page}</span>}
                                {confidenceBadge(t.confidence)}
                                {t.snippet && <span className="truncate text-zinc-400" title={t.snippet}>«{t.snippet.slice(0, 80)}…»</span>}
                              </div>
                            ))}
                            <div className="text-[10px] text-zinc-400">
                              Извлечённые значения не становятся утверждёнными данными автоматически — требуется проверка.
                            </div>
                          </div>
                        )}
                      </div>
                    ))}
                    {!compare && (
                      <p className="text-xs text-zinc-500">Выполните сверку, чтобы увидеть параметры.</p>
                    )}
                  </CardContent>
                </Card>
              )}

              {detail.open_impact && (
                <div className="rounded-md border border-amber-200 bg-amber-50 p-3 text-sm">
                  <div className="font-medium text-amber-800">Открытые отклонения: предполагаемое влияние</div>
                  <div className="text-amber-700">
                    {fmtMoney(detail.open_impact.estimated_total, detail.currency)}
                    {detail.open_impact.has_unknown_impact ? " + есть отклонения с неоцениваемым влиянием" : ""} —
                    это оценка, а не финансовая проводка; базлайн КП не переписывается.
                  </div>
                </div>
              )}

              <Card>
                <CardHeader className="flex-row items-center justify-between space-y-0 pb-2">
                  <CardTitle className="text-sm">Отклонения (Contract Deviations)</CardTitle>
                  <div className="flex items-center gap-1">
                    {["REVIEW_REQUIRED", "RESOLVED", "SUPERSEDED"].map((s) => (
                      <Button key={s} size="sm" variant={devStatusFilter === s ? "default" : "ghost"}
                        onClick={() => { setDevStatusFilter(s); void reloadDeviations(s); }}>
                        {s === "REVIEW_REQUIRED" ? "Требуют проверки" : s === "RESOLVED" ? "Решены" : "Сняты"}
                      </Button>
                    ))}
                  </div>
                </CardHeader>
                <CardContent>
                  {!devRowsForCard ? (
                    <div className="flex items-center gap-2 text-sm text-zinc-500">
                      <Loader2 className="h-4 w-4 animate-spin" /> Загрузка отклонений…
                    </div>
                  ) : devRowsForCard.length === 0 ? (
                    <p className="text-sm text-zinc-500">
                      {devStatusFilter === "REVIEW_REQUIRED"
                        ? "Отклонений, требующих проверки, нет."
                        : "Записей в этом статусе нет."}
                    </p>
                  ) : (
                    <div className="max-h-96 space-y-2 overflow-y-auto">
                      {devRowsForCard.map((d) => (
                        <div key={d.id} className="rounded-md border p-3 text-sm">
                          <div className="flex flex-wrap items-center gap-2">
                            <Badge variant="outline" className="border-zinc-300 text-zinc-600">
                              {PARAMETER_LABELS[d.parameter] ?? d.parameter}
                            </Badge>
                            <span className="font-medium">{DEVIATION_TYPE_LABELS[d.deviation_type] ?? d.deviation_type}</span>
                            {d.status === "REVIEW_REQUIRED" && (
                              <Badge variant="outline" className="border-amber-300 text-amber-700">REVIEW REQUIRED</Badge>
                            )}
                            {d.status === "RESOLVED" && (
                              <Badge variant="outline" className="border-emerald-300 text-emerald-700">Решено: {RESOLUTION_LABELS[d.resolution_decision ?? ""] ?? d.resolution_decision}</Badge>
                            )}
                            {d.status === "SUPERSEDED" && (
                              <Badge variant="outline" className="border-zinc-300 text-zinc-500">Снято (данные изменились)</Badge>
                            )}
                            {confidenceBadge(d.confidence)}
                          </div>
                          <div className="mt-1 grid gap-1 text-xs text-zinc-600 md:grid-cols-2">
                            <div>
                              <span className="text-zinc-400">КП (ожидание):</span>{" "}
                              <RefLine source={d.expected_ref} side="expected" />
                              {d.expected_value?.value != null && <> · значение: {String(d.expected_value.value)}{d.unit ? ` ${d.unit}` : ""}</>}
                            </div>
                            <div>
                              <span className="text-zinc-400">Договор (факт):</span>{" "}
                              <RefLine source={d.actual_ref} side="actual" />
                              {d.actual_value?.value != null && <> · значение: {String(d.actual_value.value)}{d.unit ? ` ${d.unit}` : ""}</>}
                            </div>
                          </div>
                          {(d.estimated_impact != null || d.impact_note) && (
                            <div className="mt-1 text-xs text-amber-700">
                              Предполагаемое влияние: {d.estimated_impact != null ? fmtMoney(d.estimated_impact, d.impact_currency ?? d.currency ?? "RUB") : "не оценивается"}
                              {d.impact_note ? ` — ${d.impact_note}` : ""}
                            </div>
                          )}
                          {d.status === "RESOLVED" && (
                            <div className="mt-1 text-xs text-zinc-500">
                              Решение: {RESOLUTION_LABELS[d.resolution_decision ?? ""] ?? d.resolution_decision}
                              {d.resolution_note ? ` — ${d.resolution_note}` : ""}
                              {d.resolved_at ? ` · ${fmtDateTime(d.resolved_at)}` : ""}
                            </div>
                          )}
                          {d.status === "REVIEW_REQUIRED" && canUpdate && (
                            <div className="mt-2">
                              <Button size="sm" variant="outline"
                                onClick={() => { setResolveDev(d); setResolveDecision("KEEP_QUOTE"); setResolveNote(""); }}>
                                Принять решение
                              </Button>
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </CardContent>
              </Card>
            </TabsContent>
          </Tabs>
        )}

        {/* Диалог перехода */}
        <Dialog open={!!transitionTo} onOpenChange={(o) => { if (!o) setTransitionTo(null); }}>
          <DialogContent className="sm:max-w-md">
            <DialogHeader>
              <DialogTitle>Переход договора: {transitionTo ? (TRANSITION_LABELS[transitionTo.to] ?? statusLabel(transitionTo.to)) : ""}</DialogTitle>
              <DialogDescription>
                Переход выполняется по статус-машине CONTRACT с записью инициатора и аудитом.
              </DialogDescription>
            </DialogHeader>
            <div className="space-y-2">
              <Label htmlFor="transition-reason">Причина (необязательно)</Label>
              <Input id="transition-reason" value={transitionReason} onChange={(e) => setTransitionReason(e.target.value)}
                placeholder="Например: подписан обеими сторонами" />
            </div>
            <DialogFooter>
              <Button variant="outline" onClick={() => setTransitionTo(null)} disabled={busy}>Отмена</Button>
              <Button onClick={doTransition} disabled={busy}>
                {busy && <Loader2 className="mr-1 h-4 w-4 animate-spin" />} Выполнить переход
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>

        {/* Диалог решения по отклонению */}
        <Dialog open={!!resolveDev} onOpenChange={(o) => { if (!o) setResolveDev(null); }}>
          <DialogContent className="sm:max-w-lg">
            <DialogHeader>
              <DialogTitle>Решение по отклонению</DialogTitle>
              <DialogDescription>
                {resolveDev && (DEVIATION_TYPE_LABELS[resolveDev.deviation_type] ?? resolveDev.deviation_type)}
                {" "}— решение фиксируется с историей; договорное значение не принимается автоматически,
                базлайн КП не переписывается.
              </DialogDescription>
            </DialogHeader>
            <div className="space-y-3">
              <div className="space-y-1">
                <Label>Решение</Label>
                <div className="flex flex-col gap-1">
                  {(["KEEP_QUOTE", "ACCEPT_CONTRACT"] as const).map((d) => (
                    <label key={d} className="flex cursor-pointer items-center gap-2 rounded-md border p-2 text-sm has-[[data-state=checked]]:border-zinc-400">
                      <input type="radio" name="deviation-decision" className="accent-zinc-700"
                        checked={resolveDecision === d} onChange={() => setResolveDecision(d)} />
                      {RESOLUTION_LABELS[d]}
                    </label>
                  ))}
                </div>
              </div>
              <div className="space-y-1">
                <Label htmlFor="resolve-note">Обоснование (обязательно, от 3 символов)</Label>
                <Textarea id="resolve-note" value={resolveNote} onChange={(e) => setResolveNote(e.target.value)}
                  placeholder="Например: проверили спецификацию — 22 единицы подтверждены доп. соглашением №1" />
              </div>
            </div>
            <DialogFooter>
              <Button variant="outline" onClick={() => setResolveDev(null)} disabled={busy}>Отмена</Button>
              <Button onClick={doResolve} disabled={busy || resolveNote.trim().length < 3}>
                {busy && <Loader2 className="mr-1 h-4 w-4 animate-spin" />} Зафиксировать решение
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      </DialogContent>
    </Dialog>
  );
}

export function ContractCloseButton({ onOpenChange }: { onOpenChange: (open: boolean) => void }) {
  return (
    <Button variant="ghost" size="icon" aria-label="Закрыть карточку договора" onClick={() => onOpenChange(false)}>
      <X className="h-4 w-4" />
    </Button>
  );
}
