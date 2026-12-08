"use client";

/**
 * Коммерческий контур (ТЗ 5.12-5.20): Лиды → RFQ → Документы → AI-анализ →
 * Требования + подбор оборудования → КП с версиями и Margin Guard → Согласования.
 * Все действия дублируют backend-проверки workflow (leads/rfqs/quotes transition).
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle, AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel,
  DropdownMenuSeparator, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { api, apiDownload, apiUrl, apiList, apiUpload, can, type Me } from "@/lib/mc-api";
import { ContractDialog, nextNumber, type QuoteOption } from "@/components/mc/create-menu";
import { fmtDate, fmtMoney, fmtNum, fmtPercent, statusLabel } from "@/lib/mc-format";
import { cn } from "@/lib/utils";
import {
  AlertTriangle, ArchiveRestore, ArrowRight, Check, CheckCircle2, ClipboardPaste, Download, FilePlus2, FileText, Gauge,
  GitCompare, History, Loader2, MessageSquareReply, PackageSearch, Plus, RefreshCw, Search, Send, ShieldAlert,
  Sparkles, Trash2, Upload, Waypoints, XCircle, ListChecks, Link2,
} from "lucide-react";
import { DocumentViewer, type DocumentRow } from "@/components/mc/document-viewer";
import { ColumnPicker, ExportCsvButton, PaginationBar, SortHead, nextSortDir, sortRows, useVisibleColumns, type SortDir } from "@/components/mc/data-table";
import { SavedViewsBar } from "@/components/mc/saved-views-bar";
import { replaceObjectHash } from "@/lib/mc-hash";
import { CopyLinkButton } from "@/components/mc/copy-link-button";
import { toneBadge } from "./dashboard";
import { ExportButton } from "@/components/mc/export-button";
import { LOSS_REASONS_TZ47 } from "@/lib/mc-loss-reasons";
import { useToast } from "@/hooks/use-toast";

/* ---------- Workflow-карты (зеркало app/domain/workflows.py) ---------- */

const LEAD_TRANSITIONS: Record<string, string[]> = {
  NEW: ["QUALIFICATION", "IN_PROGRESS", "ARCHIVED"],
  QUALIFICATION: ["IN_PROGRESS", "LOST", "ARCHIVED"],
  IN_PROGRESS: ["QUOTATION", "LOST", "ARCHIVED"],
  QUOTATION: ["NEGOTIATION", "LOST", "ARCHIVED"],
  NEGOTIATION: ["WON", "LOST", "ARCHIVED"],
  ARCHIVED: ["NEW"], // восстановление из архива
};

const RFQ_TRANSITIONS: Record<string, string[]> = {
  NEW: ["QUALIFICATION", "IN_PROGRESS"],
  QUALIFICATION: ["IN_PROGRESS", "LOST", "ARCHIVED"],
  IN_PROGRESS: ["CLARIFICATION", "QUOTATION"],
  CLARIFICATION: ["IN_PROGRESS", "QUOTATION"],
  QUOTATION: ["NEGOTIATION", "LOST", "ARCHIVED"],
  NEGOTIATION: ["WON", "LOST", "QUOTATION"],
  ARCHIVED: ["NEW"], // восстановление из архива
};

/** Статусы фильтра списка RFQ (ключи workflow RFQ). */
const RFQ_STATUSES = Object.keys(RFQ_TRANSITIONS);

const QUOTE_TRANSITIONS: Record<string, string[]> = {
  DRAFT: ["CALCULATED", "APPROVAL_REQUIRED", "CANCELLED"],
  CALCULATED: ["MARGIN_CHECK", "DRAFT"],
  MARGIN_CHECK: ["APPROVAL_REQUIRED", "APPROVED", "DRAFT"],
  APPROVAL_REQUIRED: ["APPROVED", "DRAFT", "REJECTED"],
  APPROVED: ["SENT", "DRAFT"],
  SENT: ["NEGOTIATION", "WON", "LOST"],
  NEGOTIATION: ["WON", "LOST", "SENT"],
};

/** Переходы, требующие quote.approve (охраняемые workflow, ТЗ 16 ч.1). */
const QUOTE_APPROVE_ONLY = new Set(["WON", "LOST", "APPROVED"]);

/** Линейка жизненного цикла КП (ТЗ 10) — степпер в карточке показывает текущий этап. */
const QUOTE_LIFECYCLE: { key: string; label: string }[] = [
  { key: "DRAFT", label: "Черновик" },
  { key: "CALCULATED", label: "Расчёт" },
  { key: "MARGIN_CHECK", label: "Проверка маржи" },
  { key: "APPROVAL_REQUIRED", label: "На согласовании" },
  { key: "APPROVED", label: "Согласовано" },
  { key: "SENT", label: "Отправлено" },
  { key: "NEGOTIATION", label: "Переговоры" },
  { key: "WON", label: "Выиграно" },
];

/** Статусы вне основной линейки (терминальные/сброс) — показываются отдельно. */
const QUOTE_OFFLINE: Record<string, { label: string; className: string }> = {
  REJECTED: { label: "Отклонено", className: "border-red-200 bg-red-50 text-red-700" },
  CANCELLED: { label: "Отменено", className: "border-zinc-200 bg-zinc-100 text-zinc-600" },
  LOST: { label: "Проиграно", className: "border-zinc-200 bg-zinc-100 text-zinc-600" },
};

/** Статусы фильтра списка КП: линейка жизненного цикла + терминальные. */
const QUOTE_STATUSES = [...QUOTE_LIFECYCLE.map((s) => s.key), ...Object.keys(QUOTE_OFFLINE)];

/** Степпер жизненного цикла КП: пройдено → текущее → впереди. */
function QuoteLifecycle({ status }: { status: string }) {
  const idx = QUOTE_LIFECYCLE.findIndex((s) => s.key === status);
  const off = QUOTE_OFFLINE[status];
  return (
    <div className="flex flex-wrap items-center gap-1 text-[11px]" aria-label="Этапы жизненного цикла КП">
      {QUOTE_LIFECYCLE.map((s, i) => (
        <span key={s.key} className="flex items-center gap-1">
          {i > 0 && <span aria-hidden className="text-zinc-300">→</span>}
          <span
            className={cn(
              "rounded-full border px-2 py-0.5 font-medium",
              i === idx ? "border-zinc-900 bg-zinc-900 text-white"
              : idx >= 0 && i < idx ? "border-emerald-200 bg-emerald-50 text-emerald-700"
              : "border-zinc-200 bg-white text-zinc-400",
            )}
          >
            {idx >= 0 && i < idx && <CheckCircle2 aria-hidden className="mr-1 inline h-3 w-3" />}
            {s.label}
          </span>
        </span>
      ))}
      {off && (
        <span className="flex items-center gap-1">
          <span aria-hidden className="text-zinc-300">→</span>
          <span className={cn("rounded-full border px-2 py-0.5 font-medium", off.className)}>{off.label}</span>
        </span>
      )}
    </div>
  );
}

/* ---------- Общие помощники ---------- */

interface JobInfo {
  id: string; type: string; status: string; progress: number | null;
  stage: string | null; error: string | null; result: Record<string, unknown> | null;
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** Опрос задачи до терминального статуса (ТЗ 5.5: 202 + job). */
async function pollJob(jobId: string, tries = 20, intervalMs = 2000): Promise<JobInfo> {
  let last: JobInfo | null = null;
  for (let i = 0; i < tries; i++) {
    await sleep(intervalMs);
    last = await api<JobInfo>(`/jobs/${jobId}`);
    if (last.status === "COMPLETED" || last.status === "FAILED") return last;
  }
  return last ?? { id: jobId, type: "AI_ANALYSIS", status: "RUNNING", progress: null, stage: null, error: null, result: null };
}

/** Меню перехода статуса по workflow (ТЗ 5.12, 10.63). */
function StatusMenu({ endpoint, id, current, targets, disabled, onChanged, guardApproveOnly, canApprove, askReason }: {
  endpoint: string;
  id: string;
  current: string;
  targets: string[];
  disabled?: boolean;
  onChanged: () => void;
  guardApproveOnly?: boolean;
  canApprove?: boolean;
  /** Для КП: WON/LOST требуют основания — решения клиента вне системы (письмо/протокол). */
  askReason?: boolean;
}) {
  const { toast } = useToast();
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  // C-14 (roadmap кр.4): каноническая причина проигрыша (ТЗ 47 ч.2) — обязательна на LOST
  const [lostReason, setLostReason] = useState("");
  const visible = targets.filter((t) => !(guardApproveOnly && QUOTE_APPROVE_ONLY.has(t)) || canApprove);
  if (disabled || visible.length === 0) return null;

  async function doTransition(to: string, why?: string) {
    setBusy(true);
    try {
      if (endpoint === "quotes" && to === "APPROVAL_REQUIRED") {
        // КП: переход в согласование создаёт запись согласования (Margin Guard на бэкенде),
        // иначе КП меняет статус, а вкладка «Согласования» остаётся пустой
        await api<{ approval_id: string }>(`/quotes/${id}/submit-approval`, { method: "POST", body: {} });
        toast({ title: "Создано согласование", description: `${statusLabel(current)} → ${statusLabel(to)} · запись во вкладке «Согласования»` });
      } else {
        const res = await api<{ client?: { id: string; name: string; created: boolean } | null }>(
          `/${endpoint}/${id}/transition`, { method: "POST", body: { to_status: to, reason: why || null } });
        if (endpoint === "leads" && to === "WON" && res?.client) {
          // Автоконвертация лида в клиента (backend создаёт карточку и перепривязывает RFQ)
          toast({
            title: res.client.created ? "Лид выигран — клиент создан автоматически" : "Лид выигран — связан с клиентом",
            description: res.client.created
              ? `Карточка клиента «${res.client.name}» создана, RFQ лида перепривязаны. Контур коммерции уведомлён.`
              : `Лид связан с клиентом «${res.client.name}».`,
          });
        } else {
          toast({ title: "Статус обновлён", description: `${statusLabel(current)} → ${statusLabel(to)}${why ? " · основание зафиксировано" : ""}` });
        }
      }
      onChanged();
    } catch (e) {
      toast({ title: "Переход не выполнен", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally {
      setBusy(false);
    }
  }

  function go(to: string) {
    if (askReason && (to === "WON" || to === "LOST")) {
      setReason("");
      setPending(to);
      return;
    }
    void doTransition(to);
  }

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button size="sm" variant="outline" disabled={busy} aria-label="Сменить статус">
            {busy ? <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" /> : <ArrowRight className="mr-1 h-3.5 w-3.5" />}
            Статус
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start">
          <DropdownMenuLabel>{statusLabel(current)} →</DropdownMenuLabel>
          <DropdownMenuSeparator />
          {visible.map((t) => (
            <DropdownMenuItem key={t} onClick={() => go(t)}>{statusLabel(t)}</DropdownMenuItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>
      <Dialog open={pending !== null} onOpenChange={(o) => { if (!busy && !o) setPending(null); }}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Решение клиента: {statusLabel(pending ?? "")}</DialogTitle>
            <DialogDescription>
              Клиент подтверждает решение вне системы — ответным письмом, подписанным КП или протоколом.
              Зафиксируйте основание: оно сохранится в истории и win/loss-анализе.
            </DialogDescription>
          </DialogHeader>
          {pending === "LOST" ? (
            <>
              {/* C-14 (roadmap кр.4, GAP-003): причина проигрыша обязательна — иначе
                  win/loss-аналитика остаётся без данных (ТЗ 47 ч.2 — 7 причин) */}
              <div className="space-y-1.5">
                <Label htmlFor={`quote-lost-reason-${id}`}>Причина проигрыша *</Label>
                <Select value={lostReason} onValueChange={setLostReason} required>
                  <SelectTrigger id={`quote-lost-reason-${id}`} className="w-full">
                    <SelectValue placeholder="Выберите причину (ТЗ 47)" />
                  </SelectTrigger>
                  <SelectContent>
                    {LOSS_REASONS_TZ47.map((r) => (
                      <SelectItem key={r} value={r}>{r}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1.5">
                <Label htmlFor={`quote-decision-${id}`}>Основание / комментарий</Label>
                <Textarea id={`quote-decision-${id}`} rows={2} value={reason}
                          onChange={(e) => setReason(e.target.value)}
                          placeholder="Например: «Письмо клиента от 04.10.2026 № 42»" />
              </div>
            </>
          ) : (
            <div className="space-y-1.5">
              <Label htmlFor={`quote-decision-${id}`}>Основание (например: «Письмо клиента от 04.10.2026 № 42»)</Label>
              <Textarea id={`quote-decision-${id}`} rows={3} value={reason}
                        onChange={(e) => setReason(e.target.value)}
                        placeholder="Необязательно, но полезно для аналитики" />
            </div>
          )}
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" disabled={busy} onClick={() => setPending(null)}>Отмена</Button>
            <Button type="button" disabled={busy || (pending === "LOST" && !lostReason)}
                    onClick={async () => {
                      const target = pending; setPending(null);
                      if (!target) return;
                      // C-14: причина ТЗ 47 — основа loss_reason, комментарий дополняется
                      // («Причина — комментарий», уложится в 64 символа backend-обрезкой)
                      const combined = target === "LOST" && lostReason
                        ? (reason.trim() ? `${lostReason} — ${reason.trim()}` : lostReason)
                        : (reason.trim() || undefined);
                      setLostReason(""); setReason("");
                      await doTransition(target, combined || undefined);
                    }}>
              {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              Подтвердить «{statusLabel(pending ?? "")}»
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

/** Чип-фильтр статусов (лиды): клик — фильтр, повторный клик — сброс. */
const FILTER_CHIP = "inline-flex cursor-pointer items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs font-semibold transition-shadow hover:shadow-sm";
const FILTER_CHIP_ON = "ring-2 ring-zinc-400 ring-offset-1";

/* ---------- Диалог подтверждения удаления ---------- */

export function ConfirmDeleteDialog({ trigger, title, description, confirmLabel, onConfirm }: {
  trigger: React.ReactNode;
  title: string;
  description: string;
  confirmLabel?: string;
  onConfirm: () => Promise<void> | void;
}) {
  const { toast } = useToast();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  return (
    <AlertDialog open={open} onOpenChange={(o) => { if (!busy) setOpen(o); }}>
      <AlertDialogTrigger asChild>{trigger}</AlertDialogTrigger>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          <AlertDialogDescription>{description}</AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel disabled={busy}>Отмена</AlertDialogCancel>
          <AlertDialogAction
            className="bg-red-600 text-white hover:bg-red-500 focus-visible:ring-red-300"
            disabled={busy}
            onClick={async (e) => {
              e.preventDefault(); // диалог не закрываем, пока не завершится запрос
              setBusy(true);
              try {
                await onConfirm();
                setOpen(false);
              } catch (err) {
                toast({ title: "Не удалось удалить", description: err instanceof Error ? err.message : "Ошибка", variant: "destructive" });
              } finally {
                setBusy(false);
              }
            }}>
            {busy ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Trash2 className="mr-2 h-4 w-4" />}
            {confirmLabel ?? "Удалить"}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

/* ---------- Типы ---------- */

interface LeadRow {
  id: string; name: string; status: string; estimated_value: number | null;
  probability: number | null; source: string | null; created_at: string;
  owner_user_id?: string | null;
}
interface RfqRow {
  id: string; number: string; title: string; status: string; priority: string;
  deadline: string | null; received_at: string | null; client_id: string | null;
}
interface QuoteRow {
  id: string; number: string; title: string; status: string; subtotal: number;
  cost: number; margin: number; margin_percent: number; total: number; valid_until: string | null;
}
interface QuoteVersion {
  id: string; version_number: number; status: string; subtotal: number; cost: number;
  margin: number; margin_percent: number; total: number; change_note: string | null;
  approved_at: string | null;
}
/** Запись журнала override Margin Guard (P0-2, backend: override_records). */
interface MarginOverrideRecord {
  id: string; entity: string; entity_id: string;
  entity_version_id: string | null; entity_version_number: number | null;
  violation_type: string; violation_snapshot: Record<string, unknown>;
  before_state: string; after_state: string;
  threshold: number; actual_value: number;
  financial_impact: string | null; schedule_impact: string | null;
  reason: string; justification: string;
  actor: string | null; actor_role: string | null;
  result: string; created_at: string;
}
/** Состояние Margin Guard КП (пересчитывается backend'ом из данных версии). */
interface MarginGuardInfo {
  status: string; message: string; margin_percent: number;
  minimum_margin: number; critical_margin: number;
  quote_version_id: string | null; quote_version_number: number | null; violation: boolean;
}
interface MarginOverrideState {
  guard: MarginGuardInfo; overrides: MarginOverrideRecord[];
  /* Семантика состояний P0-2 (однозначность): три независимых измерения + итог */
  workflow_status?: string; margin_guard_status?: string;
  override_status?: string; effective_state?: string;
}

/* ---------- Pre-send Quote Checklist (P0-3) ---------- */

/** Пункт чеклиста отправки: PASS / WARN (не блокирует) / FAIL (блокер при blocker=true). */
interface SendChecklistItem {
  code: string; title: string; status: "PASS" | "WARN" | "FAIL";
  blocker: boolean; detail: string;
}
interface SendChecklistHistoryEntry { id: string; result: string; actor: string | null; created_at: string }
interface SendChecklist {
  result: "PASSED" | "BLOCKED"; items: SendChecklistItem[];
  version_id: string | null; history: SendChecklistHistoryEntry[];
}

/** Карточка чеклиста отправки КП (P0-3): backend считает детерминированно, UI только отображает. */
function SendChecklistCard({ checklist, compact }: { checklist: SendChecklist | null; compact?: boolean }) {
  if (!checklist) return null;
  const blockers = checklist.items.filter((i) => i.status === "FAIL" && i.blocker);
  return (
    <div className={cn("rounded-lg border p-3 text-sm",
      blockers.length ? "border-red-200 bg-red-50" : "border-emerald-200 bg-emerald-50",
      compact && "text-xs")}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-semibold">Чеклист отправки клиенту</span>
        <Badge variant="outline"
               className={cn(blockers.length ? "border-red-300 bg-white text-red-700" : "border-emerald-300 bg-white text-emerald-700",
                 "font-mono text-[10px]")}>
          {checklist.result === "PASSED" ? "ГОТОВО К ОТПРАВКЕ" : `ЗАБЛОКИРОВАНО · ${blockers.length}`}
        </Badge>
      </div>
      <ul className="mt-2 space-y-1">
        {checklist.items.map((i) => (
          <li key={i.code} className="flex items-start gap-1.5">
            {i.status === "PASS" ? <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-600" />
              : i.status === "WARN" ? <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-500" />
              : <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-red-600" />}
            <span>
              {i.title}
              {i.detail && <span className="text-zinc-500"> — {i.detail}</span>}
            </span>
          </li>
        ))}
      </ul>
      {checklist.history.length > 0 && (
        <p className="mt-2 text-xs text-zinc-500">
          Попыток отправки в истории: {checklist.history.length}
          (последняя — {checklist.history[0].result === "PASSED" ? "пройдена" : "заблокирована"}, {fmtDate(checklist.history[0].created_at)})
        </p>
      )}
    </div>
  );
}
interface QuoteItem {
  id: string; description: string; quantity: number; unit: string | null; cost_price: number;
  unit_price: number; total: number; markup_percent: number; is_alternative: boolean;
  requirement_id: string | null; // доказанная связь позиции с требованием RFQ (ТЗ §3)
}
interface ApprovalRow {
  id: string; entity_type: string; entity_id: string; approval_type: string; title: string;
  status: string; payload: Record<string, unknown> | null;
  /* W2-4 (roadmap C-4, ТЗ 10.26/14.95): полоса согласования, режим и дедлайн SLA */
  mode?: string | null; due_at?: string | null; band?: string | null;
  steps: { order: number; status: string; approver: string | null; approver_role?: string | null; decision: string | null }[];
}
interface MatchedEquipment { id: string; name: string; part_number: string | null; default_price: number; currency: string }
interface RequirementRow {
  id: string; line_number: number | null; name: string; manufacturer: string | null;
  article: string | null; quantity: number | null; unit: string | null; status: string;
  confidence: number | null; source_page: number | null; source_fragment: string | null;
  status_label?: string;
  matched_equipment_id: string | null;
  matched_equipment: MatchedEquipment | null;
  /** Ручная классификация + открытые уточнения (ТЗ §4-§5; backend requirement_classifications). */
  requirement_class?: string | null;
  class_note?: string | null;
  open_clarifications?: number;
  /** MASTER SPEC S7 (ТЗ 12 ч.2): приоритет и комментарий ответственного (ручные). */
  priority?: number | null;
  owner_comment?: string | null;
  /** Неподтверждённые связи после повторного извлечения (HARDENING II §3-§4). */
  unresolved_extract_links?: { id: string; basis: string; decision: string; status: string; other_requirement_id: string | null }[];
}
interface CandidateRow {
  equipment_id: string; name: string; manufacturer: string | null; part_number: string | null;
  default_price: number | null; currency: string | null; score: number;
  match_type: string; result: string; reasons: string[];
  missing_parameters?: string[]; conflicts?: string[];
}
interface SearchHit { id: string; name: string; manufacturer?: string | null; part_number: string | null; default_price: number | null; currency: string | null }
interface RfqDocRow {
  id: string; name: string; document_type: string; status: string; // document_type в БД NOT NULL (default OTHER)
  current_version_id: string | null; // есть в списке /documents — нужно для совместимости с DocumentRow
  classification?: Record<string, unknown> | null; review_required?: boolean | null; created_at: string | null;
}
interface AnalysisResult {
  requirements_total: number;
  gaps: { requirement_id: string; name: string; missing_parameters: string[] }[];
  questions: string[];
  recommendation: string;
}
interface Option { id: string; name: string }

/** Уточнение клиенту (ClarificationRequest): статусная модель DRAFT → APPROVED → SENT → ANSWERED (+CANCELLED). */
interface ClarificationRow {
  id: string; question: string; status: string; answer_text: string | null; draft_text: string | null;
  requirement_id?: string | null;
  requirement_name?: string | null;
  answers_history?: ClarificationAnswerRow[];
}

/** Результат обработки ответа (requirement_answer_applications, C1-b/C1-c). */
interface AnswerOutcome {
  id: string;
  status: "APPLIED" | "PARTIAL" | "CONFLICT" | "SUPERSEDED" | "RECORDED";
  applied_fields: Record<string, { from: unknown; to: unknown }>;
  requirement_before?: Record<string, unknown>;
  requirement_after?: Record<string, unknown>;
  matching_before?: AnswerOutcomeCandidate[];
  matching_after?: AnswerOutcomeCandidate[];
  coverage_before?: { version_id: string; quote_number?: string; version_number: number; coverage: string; explanation: string }[];
  coverage_after?: { version_id: string; quote_number?: string; version_number: number; coverage: string; explanation: string }[];
  affected_refs?: { type: string; quote_number?: string; version_number?: number; linked_items?: number; note?: string }[];
  reason: string | null;
  reanalysis_job_id: string | null;
  reanalysis_status?: string;
  created_at?: string;
}
interface AnswerOutcomeCandidate {
  equipment_id: string; name: string; score: number; match_type: string; result?: string;
}
/** Ответ с доказательным источником (C1-a) и результатом обработки (C1-b/C1-c). */
interface ClarificationAnswerRow {
  id: string; answer_text: string; answered_by: string | null; source: string; created_at: string;
  source_document_id?: string | null;
  source_document_version_id?: string | null;
  source_ref?: string | null;
  outcome?: AnswerOutcome | null;
}

const OUTCOME_LABELS: Record<string, string> = {
  APPLIED: "применено к требованию",
  PARTIAL: "применено частично — остаются открытые уточнения",
  CONFLICT: "конфликт с подтверждённым состоянием — требует решения",
  SUPERSEDED: "запоздавший ответ — не применён (есть более новое состояние)",
  RECORDED: "зафиксирован (без структурированных значений)",
};
const OUTCOME_TONE: Record<string, string> = {
  APPLIED: "border-emerald-200 bg-emerald-50 text-emerald-700",
  PARTIAL: "border-amber-200 bg-amber-50 text-amber-700",
  CONFLICT: "border-orange-300 bg-orange-50 text-orange-700",
  SUPERSEDED: "border-zinc-300 bg-zinc-100 text-zinc-600",
  RECORDED: "border-zinc-200 bg-white text-zinc-600",
};
const REANALYSIS_LABELS: Record<string, string> = {
  NOT_SCHEDULED: "повторный анализ: ожидает постановки",
  QUEUED: "повторный анализ: в очереди",
  RUNNING: "повторный анализ: выполняется",
  RETRYING: "повторный анализ: повтор после ошибки",
  COMPLETED: "повторный анализ: выполнен",
  FAILED: "повторный анализ: ОШИБКА — можно повторить",
  CANCELLED: "повторный анализ: отменён",
};
/** Поля требования, которые оператор может перенести из ответа клиента (зеркало CONTENT_FIELDS backend). */
const ANSWER_FIELD_LABELS: { key: string; label: string; type: "text" | "number" | "date"; placeholder?: string }[] = [
  { key: "quantity", label: "Количество", type: "number", placeholder: "например 12" },
  { key: "unit", label: "Ед. изм.", type: "text", placeholder: "шт / м / компл" },
  { key: "deadline", label: "Срок (ГГГГ-ММ-ДД)", type: "date" },
  { key: "description", label: "Описание/уточнение", type: "text", placeholder: "текст из ответа клиента" },
  { key: "manufacturer", label: "Производитель", type: "text" },
  { key: "model", label: "Модель", type: "text" },
  { key: "article", label: "Артикул", type: "text" },
];

const CLARIFICATION_STATUS_LABELS: Record<string, string> = {
  DRAFT: "Черновик", APPROVED: "Одобрено", SENT: "Отправлено клиенту", ANSWERED: "Отвечено", CANCELLED: "Отменено",
};
/** Единственный терминальный статус уточнения — отменено (история сохраняется).
 *  ANSWERED НЕ терминален: повторный/уточняющий ответ клиента фиксируется
 *  append-only (backend допускает; исправление клиентом своего ответа —
 *  естественный путь, ТЗ §5.4). */
const CLARIFICATION_TERMINAL = new Set(["CANCELLED"]);

/* ============ Трассируемость требований (ТЗ §3-§7) ============ */

/** Ручная классификация требования — присваивается ТОЛЬКО человеком (право requirement.update). */
const REQUIREMENT_CLASS_LABELS: Record<string, string> = {
  MANDATORY: "Обязательное", DESIRABLE: "Желательное", ASSUMPTION: "Допущение",
  EXCLUSION: "Исключено", CONFLICT: "Конфликт",
};
const REQUIREMENT_CLASS_TONE: Record<string, string> = {
  MANDATORY: "border-red-200 bg-red-50 text-red-700",
  DESIRABLE: "border-sky-200 bg-sky-50 text-sky-700",
  ASSUMPTION: "border-amber-200 bg-amber-50 text-amber-700",
  EXCLUSION: "border-zinc-200 bg-zinc-100 text-zinc-600",
  CONFLICT: "border-orange-300 bg-orange-50 text-orange-700",
};
const REQUIREMENT_STATUS_LABELS: Record<string, string> = {
  UNKNOWN: "Не обработано", EXTRACTED: "Извлечено", MATCHED: "Подобрано",
  CLARIFICATION: "Ожидает уточнения", APPROVED: "Подтверждено",
  SUPERSEDED: "Заменено (история)",
};
/** Ручные переходы статуса требования — зеркало workflow REQUIREMENT (app/domain/workflows.py). */
const REQUIREMENT_TRANSITIONS: Record<string, string[]> = {
  UNKNOWN: ["EXTRACTED", "CLARIFICATION", "SUPERSEDED"],
  EXTRACTED: ["MATCHED", "CLARIFICATION", "UNKNOWN", "SUPERSEDED"],
  MATCHED: ["APPROVED", "CLARIFICATION", "EXTRACTED", "SUPERSEDED"],
  CLARIFICATION: ["EXTRACTED", "MATCHED", "SUPERSEDED"],
  APPROVED: ["MATCHED"],
  SUPERSEDED: ["EXTRACTED"],
};
/** Статусы покрытия требования версией КП (backend requirement_coverage_service). */
const COVERAGE_LABELS: Record<string, string> = {
  COVERED: "покрыто", PARTIAL: "покрыто частично", NOT_COVERED: "не покрыто",
  PENDING_CLARIFICATION: "ожидает уточнения", ASSUMPTION: "явное допущение",
  EXCLUSION: "исключено", CONFLICT_UNRESOLVED: "конфликт не решён",
  NEEDS_MANUAL_MATCH: "связь требует проверки",
};

interface CoverageReport {
  version_id: string; version_number: number; rfq_number: string | null;
  requirements_total: number; covered_total: number;
  summary: {
    mandatory_total: number; mandatory_covered: number; mandatory_uncovered: number;
    mandatory_pending_clarification: number;
    uncovered_mandatory: { requirement_id: string; name: string; coverage: string; explanation: string }[];
    pending_clarifications_total: number;
  };
  requirements: {
    requirement_id: string; name: string; requirement_class: string | null;
    coverage: string; explanation: string; open_clarifications: number;
    linked_items: { item_id: string; description: string; quantity: number }[];
  }[];
}

interface TraceStage { confirmed: boolean; link: string; detail?: string; id?: string; number?: string; status?: string; quantity?: number }

/* ============ История извлечений (HARDENING II §3) ============ */

interface ExtractLinkRow {
  id: string; basis: string; decision: string; status: string;
  old_requirement_id: string | null; new_requirement_id: string | null;
  old_requirement?: { name: string; line_number: number | null; status: string } | null;
  new_requirement?: { name: string; line_number: number | null; status: string } | null;
  detail?: Record<string, unknown> | null;
  reviewed_by: string | null; reviewed_at: string | null; created_at: string;
}

const EXTRACT_BASIS_LABELS: Record<string, string> = {
  ARTICLE_EXACT: "артикул (устойчивый идентификатор)",
  SOURCE_FRAGMENT_UNIQUE: "уникальный фрагмент документа",
  TUPLE_EXACT_MULTISET: "полное совпадение состава строк",
  NAME_SIMILARITY_CANDIDATE: "совпадение названия (требует проверки)",
  NO_STABLE_MATCH: "устойчивого совпадения нет",
  EQUIPMENT_TUPLE_MATCH: "совпадает с подобранным требованием",
};
const EXTRACT_DECISION_LABELS: Record<string, string> = {
  AUTO_REUSED: "строка переиспользована (id сохранён)",
  KEPT_APPROVED: "утверждённое не тронуто",
  SKIPPED_EQUIPMENT_MATCHED: "дубль не создан (есть подобранное)",
  CREATED_NEW: "создано новое требование",
  SUPERSEDED_NO_COUNTERPART: "строка исчезла из документа (списано)",
};
const EXTRACT_STATUS_LABELS: Record<string, string> = {
  AUTO_CONFIRMED: "подтверждено автоматически", NEEDS_REVIEW: "требует проверки",
  CONFIRMED: "подтверждено человеком", REJECTED: "отклонено человеком",
};

/** Оценка готовности КП + режим политики (HARDENING II §5). */
interface ReadinessReport {
  mode: string;
  result: string;
  would_block: boolean;
  blocking_conditions: string[];
  override: { id: string; reason: string; actor: string | null; entity_version_number: number | null } | null;
  policy: { mode: string; source: string; configured: string | null; valid: boolean };
  summary: {
    mandatory_total: number; mandatory_covered: number; mandatory_uncovered: number;
    mandatory_pending_clarification: number; partial_covered: number;
    open_clarifications: number; unconfirmed_extract_links: number;
    conflicts: number; assumptions: number; exclusions: number;
  };
  remarks: { code: string; severity: string; title: string; source: string; basis: string; count: number }[];
}

const READINESS_REMARK_LABELS: Record<string, string> = {
  uncovered_mandatory: "непокрытые обязательные",
  partial_covered: "частично покрытые",
  open_clarifications: "открытые уточнения",
  unconfirmed_extract_links: "неподтверждённые связи",
  conflicts: "конфликты",
  assumptions: "допущения",
  exclusions: "исключения",
};
const READINESS_MODE_TONE: Record<string, string> = {
  WARN: "border-amber-200 bg-amber-50 text-amber-700",
  BLOCK: "border-red-200 bg-red-50 text-red-700",
  CONTROLLED_OVERRIDE: "border-orange-300 bg-orange-50 text-orange-700",
};
interface TraceRow {
  requirement_id: string; name: string; status: string; requirement_class: string | null;
  source: { page: number | null; fragment: string | null };
  open_clarifications: { id: string; question: string; status: string }[];
  quote_items: { quote_number: string; version_number: number; quantity: number }[];
  contracts: { id: string; number: string; status: string }[];
  projects: { id: string; number: string; name: string; status: string; acts_count: number; acts_note: string | null }[];
  specification_items: { item_id: string; name: string; quantity: number; version_number: number; version_status: string }[];
  purchase_orders: { id: string; number: string; status: string; ordered_quantity: number; received_quantity: number }[];
  deliveries: { id: string; number: string; status: string; accepted_quantity: number }[];
  execution: {
    ordered_quantity: number; delivered_quantity: number; accepted_quantity: number; installed_quantity: number;
    delivery_confirmed: boolean;
    stages: Record<string, TraceStage>;
  };
  unconfirmed_stages: string[];
}

const NONE = "__none";

/** Строку number-инпута → number | null. */
function numOrNull(v: string): number | null {
  const t = v.trim().replace(/\s/g, "").replace(",", ".");
  if (!t) return null;
  const n = Number(t);
  return Number.isFinite(n) ? n : null;
}

function ErrorText({ message }: { message: string | null }) {
  if (!message) return null;
  return <p className="text-sm font-medium text-red-600" role="alert">{message}</p>;
}

/* ================= Главный вид ================= */

/** R-06-058: deep link из page.tsx (#/rfqs/<id> | #/quotes/<id>). */
export interface CommercialDeepLink {
  entity: "rfqs" | "quotes";
  id: string;
}

export function CommercialView({ me, deepLink }: { me: Me; deepLink?: CommercialDeepLink | null }) {
  // Обновление списков после создания лида/RFQ/КП из create-меню (в т.ч. когда мы уже в разделе)
  const [reloadKey, setReloadKey] = useState(0);
  // R-06-058: глубокая ссылка открывает вкладку RFQ/КП — вкладка выводится из deepLink
  // (без setState-in-effect), ручное переключение — в userTab
  const [userTab, setUserTab] = useState("leads");
  const tab = deepLink?.entity === "quotes" ? "quotes" : deepLink?.entity === "rfqs" ? "rfqs" : userTab;
  useEffect(() => {
    const handler = (e: Event) => {
      const d = (e as CustomEvent<string>).detail;
      if (d === "lead" || d === "rfq" || d === "quote") setReloadKey((k) => k + 1);
    };
    window.addEventListener("mc:entity-created", handler);
    return () => window.removeEventListener("mc:entity-created", handler);
  }, []);
  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Коммерческий контур</h1>
        <p className="text-sm text-zinc-500">Лиды → RFQ → документы → AI-анализ → требования → подбор → КП с Margin Guard → согласование</p>
      </div>
      <Tabs value={tab} onValueChange={setUserTab} className="space-y-4">
        <TabsList>
          <TabsTrigger value="leads">Лиды</TabsTrigger>
          <TabsTrigger value="rfqs">RFQ</TabsTrigger>
          <TabsTrigger value="quotes">КП</TabsTrigger>
          <TabsTrigger value="approvals">Согласования</TabsTrigger>
        </TabsList>
        <TabsContent value="leads"><LeadsTab key={`leads-${reloadKey}`} me={me} /></TabsContent>
        <TabsContent value="rfqs"><RfqsTab key={`rfqs-${reloadKey}`} me={me} deepLinkId={deepLink?.entity === "rfqs" ? deepLink.id : null} /></TabsContent>
        <TabsContent value="quotes"><QuotesTab key={`quotes-${reloadKey}`} me={me} deepLinkId={deepLink?.entity === "quotes" ? deepLink.id : null} /></TabsContent>
        <TabsContent value="approvals"><ApprovalsTab /></TabsContent>
      </Tabs>
    </div>
  );
}

/* ================= Лиды ================= */

function LeadsTab({ me }: { me: Me }) {
  const { toast } = useToast();
  const [leads, setLeads] = useState<LeadRow[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [filter, setFilter] = useState("ALL");
  // R-06-009: фильтры источник/период + поиск + bulk-выбор (статус — воронка выше)
  const [sourceFilter, setSourceFilter] = useState("ALL");
  const [ownerFilter, setOwnerFilter] = useState("ALL");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [bulkBusy, setBulkBusy] = useState(false);
  // R-06-048: сортировка/пагинация/колонки
  const [sortKey, setSortKey] = useState<string | null>(null);
  const [sortDir, setSortDir] = useState<SortDir>(null);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [columns, toggleColumn] = useVisibleColumns(
    "leads", ["lead", "source", "owner", "status", "value", "probability"],
  );
  const canUpdate = can(me.permissions, "lead.update");
  const canDelete = can(me.permissions, "lead.delete");

  const load = useCallback(() => {
    // Серверный поиск — по name/description (search_fields ресурса leads)
    // page_size ≤ 100 — серверный лимит (422 VALIDATION_ERROR при 200)
    apiList<LeadRow>("/leads?page_size=100").then((r) => setLeads(r.rows)).catch((e) => setErr(e.message));
  }, []);
  useEffect(() => { load(); }, [load]);
  // Смена фильтра — возврат на 1-ю страницу (без эффекта: setPage в сеттерах)

  /** Удаление лида (soft delete на бэке); ошибка пробрасывается в ConfirmDeleteDialog. */
  async function remove(l: LeadRow) {
    await api(`/leads/${l.id}`, { method: "DELETE" });
    toast({ title: "Лид удалён", description: l.name });
    load();
  }

  /** R-06-009: bulk «В архив» — последовательные переходы существующим эндпоинтом
   *  /leads/{id}/transition (серверного bulk для лидов нет — честно, частичный успех). */
  async function bulkArchive() {
    if (bulkBusy || selected.size === 0) return;
    setBulkBusy(true);
    let ok = 0, failed = 0;
    for (const id of selected) {
      try {
        await api(`/leads/${id}/transition`, { method: "POST", body: { to_status: "ARCHIVED" } });
        ok += 1;
      } catch {
        failed += 1;
      }
    }
    toast({
      title: `В архив: ${ok} из ${selected.size}`,
      description: failed > 0 ? `Не удалось перевести: ${failed} (машина статусов)` : "Выбранные лиды заархивированы",
      variant: failed > 0 ? "destructive" : undefined,
    });
    setSelected(new Set());
    setBulkBusy(false);
    load();
  }

  /** Восстановление из архива: ARCHIVED → NEW (workflow LEAD). */
  async function restore(l: LeadRow) {
    try {
      await api(`/leads/${l.id}/transition`, { method: "POST", body: { to_status: "NEW" } });
      toast({ title: "Лид восстановлен из архива", description: `${l.name} — статус «Новый»` });
      setFilter("ALL");
      load();
    } catch (e) {
      toast({ title: "Не удалось восстановить", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    }
  }

  /** MASTER SPEC S7: связанное преобразование Lead → RFQ (дедуп активного RFQ — 409 с существующим). */
  async function toRfq(l: LeadRow) {
    try {
      const r = await api<{ id: string; number: string }>(`/leads/${l.id}/to-rfq`, { method: "POST", body: {} });
      toast({ title: "RFQ создан", description: `${r.number} связан с лидом «${l.name}»` });
    } catch (e) {
      toast({ title: "RFQ не создан", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    }
  }

  if (err) return <Alert err={err} />;
  if (!leads) return <Skeleton className="h-64" />;
  const funnel = ["NEW", "QUALIFICATION", "IN_PROGRESS", "QUOTATION", "NEGOTIATION", "WON", "LOST", "ARCHIVED"];
  // R-06-009: фильтры источник/менеджер/период + поиск; статус — воронка-чипы выше
  const searchQ = search.trim().toLowerCase();
  const sources = [...new Set(leads.map((l) => l.source).filter(Boolean))] as string[];
  const owners = [...new Set(leads.map((l) => l.owner_user_id).filter(Boolean))] as string[];
  const filtered = leads
    .filter((l) => filter === "ALL" || l.status === filter)
    .filter((l) => sourceFilter === "ALL" || l.source === sourceFilter)
    .filter((l) => ownerFilter === "ALL" || l.owner_user_id === ownerFilter)
    .filter((l) => !dateFrom || l.created_at.slice(0, 10) >= dateFrom)
    .filter((l) => !dateTo || l.created_at.slice(0, 10) <= dateTo)
    .filter((l) => !searchQ || l.name.toLowerCase().includes(searchQ));
  const sorted = sortRows(filtered, sortKey, sortDir);
  const pageRows = sorted.slice((page - 1) * pageSize, page * pageSize);
  function toggleSort(key: string) {
    setSortKey((prevKey) => {
      if (prevKey === key) { setSortDir(nextSortDir(sortDir)); return key; }
      setSortDir("asc");
      return key;
    });
    setPage(1);
  }
  function toggleSelected(id: string, on: boolean) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (on) next.add(id); else next.delete(id);
      return next;
    });
  }
  const actionsColVisible = canUpdate || canDelete;
  return (
    <div className="space-y-4">
      {/* Фильтр по статусам, включая архив; клик по чипу — фильтр, повторный — сброс */}
      <div className="flex flex-wrap gap-2">
        <button type="button" onClick={() => { setFilter("ALL"); setPage(1); }} aria-pressed={filter === "ALL"}
                className={cn(FILTER_CHIP, filter === "ALL" ? FILTER_CHIP_ON : toneBadge("NEW"))}>
          Все: {leads.length}
        </button>
        {funnel.map((s) => {
          const n = leads.filter((l) => l.status === s).length;
          return (
            <button key={s} type="button" onClick={() => { setFilter((f) => (f === s ? "ALL" : s)); setPage(1); }}
                    aria-pressed={filter === s}
                    className={cn(FILTER_CHIP, filter === s ? FILTER_CHIP_ON : toneBadge(s), n === 0 && filter !== s && "opacity-50")}>
              {statusLabel(s)}: {n}
            </button>
          );
        })}
      </div>
      {/* R-06-009: строка фильтров — источник / менеджер / период / поиск + колонки/CSV */}
      <div className="flex flex-wrap items-center gap-2">
        <Select value={sourceFilter} onValueChange={(v) => { setSourceFilter(v); setPage(1); }}>
          <SelectTrigger className="h-8 w-[170px]" aria-label="Фильтр по источнику"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value="ALL">Источник: все</SelectItem>
            {sources.map((s) => <SelectItem key={s} value={s}>{s}</SelectItem>)}
          </SelectContent>
        </Select>
        <Select value={ownerFilter} onValueChange={(v) => { setOwnerFilter(v); setPage(1); }}>
          <SelectTrigger className="h-8 w-[180px]" aria-label="Фильтр по менеджеру"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value="ALL">Менеджер: все</SelectItem>
            {owners.map((o) => <SelectItem key={o} value={o} className="font-mono text-xs">{o.slice(0, 8)}…</SelectItem>)}
          </SelectContent>
        </Select>
        <Input className="h-8 w-[150px]" type="date" aria-label="Создан с" value={dateFrom}
               onChange={(e) => { setDateFrom(e.target.value); setPage(1); }} />
        <Input className="h-8 w-[150px]" type="date" aria-label="Создан по" value={dateTo}
               onChange={(e) => { setDateTo(e.target.value); setPage(1); }} />
        <Input className="h-8 w-[190px]" type="search" placeholder="Поиск по названию…" aria-label="Поиск по лидам"
               value={search} onChange={(e) => { setSearch(e.target.value); setPage(1); }} />
        <div className="ml-auto flex items-center gap-2">
          <ColumnPicker
            columns={[
              { key: "lead", label: "Лид" }, { key: "source", label: "Источник" },
              { key: "owner", label: "Менеджер" }, { key: "status", label: "Статус" },
              { key: "value", label: "Оценка" }, { key: "probability", label: "Вероятность" },
            ]}
            visible={columns}
            onToggle={toggleColumn}
          />
          <ExportCsvButton
            rows={sorted}
            filename={`leads-${new Date().toISOString().slice(0, 10)}.csv`}
            label="CSV"
            columns={[
              { key: "lead", label: "Лид" }, { key: "source", label: "Источник" },
              { key: "owner", label: "Менеджер" }, { key: "status", label: "Статус" },
              { key: "value", label: "Оценка" }, { key: "probability", label: "Вероятность, %" },
            ]}
          />
        </div>
      </div>
      {/* R-06-009: панель bulk-действий (архивация выбранных) */}
      {selected.size > 0 && (
        <div className="flex flex-wrap items-center gap-2 rounded-lg border border-sky-200 bg-sky-50 px-3 py-2 text-sm">
          <span className="font-medium">Выбрано: {selected.size}</span>
          <Button size="sm" disabled={bulkBusy} onClick={bulkArchive}>
            {bulkBusy ? <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" /> : <ArchiveRestore className="mr-1.5 h-3.5 w-3.5" />}
            В архив
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setSelected(new Set())}>Снять выделение</Button>
        </div>
      )}
      <Card>
        <CardContent className="p-0">
          {/* Desktop: таблица (R-06-048) */}
          <div className="hidden overflow-x-auto md:block">
            <Table>
              <TableHeader>
                <TableRow>
                  {canUpdate && (
                    <TableHead className="w-9">
                      <Checkbox aria-label="Выбрать все на странице"
                                checked={pageRows.length > 0 && pageRows.every((l) => selected.has(l.id))}
                                onCheckedChange={(v) => {
                                  const on = v === true;
                                  setSelected((prev) => {
                                    const next = new Set(prev);
                                    pageRows.forEach((l) => (on ? next.add(l.id) : next.delete(l.id)));
                                    return next;
                                  });
                                }} />
                    </TableHead>
                  )}
                  {columns.has("lead") && <TableHead><SortHead label="Лид" dir={sortKey === "name" ? sortDir : null} onClick={() => toggleSort("name")} /></TableHead>}
                  {columns.has("source") && <TableHead>Источник</TableHead>}
                  {columns.has("owner") && <TableHead>Менеджер</TableHead>}
                  {columns.has("status") && <TableHead><SortHead label="Статус" dir={sortKey === "status" ? sortDir : null} onClick={() => toggleSort("status")} /></TableHead>}
                  {columns.has("value") && <TableHead className="text-right"><SortHead label="Оценка" dir={sortKey === "estimated_value" ? sortDir : null} onClick={() => toggleSort("estimated_value")} className="ml-auto" /></TableHead>}
                  {columns.has("probability") && <TableHead className="text-right">Вероятность</TableHead>}
                  {actionsColVisible && <TableHead className="w-44">Действия</TableHead>}
                </TableRow>
              </TableHeader>
              <TableBody>
                {pageRows.length === 0 && (
                  <TableRow>
                    <TableCell colSpan={8} className="py-8 text-center text-sm text-zinc-400">
                      Лидов нет — измените фильтры или создайте первый лид
                    </TableCell>
                  </TableRow>
                )}
                {pageRows.map((l) => (
                  <TableRow key={l.id}>
                    {canUpdate && (
                      <TableCell>
                        <Checkbox checked={selected.has(l.id)} onCheckedChange={(v) => toggleSelected(l.id, v === true)}
                                  aria-label={`Выбрать лид ${l.name}`} />
                      </TableCell>
                    )}
                    {columns.has("lead") && <TableCell className="font-medium">{l.name}</TableCell>}
                    {columns.has("source") && <TableCell className="text-zinc-500">{l.source}</TableCell>}
                    {columns.has("owner") && <TableCell className="font-mono text-xs text-zinc-400">{l.owner_user_id ? l.owner_user_id.slice(0, 8) + "…" : "—"}</TableCell>}
                    {columns.has("status") && <TableCell><Badge variant="outline" className={toneBadge(l.status)}>{statusLabel(l.status)}</Badge></TableCell>}
                    {columns.has("value") && <TableCell className="text-right">{fmtMoney(l.estimated_value)}</TableCell>}
                    {columns.has("probability") && <TableCell className="text-right">{l.probability ? `${Number(l.probability)}%` : "—"}</TableCell>}
                    {actionsColVisible && (
                      <TableCell>
                        <div className="flex items-center gap-1">
                          {l.status === "ARCHIVED" ? (
                            canUpdate && (
                              <Button size="sm" variant="outline" onClick={() => restore(l)}
                                      title="Вернуть лид в воронку (статус «Новый»)">
                                <ArchiveRestore className="mr-1 h-3.5 w-3.5" /> Восстановить
                              </Button>
                            )
                          ) : (
                            canUpdate && (
                              <div className="flex items-center gap-1">
                                <StatusMenu
                                  endpoint="leads" id={l.id} current={l.status}
                                  targets={LEAD_TRANSITIONS[l.status] ?? []}
                                  onChanged={load}
                                />
                                {/* MASTER SPEC S7 (ТЗ 7-8 ч.2): связанное преобразование Lead → RFQ */}
                                {l.status !== "WON" && (
                                  <Button size="sm" variant="outline" onClick={() => toRfq(l)}
                                          title="Создать RFQ из лида (с дедупликацией)">
                                    <FilePlus2 className="mr-1 h-3.5 w-3.5" /> RFQ
                                  </Button>
                                )}
                              </div>
                            )
                          )}
                          {canDelete && (
                            <ConfirmDeleteDialog
                              trigger={
                                <Button size="icon" variant="ghost"
                                        className="h-8 w-8 text-red-500 hover:bg-red-50 hover:text-red-600"
                                        aria-label={`Удалить лид ${l.name}`} title="Удалить лид">
                                  <Trash2 className="h-3.5 w-3.5" />
                                </Button>
                              }
                              title="Удалить лид?"
                              description={`«${l.name}» будет скрыт из системы безвозвратно. Если лид ещё может пригодиться, лучше перевести его в архив — заархивированный лид можно восстановить.`}
                              onConfirm={() => remove(l)}
                            />
                          )}
                        </div>
                      </TableCell>
                    )}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          {/* R-06-045: на <md таблица лидов → карточки */}
          <div className="space-y-2 p-3 md:hidden">
            {pageRows.length === 0 && <p className="py-6 text-center text-sm text-zinc-400">Лидов нет</p>}
            {pageRows.map((l) => (
              <div key={l.id} className="rounded-lg border p-3">
                <div className="flex items-center gap-2">
                  <span className="min-w-0 flex-1 truncate text-sm font-medium">{l.name}</span>
                  <Badge variant="outline" className={toneBadge(l.status)}>{statusLabel(l.status)}</Badge>
                </div>
                <div className="mt-1 flex flex-wrap gap-2 text-xs text-zinc-500">
                  {l.source && <span>{l.source}</span>}
                  <span>{fmtMoney(l.estimated_value)}</span>
                  {l.probability ? <span>{Number(l.probability)}%</span> : null}
                </div>
                {canUpdate && (
                  <div className="mt-2 flex gap-2">
                    {l.status === "ARCHIVED" ? (
                      <Button size="sm" variant="outline" className="min-h-11" onClick={() => restore(l)}>
                        <ArchiveRestore className="mr-1.5 h-4 w-4" /> Восстановить
                      </Button>
                    ) : (
                      <Button size="sm" variant="outline" className="min-h-11" onClick={() => toRfq(l)}>
                        <FilePlus2 className="mr-1.5 h-4 w-4" /> В RFQ
                      </Button>
                    )}
                  </div>
                )}
              </div>
            ))}
          </div>
          <PaginationBar page={page} pageSize={pageSize} total={sorted.length}
                         onPage={setPage} onPageSize={(n) => { setPageSize(n); setPage(1); }} />
        </CardContent>
      </Card>
    </div>
  );
}

function Alert({ err }: { err: string }) {
  return (
    <div className="rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-700" role="alert">
      {err}
    </div>
  );
}

/* ================= RFQ ================= */

/** Результат импорта RFQ из Excel (POST /rfqs/import-excel, multipart). */
interface RfqImportResult {
  rfq_id: string;
  imported_count: number;
  skipped?: { row: number; reason: string }[];
}

const DOC_TYPE_OPTIONS = [
  { value: "RFQ_LETTER", label: "Письмо-запрос (RFQ)" },
  { value: "SPECIFICATION", label: "Спецификация" },
  { value: "TECHNICAL_TASK", label: "Техническое задание" },
  { value: "OTHER", label: "Другое" },
];

const DOC_TERMINAL = new Set(["READY", "FAILED", "REVIEW_REQUIRED"]);

function RfqsTab({ me, deepLinkId }: { me: Me; deepLinkId?: string | null }) {
  const { toast } = useToast();
  const [rfqs, setRfqs] = useState<RfqRow[] | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [statusFilter, setStatusFilter] = useState("ALL");
  const [importing, setImporting] = useState(false);
  const importInputRef = useRef<HTMLInputElement>(null);
  const canAnalyze = can(me.permissions, "rfq.analyze");
  const canUpdate = can(me.permissions, "rfq.update");
  const canDelete = can(me.permissions, "rfq.delete");

  const load = useCallback(() => {
    apiList<RfqRow>("/rfqs?page_size=50").then((r) => setRfqs(r.rows)).catch(() => setRfqs([]));
  }, []);
  useEffect(() => { load(); }, [load]);

  // R-06-058: deep link #/rfqs/<id> — открыть детальную панель, если объект загружен
  // (в первой странице); иначе точечный GET /rfqs/{id}; 404 — честный тост.
  useEffect(() => {
    if (!deepLinkId) return;
    const inList = rfqs?.find((r) => r.id === deepLinkId);
    if (inList) {
      setSelectedId(deepLinkId);
      return;
    }
    if (rfqs === null) return; // список ещё грузится — не фейкаем 404
    let alive = true;
    api<RfqRow>(`/rfqs/${deepLinkId}`)
      .then((row) => {
        if (!alive) return;
        setRfqs((prev) => (prev?.some((r) => r.id === row.id) ? prev : [row, ...(prev ?? [])]));
        setSelectedId(row.id);
      })
      .catch(() => {
        if (alive) toast({ title: "RFQ по ссылке не найден", description: "Возможно, он удалён или нет права rfq.read", variant: "destructive" });
      });
    return () => { alive = false; };
  }, [deepLinkId, rfqs, toast]);

  /** Удаление RFQ: бэк удаляет требования/уточнения, блокирует при наличии КП/проектов. */
  async function remove(rfq: RfqRow) {
    await api(`/rfqs/${rfq.id}`, { method: "DELETE" });
    toast({ title: "RFQ удалён", description: `${rfq.number} — ${rfq.title}` });
    setSelectedId((cur) => (cur === rfq.id ? null : cur));
    load();
  }

  /** Импорт позиций RFQ из Excel (ТЗ PART 6 UX): multipart POST → тост → refetch списка. */
  async function importExcel(file: File) {
    if (importing) return;
    setImporting(true);
    try {
      const fd = new FormData();
      fd.append("file", file);
      const res = await apiUpload<RfqImportResult>("/rfqs/import-excel", fd);
      const skipped = Array.isArray(res.skipped) ? res.skipped : [];
      if (skipped.length > 0) console.warn("RFQ import: пропущенные строки", skipped);
      toast({
        title: `Импортировано ${res.imported_count} позиций`,
        description: skipped.length > 0
          ? `Создан новый RFQ · пропущено строк: ${skipped.length} (см. консоль)`
          : "Создан новый RFQ из файла Excel",
      });
      load();
    } catch (e) {
      toast({ title: "Импорт не удался", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally {
      setImporting(false);
    }
  }

  if (!rfqs) return <Skeleton className="h-64" />;
  const selected = rfqs.find((r) => r.id === selectedId) ?? null;
  const visibleRfqs = statusFilter === "ALL" ? rfqs : rfqs.filter((r) => r.status === statusFilter);
  return (
    <div className="space-y-4">
      {/* Тулбар: сохранённые виды + фильтр статуса + импорт Excel */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <SavedViewsBar
            resource="rfq"
            filters={{ status: statusFilter }}
            onApply={(v) => setStatusFilter(String(v.filters.status ?? "ALL"))}
            onClear={() => setStatusFilter("ALL")}
          />
          <Select value={statusFilter} onValueChange={setStatusFilter}>
            <SelectTrigger size="sm" className="w-[180px]" aria-label="Фильтр по статусу RFQ">
              <SelectValue placeholder="Статус" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="ALL">Все статусы</SelectItem>
              {RFQ_STATUSES.map((s) => (
                <SelectItem key={s} value={s}>{statusLabel(s)}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div className="flex items-center">
          <Button size="sm" variant="outline" disabled={importing}
                  onClick={() => importInputRef.current?.click()}
                  title="Загрузить .xlsx с позициями — создастся новый RFQ">
            {importing
              ? <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
              : <Upload className="mr-1.5 h-3.5 w-3.5" />}
            Импорт Excel
          </Button>
          <input
            ref={importInputRef}
            type="file"
            accept=".xlsx"
            className="hidden"
            aria-hidden
            tabIndex={-1}
            onChange={(e) => {
              const file = e.target.files?.[0];
              e.target.value = ""; // повторный выбор того же файла тоже срабатывает
              if (file) void importExcel(file);
            }}
          />
        </div>
      </div>
      <div className="grid gap-3">
        {visibleRfqs.length === 0 ? (
          <Card><CardContent className="p-6 text-sm text-zinc-500">
            {statusFilter === "ALL"
              ? "RFQ пока нет — загрузите письмо-запрос или создайте вручную."
              : `Нет RFQ в статусе «${statusLabel(statusFilter)}» — выберите другой статус или сбросьте фильтр.`}
          </CardContent></Card>
        ) : visibleRfqs.map((r) => (
          <Card key={r.id}
                className={cn("cursor-pointer transition-shadow hover:shadow-md", selectedId === r.id && "ring-1 ring-sky-300")}
                onClick={() => { setSelectedId(r.id); replaceObjectHash("rfqs", r.id); }}>
            <CardContent className="flex flex-wrap items-center justify-between gap-3 p-4">
              <div>
                <div className="font-medium">{r.title}</div>
                <div className="text-xs text-zinc-500">{r.number} · получено {fmtDate(r.received_at)} · срок {fmtDate(r.deadline)}</div>
              </div>
              <div className="flex items-center gap-2">
                {r.priority === "HIGH" && <Badge variant="outline" className="border-orange-200 text-orange-700">Высокий приоритет</Badge>}
                <Badge variant="outline" className={toneBadge(r.status)}>{statusLabel(r.status)}</Badge>
                {canDelete && (
                  <ConfirmDeleteDialog
                    trigger={
                      <Button size="icon" variant="ghost"
                              className="h-8 w-8 text-red-500 hover:bg-red-50 hover:text-red-600"
                              onClick={(e) => e.stopPropagation()}
                              aria-label={`Удалить RFQ ${r.number}`} title="Удалить RFQ">
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    }
                    title="Удалить RFQ?"
                    description={`${r.number} «${r.title}» будет удалён безвозвратно: вместе с ним удалятся требования и уточнения, документы RFQ будут скрыты. Удаление блокируется, если по RFQ уже есть КП или проекты.`}
                    onConfirm={() => remove(r)}
                  />
                )}
              </div>
            </CardContent>
          </Card>
        ))}
      </div>

      {selected && (
        <RfqDetail rfq={selected} me={me} onChanged={load} canAnalyze={canAnalyze} canUpdate={canUpdate} />
      )}
    </div>
  );
}

/* ================= GAP-001 (W2-2): Qualification RFQ ================= */
/** Состояние квалификации RFQ (GET /rfqs/{id}/qualification, ТЗ 10.22). */
type RfqQualification = {
  config?: { state?: string; mode?: string | null; min_prep_days?: number | null };
  active?: boolean;
  mode?: string | null;
  findings?: { code: string; explain?: string[] }[];
  facts?: { required_equipment_count?: number; deadline_days_to_deadline?: number | null };
};

const QUAL_FINDING_LABELS: Record<string, string> = {
  DEADLINE_BELOW_MIN_PREP: "Дедлайн раньше минимального времени подготовки",
  INCOMPLETE_RFQ: "Требуемое оборудование не определено (INCOMPLETE_RFQ)",
  CLIENT_BLACKLISTED: "Клиент в чёрном списке (BLOCK_RFQ)",
};

/** Честная индикация квалификации: пока правила организации не настроены,
 *  карточка НЕ показывает активную квалификацию (config.state ≠ VALID).
 *  Правила не дублируются на frontend: только отображение findings backend
 *  (Rules Engine, W2-2); доступ — rfq.read (контракт GET qualification). */
function RfqQualificationCard({ rfqId }: { rfqId: string }) {
  const [qual, setQual] = useState<RfqQualification | null>(null);
  useEffect(() => {
    let alive = true;
    api<RfqQualification>(`/rfqs/${rfqId}/qualification`)
      .then((q) => { if (alive) setQual(q); })
      .catch(() => { if (alive) setQual({}); });
    return () => { alive = false; };
  }, [rfqId]);
  if (!qual) return null;
  const state = qual.config?.state ?? "NOT_CONFIGURED";
  const findings = qual.findings ?? [];
  return (
    <Card>
      <CardContent className="flex flex-wrap items-center justify-between gap-2 p-4">
        <div className="text-xs text-zinc-500">
          Квалификация RFQ (ТЗ 10.22):{" "}
          {state !== "VALID"
            ? <span>не настроена — правила неактивны, процесс не ограничен</span>
            : <span>активна · режим {qual.mode === "BLOCK" ? "BLOCK (блокирует продвижение)" : "WARN (только предупреждения)"}</span>}
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {state === "VALID" && findings.length === 0 && (
            <Badge variant="outline" className="border-emerald-200 text-emerald-700">Квалификация пройдена</Badge>
          )}
          {findings.map((f) => (
            <Badge key={f.code} variant="outline"
                   className={f.code === "CLIENT_BLACKLISTED" ? "border-red-200 text-red-700" : "border-amber-200 text-amber-700"}>
              {QUAL_FINDING_LABELS[f.code] ?? f.code}
            </Badge>
          ))}
        </div>
      </CardContent>
    </Card>
  );
}

function RfqDetail({ rfq, me, onChanged, canAnalyze, canUpdate }: {
  rfq: RfqRow; me: Me; onChanged: () => void; canAnalyze: boolean; canUpdate: boolean;
}) {
  const { toast } = useToast();
  const [requirements, setRequirements] = useState<RequirementRow[] | null>(null);
  const [clarifications, setClarifications] = useState<ClarificationRow[] | null>(null);
  const [clarBusy, setClarBusy] = useState(false);
  const [answerFor, setAnswerFor] = useState<ClarificationRow | null>(null);
  // R-06-012: AI-черновик письма клиенту по открытым уточнениям (существующий /assistant/chat)
  const [letterOpen, setLetterOpen] = useState(false);
  const [letterBusy, setLetterBusy] = useState(false);
  const [letterText, setLetterText] = useState<string | null>(null);
  const [analysis, setAnalysis] = useState<AnalysisResult | null>(null);
  const [analysisBusy, setAnalysisBusy] = useState(false);
  const [extractBusy, setExtractBusy] = useState(false);
  const [quoteDialogOpen, setQuoteDialogOpen] = useState(false);
  const [linksOpen, setLinksOpen] = useState(false);

  const canMatch = can(me.permissions, "requirement.update");
  const canQuote = can(me.permissions, "quote.create");
  const matchedCount = requirements?.filter((r) => r.matched_equipment).length ?? 0;

  const loadRequirements = useCallback(async () => {
    try { setRequirements(await api<RequirementRow[]>(`/rfqs/${rfq.id}/requirements`)); }
    catch { setRequirements([]); }
  }, [rfq.id]);
  const loadClarifications = useCallback(async () => {
    try { setClarifications(await api(`/rfqs/${rfq.id}/clarifications`)); }
    catch { setClarifications([]); }
  }, [rfq.id]);
  useEffect(() => {
    setAnalysis(null);
    loadRequirements();
    loadClarifications();
  }, [loadRequirements, loadClarifications]);

  /** Запуск AI RFQ_ANALYZER: пробелы в требованиях + вопросы клиенту (ТЗ 9 ч.2). */
  async function runAnalysis() {
    setAnalysisBusy(true);
    try {
      const { job_id } = await api<{ job_id: string }>(`/rfqs/${rfq.id}/analyze`, { method: "POST" });
      toast({ title: "AI-анализ запущен", description: "Задача в очереди, обычно занимает несколько секунд" });
      const job = await pollJob(job_id);
      if (job.status === "FAILED") {
        toast({ title: "AI-анализ не удался", description: job.error ?? "Ошибка задачи", variant: "destructive" });
      } else if (job.status !== "COMPLETED") {
        toast({ title: "Анализ ещё выполняется", description: "Обновите страницу через минуту, результат появится в карточке RFQ" });
      } else {
        const out = (job.result?.output ?? {}) as AnalysisResult;
        setAnalysis({
          requirements_total: Number(out.requirements_total ?? 0),
          gaps: Array.isArray(out.gaps) ? out.gaps : [],
          questions: Array.isArray(out.questions) ? out.questions : [],
          recommendation: String(out.recommendation ?? ""),
        });
        loadClarifications();
      }
    } catch (e) {
      toast({ title: "Не удалось запустить анализ", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally {
      setAnalysisBusy(false);
    }
  }

  /** Повторное извлечение требований из последнего документа (DOCUMENT_ANALYZER). */
  async function extractRequirements() {
    setExtractBusy(true);
    try {
      const { job_id } = await api<{ job_id: string }>(`/rfqs/${rfq.id}/requirements/extract`, { method: "POST" });
      toast({ title: "Извлечение требований запущено", description: "Обрабатывается последний документ RFQ" });
      const job = await pollJob(job_id);
      if (job.status === "FAILED") {
        toast({ title: "Извлечение не удалось", description: job.error ?? "Ошибка задачи", variant: "destructive" });
      } else if (job.status !== "COMPLETED") {
        toast({ title: "Извлечение ещё выполняется", description: "Обновите страницу через минуту" });
      } else {
        const created = Number((job.result?.output as Record<string, unknown> | undefined)?.requirements_created ?? 0);
        toast({ title: "Извлечение завершено", description: `Новых требований: ${created}` });
        loadRequirements();
      }
    } catch (e) {
      toast({ title: "Не удалось запустить извлечение", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally {
      setExtractBusy(false);
    }
  }

  /** R-06-012: [Сформировать письмо клиенту] — AI-draft через /assistant/chat
   *  (существующий AI API, право ai.run). Черновик показывается в диалоге с
   *  копированием; автоматической отправки нет — human-in-the-loop. */
  async function generateClientLetter() {
    if (letterBusy) return;
    const open = (clarifications ?? []).filter((c) => !CLARIFICATION_TERMINAL.has(c.status));
    if (open.length === 0) {
      toast({ title: "Открытых уточнений нет", description: "Письмо формируется по вопросам в статусах DRAFT/APPROVED/SENT" });
      return;
    }
    setLetterBusy(true);
    setLetterOpen(true);
    setLetterText(null);
    try {
      const res = await api<{ answer: string }>("/assistant/chat", {
        method: "POST",
        body: {
          message: `Сформируй вежливое деловое письмо клиенту по RFQ «${rfq.number}»: перечисли уточнения и попроси подтвердить параметры. Не выдумывай данные, используй только перечисленные вопросы.`,
          context: { rfq_id: rfq.id, clarifications: open.map((c) => ({ id: c.id, question: c.question, status: c.status })) },
        },
      });
      setLetterText(res.answer ?? "");
    } catch (e) {
      setLetterText(null);
      toast({ title: "AI не смог сформировать письмо", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally {
      setLetterBusy(false);
    }
  }

  /** Действие по уточнению (human-in-the-loop, ТЗ 8.27): APPROVE → SEND → ANSWER.
   *  ANSWER (C1-a…C1-d): текст + доказательный источник + структурированные значения
   *  (применяет backend по детерминированной политике) + dedup_key (идемпотентность). */
  async function clarificationAction(id: string, action: "APPROVE" | "SEND" | "ANSWER" | "CANCEL",
                                    text?: string, answerPayload?: Record<string, unknown>) {
    setClarBusy(true);
    try {
      const res = await api<{ id: string; status: string; duplicate?: boolean; applications?: { status: string; reason: string | null }[] }>(
        `/rfqs/clarifications/${id}/action`, {
        method: "POST",
        body: action === "ANSWER" ? { action, text, ...(answerPayload ?? {}) } : { action },
      });
      const app = res.applications?.[0];
      toast({
        title: res.duplicate
          ? "Ответ уже был зафиксирован — повтор без двойных эффектов"
          : app && (app.status === "CONFLICT" || app.status === "SUPERSEDED")
            ? "Ответ зафиксирован, но НЕ применён к требованию"
            : `Уточнение: ${CLARIFICATION_STATUS_LABELS[res.status] ?? statusLabel(res.status)}`,
        description: res.duplicate ? (app?.reason ?? "идемпотентная обработка")
          : app?.reason
            ? app.reason
            : action === "APPROVE" ? "Черновик одобрен — теперь его можно отправить клиенту"
              : action === "SEND" ? "Одобренный вопрос отправлен клиенту — ответ ждите на почте"
                : action === "CANCEL" ? "Вопрос отменён — требование больше не ждёт ответа"
                  : "Ответ клиента зафиксирован: история ответов сохранена append-only",
        variant: app && (app.status === "CONFLICT" || app.status === "SUPERSEDED") ? "destructive" : undefined,
      });
      setAnswerFor(null);
      loadClarifications();
      loadRequirements();
    } catch (e) {
      toast({ title: "Действие не выполнено", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally {
      setClarBusy(false);
    }
  }

  return (
    <div className="space-y-4">
      {/* Шапка RFQ + воронка */}
      <Card>
        <CardContent className="flex flex-wrap items-center justify-between gap-3 p-4">
          <div>
            <div className="text-lg font-semibold">{rfq.title}</div>
            <div className="text-xs text-zinc-500">{rfq.number} · срок ответа {fmtDate(rfq.deadline)}</div>
          </div>
          <div className="flex items-center gap-2">
            <CopyLinkButton entity="rfqs" id={rfq.id} label="RFQ" />
            <Badge variant="outline" className={toneBadge(rfq.status)}>{statusLabel(rfq.status)}</Badge>
            <StatusMenu
              endpoint="rfqs" id={rfq.id} current={rfq.status}
              targets={RFQ_TRANSITIONS[rfq.status] ?? []}
              disabled={!canUpdate} onChanged={onChanged}
            />
          </div>
        </CardContent>
      </Card>

      <RfqQualificationCard key={rfq.id} rfqId={rfq.id} />

      <div className="grid gap-4 lg:grid-cols-2">
        <RfqDocumentsCard rfqId={rfq.id} me={me} onRequirementsChanged={loadRequirements} onExtract={extractRequirements} extractBusy={extractBusy} canAnalyze={canAnalyze} />
        <RfqAnalysisCard
          busy={analysisBusy} canAnalyze={canAnalyze} analysis={analysis}
          onRun={runAnalysis} requirementCount={requirements?.length ?? 0}
        />
      </div>

      {/* Требования + подбор */}
      <Card>
        <CardHeader className="flex-row items-start justify-between space-y-0">
          <div className="space-y-1.5">
            <CardTitle className="text-base">Требования ({requirements?.length ?? 0}), подобрано: {matchedCount}</CardTitle>
            <CardDescription>Матрица требований с источниками · подбор оборудования из каталога · привязка менеджером</CardDescription>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" variant="outline" onClick={() => setLinksOpen(true)}
                    title="История извлечений: журнал сопоставления прежних и новых требований (основание + результат каждой попытки)">
              <History className="mr-1.5 h-4 w-4" /> История извлечений
            </Button>
            {canQuote && (
              <Button size="sm" onClick={() => setQuoteDialogOpen(true)} disabled={matchedCount === 0}
                      title={matchedCount === 0 ? "Сначала подберите оборудование к требованиям" : undefined}>
                <Gauge className="mr-2 h-4 w-4" /> Создать КП из требований
              </Button>
            )}
          </div>
        </CardHeader>
        <CardContent>
          {!requirements ? <Skeleton className="h-40" /> : requirements.length === 0 ? (
            <p className="text-sm text-zinc-500">Требований пока нет — загрузите документ и запустите извлечение (AI разберёт позиции).</p>
          ) : (
            <div className="space-y-2">
              {requirements.map((req) => (
                <RequirementCard key={req.id} req={req} rfqId={rfq.id} canMatch={canMatch} onChanged={loadRequirements} />
              ))}
            </div>
          )}
          {clarifications && clarifications.length > 0 && (
            <div className="mt-4 space-y-2 border-t pt-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="text-sm font-semibold">Clarification Center — вопросы клиенту</div>
                {/* R-06-012: AI-черновик письма по открытым уточнениям */}
                <Button size="sm" variant="outline" disabled={letterBusy}
                        onClick={() => void generateClientLetter()}
                        title="Сформировать черновик письма клиенту по открытым уточнениям (AI, human-in-the-loop)">
                  {letterBusy ? <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" /> : <Sparkles className="mr-1.5 h-3.5 w-3.5" />}
                  Сформировать письмо клиенту
                </Button>
              </div>
              {clarifications.map((c) => (
                <div key={c.id} className="rounded-lg border p-3 text-sm">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span>{c.question}</span>
                    <Badge variant="outline" className={toneBadge(c.status)}>
                      {CLARIFICATION_STATUS_LABELS[c.status] ?? statusLabel(c.status)}
                    </Badge>
                  </div>
                  {c.requirement_id && (
                    <div className="mt-1 text-xs text-zinc-500">
                      Требование: <span className="font-medium text-zinc-700">{c.requirement_name ?? c.requirement_id}</span>
                    </div>
                  )}
                  {c.draft_text && c.draft_text !== c.question && (
                    <div className="mt-2 rounded bg-zinc-50 px-3 py-2 text-xs text-zinc-600">Черновик письма: {c.draft_text}</div>
                  )}
                  {c.answer_text && <div className="mt-2 rounded bg-emerald-50 px-3 py-2 text-xs text-emerald-800">Ответ (последний): {c.answer_text}</div>}
                  {(c.answers_history?.length ?? 0) > 0 && (
                    <details className="mt-2">
                      <summary className="cursor-pointer text-xs text-zinc-500 hover:text-zinc-700">
                        История ответов ({c.answers_history!.length}) — предыдущие не теряются
                      </summary>
                      <div className="mt-1.5 space-y-1.5">
                        {c.answers_history!.map((a, i) => (
                          <div key={a.id || i} className="rounded border border-zinc-200 bg-white px-2.5 py-1.5 text-xs text-zinc-700">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="text-zinc-400">{fmtDate(a.created_at)}</span>
                              <Badge variant="outline" className="h-4 px-1 text-[10px]">
                                {a.source === "DOCUMENT" ? "источник: документ" : a.source === "IMPORT" ? "источник: импорт" : "источник: ручная фиксация"}
                              </Badge>
                              {a.outcome && (
                                <Badge variant="outline" className={cn("h-4 px-1 text-[10px]", OUTCOME_TONE[a.outcome.status])}>
                                  {OUTCOME_LABELS[a.outcome.status] ?? a.outcome.status}
                                </Badge>
                              )}
                            </div>
                            <div className="mt-1">{a.answer_text}</div>
                            {(a.source_document_id || a.source_ref) && (
                              <div className="mt-1 text-[11px] text-zinc-500">
                                {a.source_document_id && <>документ: <span className="font-mono">{a.source_document_id.slice(0, 8)}</span> · </>}
                                {a.source_document_version_id && <>версия: <span className="font-mono">{a.source_document_version_id.slice(0, 8)}</span> · </>}
                                {a.source_ref && <>ссылка: {a.source_ref}</>}
                              </div>
                            )}
                            {!a.source_document_id && !a.source_ref && (
                              <div className="mt-1 text-[11px] text-zinc-400">источник не подтверждён документом/ссылкой (ручная фиксация оператором)</div>
                            )}
                            {a.outcome && <AnswerOutcomeBlock outcome={a.outcome} />}
                          </div>
                        ))}
                      </div>
                    </details>
                  )}
                  {canUpdate && !CLARIFICATION_TERMINAL.has(c.status) && (
                    <div className="mt-2.5 flex flex-wrap gap-2">
                      {c.status === "DRAFT" && (
                        <Button size="sm" variant="outline" disabled={clarBusy}
                                onClick={() => void clarificationAction(c.id, "APPROVE")}
                                title="Одобрить черновик письма клиенту (human-in-the-loop)">
                          <Check className="mr-1.5 h-3.5 w-3.5" /> Одобрить
                        </Button>
                      )}
                      {c.status === "APPROVED" && (
                        <Button size="sm" variant="outline" disabled={clarBusy}
                                onClick={() => void clarificationAction(c.id, "SEND")}
                                title="Отправить одобренный вопрос клиенту">
                          <Send className="mr-1.5 h-3.5 w-3.5" /> Отправить клиенту
                        </Button>
                      )}
                      <Button size="sm" variant="outline" disabled={clarBusy} onClick={() => setAnswerFor(c)}
                              title="Зафиксировать ответ клиента">
                        <MessageSquareReply className="mr-1.5 h-3.5 w-3.5" /> Ответить
                      </Button>
                      <Button size="sm" variant="ghost" disabled={clarBusy}
                              onClick={() => void clarificationAction(c.id, "CANCEL")}
                              title="Отменить вопрос — дубль или неактуально; история сохранится">
                        <Trash2 className="mr-1.5 h-3.5 w-3.5" /> Отменить
                      </Button>
                    </div>
                  )}
                </div>
              ))}
              {/* R-06-012: диалог AI-черновика письма клиенту (копирование, без автосохранения) */}
              <Dialog open={letterOpen} onOpenChange={setLetterOpen}>
                <DialogContent className="sm:max-w-lg">
                  <DialogHeader>
                    <DialogTitle>Черновик письма клиенту (AI)</DialogTitle>
                    <DialogDescription>
                      Сформирован по открытым уточнениям RFQ «{rfq.number}». Проверьте перед отправкой —
                      автоматической отправки нет (human-in-the-loop).
                    </DialogDescription>
                  </DialogHeader>
                  {letterBusy ? (
                    <div className="space-y-2"><Skeleton className="h-4 w-full" /><Skeleton className="h-4 w-4/5" /><Skeleton className="h-4 w-3/5" /></div>
                  ) : letterText ? (
                    <Textarea readOnly value={letterText} rows={10} className="resize-none font-mono text-xs"
                              aria-label="Черновик письма" />
                  ) : (
                    <p className="text-sm text-zinc-500">Письмо не сформировано — см. уведомление об ошибке.</p>
                  )}
                  <DialogFooter>
                    <Button variant="outline" onClick={() => setLetterOpen(false)}>Закрыть</Button>
                    <Button disabled={!letterText || letterBusy}
                            onClick={() => {
                              if (!letterText) return;
                              void navigator.clipboard.writeText(letterText)
                                .then(() => toast({ title: "Скопировано в буфер обмена" }))
                                .catch(() => toast({ title: "Не удалось скопировать", variant: "destructive" }));
                            }}>
                      <ClipboardPaste className="mr-1.5 h-3.5 w-3.5" /> Скопировать
                    </Button>
                  </DialogFooter>
                </DialogContent>
              </Dialog>
            </div>
          )}
          {canUpdate && <ClarificationForm rfqId={rfq.id} onCreated={loadClarifications} />}
        </CardContent>
      </Card>

      {quoteDialogOpen && (
        <QuoteFromRequirementsDialog
          rfq={rfq}
          requirements={(requirements ?? []).filter((r) => r.matched_equipment)}
          onClose={() => setQuoteDialogOpen(false)}
        />
      )}

      {linksOpen && (
        <ExtractLinksDialog
          rfqId={rfq.id}
          canReview={canMatch}
          onClose={() => setLinksOpen(false)}
          onChanged={loadRequirements}
        />
      )}

      {answerFor && (
        <ClarificationAnswerDialog
          clarification={answerFor}
          rfqId={rfq.id}
          busy={clarBusy}
          onClose={() => setAnswerFor(null)}
          onSubmit={(text, payload) => void clarificationAction(answerFor.id, "ANSWER", text, payload)}
        />
      )}
    </div>
  );
}

/* ---------- Документы RFQ: загрузка + статусы ---------- */

function RfqDocumentsCard({ rfqId, me, onRequirementsChanged, onExtract, extractBusy, canAnalyze }: {
  rfqId: string; me: Me; onRequirementsChanged: () => void;
  onExtract: () => void; extractBusy: boolean; canAnalyze: boolean;
}) {
  const { toast } = useToast();
  const [docs, setDocs] = useState<RfqDocRow[] | null>(null);
  const [uploading, setUploading] = useState(false);
  const [docType, setDocType] = useState(DOC_TYPE_OPTIONS[0].value);
  const [viewerDoc, setViewerDoc] = useState<DocumentRow | null>(null);
  const [pasteOpen, setPasteOpen] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const canUpload = can(me.permissions, "document.upload");

  const load = useCallback(async () => {
    // сид хранит entity_type в верхнем регистре; на всякий случай пробуем оба варианта
    let rows: RfqDocRow[] = [];
    try {
      rows = (await apiList<RfqDocRow>(`/documents?entity_type=RFQ&entity_id=${rfqId}&page_size=50`)).rows;
    } catch { rows = []; }
    if (rows.length === 0) {
      try {
        rows = (await apiList<RfqDocRow>(`/documents?entity_type=rfq&entity_id=${rfqId}&page_size=50`)).rows;
      } catch { /* ignore */ }
    }
    setDocs(rows);
  }, [rfqId]);
  useEffect(() => { load(); }, [load]);

  /** Загрузка → polling processing-status → обновление документов и требований. */
  async function handleUpload(file: File) {
    setUploading(true);
    try {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("document_type", docType);
      fd.append("entity_type", "RFQ");
      fd.append("entity_id", rfqId);
      const created = await apiUpload<RfqDocRow>("/documents/upload", fd);
      toast({ title: "Документ загружен", description: `${created.name} — пайплайн обработки запущен` });
      // poll: статус пайплайна (VALIDATE→OCR→EXTRACT→INDEX→READY)
      for (let i = 0; i < 16; i++) {
        await sleep(2500);
        const st = await api<RfqDocRow & { job: { status: string; stage: string | null } | null }>(`/documents/${created.id}/processing-status`);
        if (DOC_TERMINAL.has(st.status)) {
          toast({
            title: st.status === "READY" ? "Документ обработан" : `Документ: ${statusLabel(st.status)}`,
            description: st.status === "READY"
              ? "Требования извлечены (если документ содержал позиции)" : undefined,
            variant: st.status === "FAILED" ? "destructive" : undefined,
          });
          break;
        }
      }
      await load();
      onRequirementsChanged();
    } catch (e) {
      toast({ title: "Ошибка загрузки", description: e instanceof Error ? e.message : "Не удалось загрузить файл", variant: "destructive" });
    } finally {
      setUploading(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  async function download(doc: RfqDocRow) {
    try {
      const { url } = await api<{ url: string }>(`/documents/${doc.id}/download`);
      // подписанная ссылка относительная (/api/v1/...) — переписываем через прокси /api/mc
      window.open(url.startsWith("/api/v1") ? apiUrl(url) : url, "_blank", "noopener");
    } catch (e) {
      toast({ title: "Скачивание недоступно", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    }
  }

  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="flex items-center gap-2 text-base"><FileText className="h-4 w-4" /> Документы RFQ</CardTitle>
        <CardDescription>
          Письма, спецификации, ТЗ. Поддерживаются txt, pdf, docx, xlsx, csv, eml — текст и позиции распознаются автоматически.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {canUpload && (
          <div className="space-y-2">
            <div className="flex flex-wrap items-end gap-2">
              <div className="min-w-44 flex-1 space-y-1.5">
                <Label className="text-xs">Тип документа</Label>
                <Select value={docType} onValueChange={setDocType}>
                  <SelectTrigger aria-label="Тип документа"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    {DOC_TYPE_OPTIONS.map((t) => <SelectItem key={t.value} value={t.value}>{t.label}</SelectItem>)}
                  </SelectContent>
                </Select>
              </div>
              <div className="flex-1 space-y-1.5">
                <Label className="text-xs" htmlFor={`doc-file-${rfqId}`}>Файл (txt, pdf, docx, xlsx, csv…)</Label>
                <Input id={`doc-file-${rfqId}`} ref={fileRef} type="file" accept=".txt,.pdf,.docx,.xlsx,.xls,.csv,.eml,.json,.xml,.png,.jpg,.jpeg"
                       disabled={uploading} onChange={(e) => { const f = e.target.files?.[0]; if (f) handleUpload(f); }} />
              </div>
              <Button type="button" variant="outline" disabled={uploading} onClick={() => setPasteOpen(true)}
                      title="Вставить скопированный текст письма — он загрузится как документ TXT">
                <ClipboardPaste className="mr-2 h-4 w-4" /> Вставить текст
              </Button>
              {uploading && <Loader2 className="mb-1.5 h-4 w-4 animate-spin text-zinc-400" />}
            </div>
            <p className="text-xs text-zinc-400">
              PDF-скан без текстового слоя? Скопируйте текст письма в чат-клиенте и загрузите его кнопкой «Вставить текст».
            </p>
          </div>
        )}

        {!docs ? <Skeleton className="h-16" /> : docs.length === 0 ? (
          <p className="text-sm text-zinc-500">Документов ещё нет.</p>
        ) : (
          <div className="space-y-2">
            {docs.map((d) => (
              <div key={d.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2">
                <div className="min-w-0">
                  <button className="truncate text-sm font-medium hover:underline" onClick={() => setViewerDoc(d)} title={d.name}>
                    {d.name}
                  </button>
                  <div className="text-xs text-zinc-500">{d.document_type} · загружен {fmtDate(d.created_at)}</div>
                </div>
                <div className="flex items-center gap-1.5">
                  <Badge variant="outline" className={toneBadge(d.status)}>{statusLabel(d.status)}</Badge>
                  <Button size="icon" variant="ghost" className="h-7 w-7" title="Скачать" onClick={() => download(d)} aria-label={`Скачать ${d.name}`}>
                    <Download className="h-3.5 w-3.5" />
                  </Button>
                </div>
              </div>
            ))}
          </div>
        )}

        {canAnalyze && (
          <Button size="sm" variant="outline" onClick={onExtract} disabled={extractBusy || !docs || docs.length === 0}
                  title={!docs || docs.length === 0 ? "Сначала загрузите документ" : "Повторно извлечь требования из последнего документа"}>
            {extractBusy ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Sparkles className="mr-2 h-4 w-4" />}
            Извлечь требования из документа
          </Button>
        )}

        {pasteOpen && (
          <PasteTextDialog busy={uploading} onClose={() => setPasteOpen(false)}
                           onSubmit={(text) => {
                             setPasteOpen(false);
                             const stamp = new Date().toISOString().slice(0, 10);
                             const file = new File([text], `Вставленный текст ${stamp}.txt`, { type: "text/plain" });
                             void handleUpload(file);
                           }} />
        )}

        {viewerDoc && (
          <DocumentViewer document={viewerDoc} onClose={() => { setViewerDoc(null); load(); }} />
        )}
      </CardContent>
    </Card>
  );
}

/* ---------- Вставка скопированного текста как документа RFQ ---------- */

function PasteTextDialog({ busy, onClose, onSubmit }: {
  busy: boolean; onClose: () => void; onSubmit: (text: string) => void;
}) {
  const [text, setText] = useState("");
  return (
    <Dialog open onOpenChange={(o) => { if (!busy && o === false) onClose(); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Вставить текст запроса</DialogTitle>
          <DialogDescription>
            Скопируйте текст письма клиента (например, из почты или мессенджера) — он будет загружен как документ TXT и обработан пайплайном: требования извлекутся из строк вида «Поз. 1. Название — N шт.».
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <Textarea rows={12} value={text} onChange={(e) => setText(e.target.value)}
                    placeholder={"Например:\nПоз. 1. Преобразователь частоты 7,5 кВт — 3 шт.\nПоз. 2. Кабель КВВГнг 5х2,5 — 250 м"} />
          <div className="flex items-center justify-between text-xs text-zinc-400">
            <span>{text.trim() ? `${text.trim().length} символов` : "Текст пока пуст"}</span>
          </div>
        </div>
        <DialogFooter className="gap-2">
          <Button variant="outline" onClick={onClose} disabled={busy}>Отмена</Button>
          <Button disabled={busy || !text.trim()} onClick={() => onSubmit(text)}>
            Загрузить как документ
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/* ---------- AI-анализ RFQ ---------- */

function RfqAnalysisCard({ busy, canAnalyze, analysis, onRun, requirementCount }: {
  busy: boolean; canAnalyze: boolean; analysis: AnalysisResult | null; onRun: () => void; requirementCount: number;
}) {
  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="flex items-center gap-2 text-base"><Sparkles className="h-4 w-4" /> AI-анализ RFQ</CardTitle>
        <CardDescription>Агент RFQ_ANALYZER: пробелы в требованиях, вопросы клиенту, рекомендация перехода</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <Button size="sm" onClick={onRun} disabled={busy || !canAnalyze || requirementCount === 0}
                title={requirementCount === 0 ? "Сначала извлеките требования из документа" : !canAnalyze ? "Нет права rfq.analyze" : undefined}>
          {busy ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Sparkles className="mr-2 h-4 w-4" />}
          Запустить AI-анализ
        </Button>
        {analysis && (
          <div className="space-y-3 rounded-lg border p-3">
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <Badge variant="outline">Требований: {analysis.requirements_total}</Badge>
              <Badge variant="outline" className={toneBadge(analysis.recommendation)}>
                Рекомендация: {analysis.recommendation === "QUOTATION" ? "переходить к КП" : analysis.recommendation === "CLARIFICATION" ? "запросить уточнения" : analysis.recommendation}
              </Badge>
            </div>
            {analysis.gaps.length > 0 && (
              <div className="space-y-1.5">
                <div className="text-sm font-semibold">Пробелы ({analysis.gaps.length})</div>
                {analysis.gaps.map((g) => (
                  <div key={g.requirement_id} className="rounded border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
                    <span className="font-medium">{g.name}</span> — нет параметров: {g.missing_parameters.join(", ")}
                  </div>
                ))}
              </div>
            )}
            {analysis.questions.length > 0 && (
              <div className="space-y-1.5">
                <div className="text-sm font-semibold">Вопросы клиенту ({analysis.questions.length})</div>
                <ul className="list-inside list-disc space-y-1 text-xs text-zinc-600">
                  {analysis.questions.map((q, i) => <li key={i}>{q}</li>)}
                </ul>
              </div>
            )}
            {analysis.gaps.length === 0 && (
              <div className="flex items-center gap-2 rounded border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-700">
                <CheckCircle2 className="h-4 w-4" /> Существенных пробелов не найдено — можно готовить КП.
              </div>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

/* ---------- Требование: подбор оборудования ---------- */

function RequirementCard({ req, rfqId, canMatch, onChanged }: {
  req: RequirementRow; rfqId: string; canMatch: boolean; onChanged: () => void;
}) {
  const { toast } = useToast();
  const [open, setOpen] = useState(false);
  const [candidates, setCandidates] = useState<CandidateRow[] | null>(null);
  const [searchQ, setSearchQ] = useState("");
  const [searchResults, setSearchResults] = useState<CandidateRow[] | null>(null);
  const [busy, setBusy] = useState(false);
  const conf = req.confidence != null ? Math.round(Number(req.confidence) * 100) : null;

  async function toggleMatch() {
    if (open) { setOpen(false); return; }
    setOpen(true);
    if (candidates === null && !req.matched_equipment) {
      setBusy(true);
      try {
        const res = await api<{ matches: CandidateRow[] }>("/equipment/match", {
          method: "POST", body: { requirement_id: req.id },
        });
        setCandidates(res.matches ?? []);
      } catch (e) {
        toast({ title: "Подбор не удался", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
        setCandidates([]);
      } finally {
        setBusy(false);
      }
    }
  }

  async function link(equipmentId: string, name: string) {
    setBusy(true);
    try {
      await api(`/rfqs/${rfqId}/requirements/${req.id}/match`, { method: "POST", body: { equipment_id: equipmentId } });
      toast({ title: "Оборудование привязано", description: name });
      setOpen(false);
      onChanged();
    } catch (e) {
      toast({ title: "Привязка не удалась", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally {
      setBusy(false);
    }
  }

  async function doSearch() {
    const q = searchQ.trim();
    if (!q) return;
    setBusy(true);
    try {
      const rows = await api<SearchHit[]>(`/equipment/search?q=${encodeURIComponent(q)}`);
      setSearchResults(rows.map((r) => ({
        equipment_id: r.id, name: r.name, manufacturer: r.manufacturer ?? null,
        part_number: r.part_number, default_price: r.default_price, currency: r.currency,
        score: 0, match_type: "SEARCH", result: "SEARCH", reasons: [],
      })));
    } catch (e) {
      toast({ title: "Поиск не удался", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally {
      setBusy(false);
    }
  }

  const list = req.matched_equipment ? null : (searchResults ?? candidates);

  /* ---- классификация (ручная) + приоритет/комментарий + переходы статуса + трассировка ---- */
  const [classDraft, setClassDraft] = useState(req.requirement_class ?? NONE);
  const [noteDraft, setNoteDraft] = useState(req.class_note ?? "");
  // MASTER SPEC S7 (ТЗ 12 ч.2): приоритет/комментарий — ручные поля матрицы требований
  const [prioDraft, setPrioDraft] = useState<string>(req.priority != null ? String(req.priority) : NONE);
  const [commentDraft, setCommentDraft] = useState(req.owner_comment ?? "");
  const [classBusy, setClassBusy] = useState(false);
  const [traceOpen, setTraceOpen] = useState(false);
  // ресинк черновиков классификации после перезагрузки требований (onChanged)
  useEffect(() => {
    setClassDraft(req.requirement_class ?? NONE);
    setNoteDraft(req.class_note ?? "");
    setPrioDraft(req.priority != null ? String(req.priority) : NONE);
    setCommentDraft(req.owner_comment ?? "");
  }, [req.id, req.requirement_class, req.class_note, req.priority, req.owner_comment]);
  const classDirty = classDraft !== (req.requirement_class ?? NONE)
    || noteDraft !== (req.class_note ?? "")
    || prioDraft !== (req.priority != null ? String(req.priority) : NONE)
    || commentDraft !== (req.owner_comment ?? "");

  async function saveClass() {
    setClassBusy(true);
    try {
      await api(`/rfqs/${rfqId}/requirements/${req.id}`, {
        method: "PATCH",
        body: {
          requirement_class: classDraft === NONE ? null : classDraft,
          class_note: noteDraft.trim() || null,
          // MASTER SPEC S7: приоритет/комментарий (ручные, аудит old→new)
          priority: prioDraft === NONE ? null : Number(prioDraft),
          owner_comment: commentDraft.trim() || null,
        },
      });
      toast({ title: "Классификация сохранена",
              description: `${req.name}: ${classDraft === NONE ? "класс снят" : REQUIREMENT_CLASS_LABELS[classDraft] ?? classDraft} · аудит old→new` });
      onChanged();
    } catch (e) {
      toast({ title: "Не удалось сохранить класс", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally {
      setClassBusy(false);
    }
  }

  async function transitionRequirement(to: string) {
    setClassBusy(true);
    try {
      await api(`/rfqs/${rfqId}/requirements/${req.id}/transition`, {
        method: "POST", body: { to_status: to },
      });
      toast({ title: "Статус требования изменён",
              description: `${REQUIREMENT_STATUS_LABELS[req.status] ?? req.status} → ${REQUIREMENT_STATUS_LABELS[to] ?? to}` });
      onChanged();
    } catch (e) {
      toast({ title: "Переход отклонён", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally {
      setClassBusy(false);
    }
  }

  const cls = req.requirement_class ?? null;
  const openClars = req.open_clarifications ?? 0;
  const pendingLinks = (req.unresolved_extract_links ?? []).length;

  return (
    <div className={cn("rounded-lg border", req.status === "SUPERSEDED" && "opacity-70")}>
      <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2.5">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <span className="text-zinc-400">#{req.line_number}</span>
            <span className={cn("font-medium", req.status === "SUPERSEDED" && "text-zinc-500 line-through")}>{req.name}</span>
            <Badge variant="outline" className={toneBadge(req.status)}>
              {REQUIREMENT_STATUS_LABELS[req.status] ?? statusLabel(req.status)}
            </Badge>
            {cls && (
              <Badge variant="outline" title={req.class_note || undefined}
                     className={REQUIREMENT_CLASS_TONE[cls] ?? ""}>
                {REQUIREMENT_CLASS_LABELS[cls] ?? cls}
              </Badge>
            )}
            {openClars > 0 && (
              <Badge variant="outline" className="border-amber-200 bg-amber-50 text-amber-700">
                уточнение: {openClars}
              </Badge>
            )}
            {pendingLinks > 0 && (
              <Badge variant="outline" className="border-orange-300 bg-orange-50 text-orange-700"
                     title="Связь после повторного извлечения не подтверждена — проверьте в «Истории извлечений»">
                <Link2 className="mr-1 h-3 w-3" />связь требует проверки: {pendingLinks}
              </Badge>
            )}
          </div>
          <div className="mt-0.5 text-xs text-zinc-500">
            {fmtNum(req.quantity)} {req.unit}
            {req.source_page ? ` · источник: стр. ${req.source_page}` : ""}
            {req.source_fragment ? ` · ${req.source_fragment}` : ""}
            {conf != null ? ` · confidence ${conf}%` : ""}
          </div>
        </div>
        <div className="flex items-center gap-2">
          <Button size="sm" variant="ghost" onClick={() => setTraceOpen(true)}
                  title="Сквозная трассировка: КП → договор → проект → спецификация → закупка → поставка (только доказанные связи)">
            <Waypoints className="mr-1 h-3.5 w-3.5" /> Трассировка
          </Button>
          {req.matched_equipment ? (
            <div className="flex items-center gap-2 rounded border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-xs">
              <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
              <span className="font-medium text-emerald-800">{req.matched_equipment.name}</span>
              <span className="text-emerald-700">{fmtMoney(req.matched_equipment.default_price)}</span>
            </div>
          ) : (
            <Button size="sm" variant="outline" onClick={toggleMatch} disabled={!canMatch || (busy && open)}
                    title={!canMatch ? "Нет права requirement.update" : "Подобрать оборудование из каталога"}>
              {busy && open ? <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" /> : <PackageSearch className="mr-1 h-3.5 w-3.5" />}
              Подобрать
            </Button>
          )}
        </div>
      </div>

      {(canMatch || REQUIREMENT_TRANSITIONS[req.status]?.length) && (
        <div className="flex flex-wrap items-center gap-2 border-t bg-zinc-50/60 px-3 py-2 text-xs">
          <span className="text-zinc-400">Класс (только вручную):</span>
          <select
            aria-label="Классификация требования"
            className="h-7 rounded border border-zinc-300 bg-white px-1.5 text-xs"
            value={classDraft}
            onChange={(e) => setClassDraft(e.target.value)}
            disabled={!canMatch || classBusy}
          >
            <option value={NONE}>— не задан —</option>
            {Object.entries(REQUIREMENT_CLASS_LABELS).map(([k, v]) => (
              <option key={k} value={k}>{v}</option>
            ))}
          </select>
          {(classDraft === "EXCLUSION" || classDraft === "ASSUMPTION" || classDraft === "CONFLICT") && (
            <Input
              className="h-7 w-56 text-xs" placeholder="Основание (обязательное для исключения)"
              value={noteDraft} onChange={(e) => setNoteDraft(e.target.value)} disabled={!canMatch || classBusy}
            />
          )}
          {/* MASTER SPEC S7: приоритет + комментарий ответственного (матрица требований) */}
          <span className="mx-1 text-zinc-300">|</span>
          <span className="text-zinc-400">Приоритет:</span>
          <select
            aria-label="Приоритет требования"
            className="h-7 rounded border border-zinc-300 bg-white px-1.5 text-xs"
            value={prioDraft} onChange={(e) => setPrioDraft(e.target.value)}
            disabled={!canMatch || classBusy}
          >
            <option value={NONE}>—</option>
            {[1, 2, 3, 4, 5].map((p) => <option key={p} value={p}>{p}</option>)}
          </select>
          <Input
            className="h-7 w-56 text-xs" placeholder="Комментарий ответственного"
            aria-label="Комментарий ответственного к требованию"
            value={commentDraft} onChange={(e) => setCommentDraft(e.target.value)} disabled={!canMatch || classBusy}
          />
          {classDirty && canMatch && (
            <Button size="sm" variant="outline" className="h-7" disabled={classBusy}
                    onClick={() => void saveClass()}
                    title="Сохранить классификацию (право requirement.update, аудит old→new)">
              {classBusy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Check className="h-3.5 w-3.5" />} Сохранить
            </Button>
          )}
          <span className="mx-1 text-zinc-300">|</span>
          <span className="text-zinc-400">Статус:</span>
          <select
            aria-label="Переход статуса требования"
            className="h-7 rounded border border-zinc-300 bg-white px-1.5 text-xs"
            value="" onChange={(e) => { if (e.target.value) void transitionRequirement(e.target.value); }}
            disabled={!canMatch || classBusy || (REQUIREMENT_TRANSITIONS[req.status]?.length ?? 0) === 0}
          >
            <option value="">{REQUIREMENT_STATUS_LABELS[req.status] ?? req.status} — перейти к…</option>
            {(REQUIREMENT_TRANSITIONS[req.status] ?? []).map((t) => (
              <option key={t} value={t}>{REQUIREMENT_STATUS_LABELS[t] ?? t}</option>
            ))}
          </select>
        </div>
      )}

      {traceOpen && <RequirementTraceDialog rfqId={rfqId} requirementId={req.id} onClose={() => setTraceOpen(false)} />}

      {open && list !== null && (
        <div className="space-y-2 border-t bg-zinc-50 px-3 py-3">
          {candidates !== null && candidates.length === 0 && !searchResults && (
            <div className="space-y-1 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
              <p>Автоподбор не нашёл кандидатов — в каталоге нет подходящих позиций (или каталог пуст).</p>
              <p>Добавьте своё оборудование/услуги в раздел «Каталог» — после этого автоподбор начнёт находить кандидатов.</p>
              <button type="button" className="font-semibold underline underline-offset-2 hover:text-amber-700"
                      onClick={() => { window.location.hash = "#/catalog"; }}>
                Перейти в Каталог →
              </button>
            </div>
          )}
          {(list ?? []).map((c) => (
            <div key={c.equipment_id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-white px-3 py-2">
              <div className="min-w-0">
                <div className="text-sm font-medium">{c.name}</div>
                <div className="text-xs text-zinc-500">
                  {[c.manufacturer, c.part_number, c.default_price != null ? fmtMoney(c.default_price) : null].filter(Boolean).join(" · ")}
                </div>
                {c.reasons.length > 0 && <div className="mt-0.5 text-xs text-zinc-400">{c.reasons.join(" · ")}</div>}
                {c.conflicts && c.conflicts.length > 0 && (
                  <div className="mt-0.5 text-xs text-red-500">Конфликты: {c.conflicts.join("; ")}</div>
                )}
              </div>
              <div className="flex items-center gap-2">
                {c.result !== "SEARCH" && (
                  <Badge variant="outline" className={cn(
                    c.result === "MATCHED" ? "border-emerald-200 text-emerald-700" :
                    c.result === "CONFLICT" ? "border-red-200 text-red-600" :
                    "border-sky-200 text-sky-700")}>
                    {c.result === "MATCHED" ? `совпадение ${Math.round(c.score * 100)}%` :
                     c.result === "CONFLICT" ? "конфликт" :
                     c.result === "ALTERNATIVE" ? "аналог" : `вероятность ${Math.round(c.score * 100)}%`}
                  </Badge>
                )}
                <Button size="sm" variant="outline" disabled={busy} onClick={() => link(c.equipment_id, c.name)}>
                  Привязать
                </Button>
              </div>
            </div>
          ))}
          <div className="flex items-center gap-2">
            <div className="relative flex-1">
              <Search className="absolute left-2.5 top-2.5 h-3.5 w-3.5 text-zinc-400" />
              <Input className="pl-8" placeholder="Поиск по каталогу: название или артикул" value={searchQ}
                     onChange={(e) => setSearchQ(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") doSearch(); }} />
            </div>
            <Button size="sm" variant="outline" onClick={doSearch} disabled={busy || !searchQ.trim()}>Найти</Button>
          </div>
        </div>
      )}
    </div>
  );
}

/* ---------- Трассировка требования (ТЗ §7): только доказанные связи ---------- */

const STAGE_LABELS: Record<string, string> = {
  procurement_request: "Заявка", purchase_order: "Заказ (PO)",
  delivery: "Поставка/приёмка", installation: "Монтаж",
};

function RequirementTraceDialog({ rfqId, requirementId, onClose }: {
  rfqId: string; requirementId: string; onClose: () => void;
}) {
  const [rows, setRows] = useState<TraceRow[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    api<{ requirements: TraceRow[] }>(`/rfqs/${rfqId}/requirements/traceability`)
      .then((r) => setRows(r.requirements ?? []))
      .catch((e) => setErr(e instanceof Error ? e.message : "Ошибка загрузки трассировки"));
  }, [rfqId]);
  const row = rows?.find((r) => r.requirement_id === requirementId) ?? null;

  function Stage({ code, data }: { code: string; data: TraceStage | undefined }) {
    const confirmed = data?.confirmed === true;
    return (
      <div className={cn("flex-1 rounded-lg border px-2.5 py-2 text-xs min-w-32",
        confirmed ? "border-emerald-200 bg-emerald-50" : "border-zinc-200 bg-zinc-50")}>
        <div className="font-medium">{STAGE_LABELS[code] ?? code}</div>
        {confirmed ? (
          <div className="mt-0.5 text-zinc-600">
            {[data?.number, data?.status, data?.quantity != null ? `кол-во ${fmtNum(data.quantity)}` : null]
              .filter(Boolean).join(" · ")}
          </div>
        ) : (
          <div className="mt-0.5 text-zinc-400" title={data?.detail || "Подтверждённая связь отсутствует"}>
            не подтверждено
          </div>
        )}
      </div>
    );
  }

  return (
    <Dialog open onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Сквозная трассировка требования</DialogTitle>
          <DialogDescription>
            Только доказанные связи (requirement_id / source_requirement_id / specification_item_id).
            Отсутствующее звено — честное «не подтверждено», без эвристик. Наличие заказа не считается исполнением.
          </DialogDescription>
        </DialogHeader>
        {!rows && !err && <Skeleton className="h-40" />}
        {err && <ErrorText message={err} />}
        {rows && !row && <p className="text-sm text-zinc-500">Требование не найдено в трассировке.</p>}
        {row && (
          <div className="space-y-3">
            <div className="rounded-lg border px-3 py-2 text-sm">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{row.name}</span>
                <Badge variant="outline" className={toneBadge(row.status)}>
                  {REQUIREMENT_STATUS_LABELS[row.status] ?? row.status}
                </Badge>
                {row.requirement_class && (
                  <Badge variant="outline" className={REQUIREMENT_CLASS_TONE[row.requirement_class] ?? ""}>
                    {REQUIREMENT_CLASS_LABELS[row.requirement_class] ?? row.requirement_class}
                  </Badge>
                )}
              </div>
              {row.source.fragment && (
                <div className="mt-1 text-xs text-zinc-500">
                  Источник: {row.source.page ? `стр. ${row.source.page}, ` : ""}«{row.source.fragment}»
                </div>
              )}
              {row.open_clarifications.length > 0 && (
                <div className="mt-1 text-xs text-amber-700">Открытых уточнений: {row.open_clarifications.length}</div>
              )}
            </div>

            <div className="text-xs font-semibold text-zinc-500">Коммерческий цикл</div>
            <div className="space-y-1.5 text-xs">
              <div>
                <span className="text-zinc-400">КП:</span>{" "}
                {row.quote_items.length > 0
                  ? row.quote_items.map((q, i) => (
                    <span key={i} className="mr-2 rounded border border-emerald-200 bg-emerald-50 px-1.5 py-0.5">
                      {q.quote_number} v{q.version_number} · {fmtNum(q.quantity)}
                    </span>))
                  : <span className="text-zinc-400">нет связанных позиций КП</span>}
              </div>
              <div>
                <span className="text-zinc-400">Договор:</span>{" "}
                {row.contracts.length > 0
                  ? row.contracts.map((c) => (
                    <span key={c.id} className="mr-2 rounded border border-emerald-200 bg-emerald-50 px-1.5 py-0.5">{c.number} · {c.status}</span>))
                  : <span className="text-zinc-400">не подтверждено</span>}
              </div>
              <div>
                <span className="text-zinc-400">Проект:</span>{" "}
                {row.projects.length > 0
                  ? row.projects.map((p) => (
                    <span key={p.id} className="mr-2 rounded border border-emerald-200 bg-emerald-50 px-1.5 py-0.5">
                      {p.number} · {p.status}
                      {p.acts_note && <span title={p.acts_note} className="ml-1 text-zinc-400">· акты: {p.acts_count} (уровень проекта)</span>}
                    </span>))
                  : <span className="text-zinc-400">не подтверждено</span>}
              </div>
              <div>
                <span className="text-zinc-400">Спецификация:</span>{" "}
                {row.specification_items.length > 0
                  ? row.specification_items.map((s) => (
                    <span key={s.item_id} className="mr-2 rounded border border-emerald-200 bg-emerald-50 px-1.5 py-0.5">
                      v{s.version_number} ({s.version_status}) · {s.name} · {fmtNum(s.quantity)}
                    </span>))
                  : <span className="text-zinc-400">не подтверждено</span>}
              </div>
            </div>

            <div className="text-xs font-semibold text-zinc-500">Исполнение</div>
            <div className="flex flex-wrap gap-2">
              {Object.entries(row.execution.stages).map(([code, st]) => (
                <Stage key={code} code={code} data={st} />
              ))}
            </div>
            <div className="rounded-lg border border-zinc-200 bg-zinc-50 px-3 py-2 text-xs text-zinc-600">
              Заказано {fmtNum(row.execution.ordered_quantity)} · доставлено {fmtNum(row.execution.delivered_quantity)} ·
              принято {fmtNum(row.execution.accepted_quantity)} · смонтировано {fmtNum(row.execution.installed_quantity)}.
              {row.execution.ordered_quantity > 0 && !row.execution.delivery_confirmed &&
                " Поставка/приёмка пока не подтверждены — наличие заказа не считается исполнением."}
            </div>
          </div>
        )}
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>Закрыть</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/* ---------- Покрытие требований версией КП (ТЗ §4, §6) ---------- */

function CoveragePanel({ versionId }: { versionId: string }) {
  const [rep, setRep] = useState<CoverageReport | null>(null);
  useEffect(() => {
    let alive = true;
    api<CoverageReport>(`/quote-versions/${versionId}/coverage`)
      .then((r) => { if (alive) setRep(r); })
      .catch(() => { /* coverage недоступен (КП без RFQ-прав) — панель просто не показывается */ });
    return () => { alive = false; };
  }, [versionId]);
  if (!rep) return null;
  const s = rep.summary;
  const hasRequirements = rep.requirements_total > 0;
  if (!hasRequirements) return null;
  return (
    <div className={cn("rounded-lg border px-3 py-2 text-xs",
      s.mandatory_uncovered > 0 ? "border-amber-300 bg-amber-50" : "border-zinc-200 bg-zinc-50")}>
      <div className="flex flex-wrap items-center gap-2">
        <ListChecks className="h-3.5 w-3.5 text-zinc-500" />
        <span className="font-semibold">
          Покрытие требований (RFQ {rep.rfq_number ?? "—"}):
        </span>
        <span>
          всего {rep.requirements_total}, покрыто {rep.covered_total};
          {" "}обязательных {s.mandatory_total}, покрыто {s.mandatory_covered}
          {s.mandatory_uncovered > 0 && <span className="font-semibold text-amber-700">, НЕ покрыто {s.mandatory_uncovered}</span>}
          {s.mandatory_pending_clarification > 0 && `, ждёт уточнения ${s.mandatory_pending_clarification}`}
        </span>
      </div>
      {s.uncovered_mandatory.length > 0 && (
        <ul className="mt-1.5 space-y-0.5 text-amber-800">
          {s.uncovered_mandatory.slice(0, 3).map((u) => (
            <li key={u.requirement_id}>
              «{u.name}» — {COVERAGE_LABELS[u.coverage] ?? u.coverage}: {u.explanation}
            </li>
          ))}
          {s.uncovered_mandatory.length > 3 && <li>…и ещё {s.uncovered_mandatory.length - 3}</li>}
        </ul>
      )}
      {s.mandatory_uncovered > 0 && (
        <p className="mt-1 text-[11px] text-amber-700">
          Непокрытые обязательные требования видны в pre-send чеклисте; блокирует ли это отправку — определяет режим политики готовности (панель «Готовность к отправке» ниже).
        </p>
      )}
    </div>
  );
}

/* ---------- История извлечений: журнал сопоставления (HARDENING II §3) ---------- */

function ExtractLinksDialog({ rfqId, canReview, onClose, onChanged }: {
  rfqId: string; canReview: boolean; onClose: () => void; onChanged: () => void;
}) {
  const { toast } = useToast();
  const [links, setLinks] = useState<ExtractLinkRow[] | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [onlyPending, setOnlyPending] = useState(false);

  const load = useCallback(() => {
    api<ExtractLinkRow[]>(`/rfqs/${rfqId}/extract-links`)
      .then((r) => setLinks(r))
      .catch(() => setLinks([]));
  }, [rfqId]);
  useEffect(() => { load(); }, [load]);

  async function review(id: string, action: "CONFIRM" | "REJECT") {
    setBusyId(id);
    try {
      const res = await api<{ id: string; status: string; moved: string[] }>(
        `/rfqs/extract-links/${id}/review`,
        { method: "POST", body: { action, note: action === "CONFIRM"
            ? "Связь подтверждена менеджером: уточнения и классификация перенесены на новое требование"
            : "Связь отклонена менеджером" } });
      toast({
        title: `Связь: ${EXTRACT_STATUS_LABELS[res.status] ?? res.status}`,
        description: res.moved.length
          ? `Перенесено: ${res.moved.join(", ")}`
          : (action === "REJECT" ? "Списание отклонено — прежнее требование при необходимости восстановлено" : "Переносить было нечего"),
      });
      load();
      onChanged();
    } catch (e) {
      toast({ title: "Не удалось обработать связь", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally {
      setBusyId(null);
    }
  }

  const rows = (links ?? []).filter((l) => (onlyPending ? l.status === "NEEDS_REVIEW" : true));
  const pendingCount = (links ?? []).filter((l) => l.status === "NEEDS_REVIEW").length;

  return (
    <Dialog open onOpenChange={(o) => { if (!busyId && !o) onClose(); }}>
      <DialogContent className="max-h-[88vh] overflow-y-auto sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>История извлечений — сопоставление требований</DialogTitle>
          <DialogDescription>
            Каждая попытка сопоставления прежних и новых требований при (повторном) извлечении:
            основание и результат. Связи по названию не подтверждаются автоматически — они ждут проверки.
          </DialogDescription>
        </DialogHeader>
        {links === null ? <Skeleton className="h-40" /> : links.length === 0 ? (
          <p className="text-sm text-zinc-500">Извлечений ещё не было — журнал появится после первого извлечения требований из документа.</p>
        ) : (
          <div className="space-y-3">
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={onlyPending} onChange={(e) => setOnlyPending(e.target.checked)}
                     className="h-4 w-4 accent-zinc-900" aria-label="Только требующие проверки" />
              Только требующие проверки{pendingCount > 0 ? ` (${pendingCount})` : ""}
            </label>
            <div className="max-h-[52vh] space-y-2 overflow-y-auto pr-1">
              {rows.map((l) => (
                <div key={l.id} className={cn("rounded-lg border p-3 text-sm",
                  l.status === "NEEDS_REVIEW" ? "border-orange-300 bg-orange-50/60" : "")}>
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge variant="outline" className={cn("text-[10px]",
                      l.status === "NEEDS_REVIEW" ? "border-orange-300 bg-orange-50 text-orange-700"
                      : l.status === "CONFIRMED" ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                      : l.status === "REJECTED" ? "border-zinc-200 bg-zinc-100 text-zinc-600"
                      : "border-zinc-200 bg-zinc-50 text-zinc-600")}>
                      {EXTRACT_STATUS_LABELS[l.status] ?? l.status}
                    </Badge>
                    <span className="text-xs text-zinc-500">{fmtDate(l.created_at)}</span>
                  </div>
                  <div className="mt-1.5 text-sm">
                    {l.old_requirement && l.new_requirement && l.old_requirement_id !== l.new_requirement_id ? (
                      <>«{l.old_requirement.name}» <ArrowRight className="mx-1 inline h-3.5 w-3.5 text-zinc-400" /> «{l.new_requirement.name}»</>
                    ) : l.new_requirement && !l.old_requirement ? (
                      <>создано: «{l.new_requirement.name}»</>
                    ) : l.old_requirement ? (
                      <>«{l.old_requirement.name}» ({EXTRACT_DECISION_LABELS[l.decision] ?? l.decision})</>
                    ) : "—"}
                  </div>
                  <div className="mt-1 text-xs text-zinc-500">
                    Основание: {EXTRACT_BASIS_LABELS[l.basis] ?? l.basis} · результат: {EXTRACT_DECISION_LABELS[l.decision] ?? l.decision}
                  </div>
                  {l.detail?.changes != null && Object.keys(l.detail.changes as Record<string, unknown>).length > 0 && (
                    <details className="mt-1.5">
                      <summary className="cursor-pointer text-xs text-zinc-500 hover:text-zinc-700">Что изменилось при переиспользовании</summary>
                      <pre className="mt-1 overflow-x-auto rounded bg-zinc-50 p-2 text-[11px] text-zinc-600">
                        {JSON.stringify(l.detail.changes, null, 1)}
                      </pre>
                    </details>
                  )}
                  {l.reviewed_at && (
                    <div className="mt-1 text-xs text-zinc-400">Проверено человеком: {fmtDate(l.reviewed_at)}</div>
                  )}
                  {l.status === "NEEDS_REVIEW" && (
                    <div className="mt-2 flex flex-wrap gap-2">
                      <Button size="sm" variant="outline" disabled={!canReview || busyId === l.id}
                              onClick={() => void review(l.id, "CONFIRM")}
                              title={canReview ? "Подтвердить связь: открытые уточнения и классификация переедут на новое требование (с аудитом)" : "Нет права requirement.update"}>
                        <Check className="mr-1 h-3.5 w-3.5" /> Подтвердить связь
                      </Button>
                      {l.decision === "SUPERSEDED_NO_COUNTERPART" ? (
                        <Button size="sm" variant="outline" disabled={!canReview || busyId === l.id}
                                onClick={() => void review(l.id, "REJECT")}
                                title={canReview ? "Отклонить списание — требование вернётся в работу" : "Нет права requirement.update"}>
                          <RefreshCw className="mr-1 h-3.5 w-3.5" /> Вернуть в работу
                        </Button>
                      ) : (
                        <Button size="sm" variant="outline" disabled={!canReview || busyId === l.id}
                                onClick={() => void review(l.id, "REJECT")}
                                title={canReview ? "Отклонить связь: требования останутся отдельными" : "Нет права requirement.update"}>
                          <XCircle className="mr-1 h-3.5 w-3.5" /> Отклонить связь
                        </Button>
                      )}
                      {!canReview && <span className="self-center text-xs text-zinc-400">проверка требует права requirement.update</span>}
                    </div>
                  )}
                </div>
              ))}
              {rows.length === 0 && <p className="text-sm text-zinc-500">Связей, требующих проверки, нет.</p>}
            </div>
          </div>
        )}
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>Закрыть</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/* ---------- Готовность КП к отправке: политика + замечания (HARDENING II §5) ---------- */

function ReadinessPanel({ quoteId }: { quoteId: string }) {
  const [rep, setRep] = useState<ReadinessReport | null>(null);
  useEffect(() => {
    let alive = true;
    api<ReadinessReport>(`/quotes/${quoteId}/send-readiness`)
      .then((r) => { if (alive) setRep(r); })
      .catch(() => { /* панель не критична: нет прав quote.read на вложенные объекты */ });
    return () => { alive = false; };
  }, [quoteId]);
  if (!rep) return null;
  const s = rep.summary;
  const activeRemarks = rep.remarks.filter((r) => r.count > 0);
  return (
    <div className={cn("rounded-lg border px-3 py-2 text-xs",
      rep.would_block ? "border-red-300 bg-red-50"
      : rep.override ? "border-orange-300 bg-orange-50"
      : activeRemarks.some((r) => r.severity === "warning") ? "border-amber-300 bg-amber-50"
      : "border-zinc-200 bg-zinc-50")}>
      <div className="flex flex-wrap items-center gap-2">
        <ShieldAlert className="h-3.5 w-3.5 text-zinc-500" />
        <span className="font-semibold">Готовность к отправке:</span>
        <Badge variant="outline" className={cn("text-[10px]", READINESS_MODE_TONE[rep.mode] ?? "")}>
          режим политики: {rep.mode}{rep.policy.source === "default" ? " (по умолчанию)" : ""}
        </Badge>
        <span>
          обязательных {s.mandatory_total}, покрыто {s.mandatory_covered}
          {s.mandatory_uncovered > 0 && <span className="font-semibold text-amber-700">, НЕ покрыто {s.mandatory_uncovered}</span>}
          {s.mandatory_pending_clarification > 0 && `, ждёт уточнения ${s.mandatory_pending_clarification}`}
        </span>
      </div>
      {rep.would_block && (
        <p className="mt-1 text-[11px] font-medium text-red-700">
          Отправка заблокирована политикой: {rep.blocking_conditions.map((c) => READINESS_REMARK_LABELS[c] ?? c).join(", ")}. Устраните замечания или оформите контролируемое исключение (POST /quotes/&#123;id&#125;/readiness-override, право margin.override, причина + аудит).
        </p>
      )}
      {rep.override && !rep.would_block && (
        <p className="mt-1 text-[11px] text-orange-700">
          Действует контролируемое исключение (версия {rep.override.entity_version_number ?? "—"}): причина — {rep.override.reason}. Нарушение сохранено в журнале (override_records).
        </p>
      )}
      {activeRemarks.length > 0 && (
        <ul className="mt-1 space-y-0.5 text-zinc-600">
          {activeRemarks.slice(0, 5).map((r) => (
            <li key={r.code} title={`Источник: ${r.source}; основание: ${r.basis}`}>
              {r.severity === "warning" ? "⚠" : "·"} {READINESS_REMARK_LABELS[r.code] ?? r.code}: {r.count}
              <span className="text-zinc-400"> — {r.title.toLowerCase()}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/* ---------- КП из требований ---------- */

function QuoteFromRequirementsDialog({ rfq, requirements, onClose }: {
  rfq: RfqRow; requirements: RequirementRow[]; onClose: () => void;
}) {
  const { toast } = useToast();
  const [title, setTitle] = useState(`${rfq.number} — КП`);
  const [markup, setMarkup] = useState("25");
  const [selected, setSelected] = useState<Record<string, boolean>>(
    Object.fromEntries(requirements.map((r) => [r.id, true]))
  );
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [created, setCreated] = useState<{ total: number; margin_percent: number; guard: { status: string; message: string }; quoteId: string } | null>(null);

  const m = numOrNull(markup) ?? 0;
  const chosen = requirements.filter((r) => selected[r.id] && r.matched_equipment);
  const linesTotal = chosen.reduce((s, r) => {
    const qty = Number(r.quantity ?? 1);
    return s + qty * Number(r.matched_equipment!.default_price) * (1 + m / 100);
  }, 0);

  async function submit() {
    if (!title.trim()) { setErr("Укажите название КП"); return; }
    if (chosen.length === 0) { setErr("Отметьте хотя бы одну позицию с подобранным оборудованием"); return; }
    setBusy(true);
    setErr(null);
    try {
      const number = await nextNumber("quotes", "KP");
      const body: Record<string, unknown> = { number, title: title.trim(), rfq_id: rfq.id, status: "DRAFT" };
      if (rfq.client_id) body.client_id = rfq.client_id;
      const quote = await api<{ id: string }>("/quotes", { method: "POST", body });
      const items = chosen.map((r) => ({
        requirement_id: r.id,
        equipment_id: r.matched_equipment!.id,
        description: r.matched_equipment!.name,
        quantity: Number(r.quantity ?? 1),
        unit: r.unit || "шт",
        cost_price: Number(r.matched_equipment!.default_price),
        markup_percent: m,
        discount: 0,
      }));
      const version = await api<{ version_id: string; version_number: number; total: number; margin_percent: number }>(
        `/quotes/${quote.id}/versions`, { method: "POST", body: { items, change_note: "Создано из требований RFQ" } });
      const guard = await api<{ status: string; message: string }>(`/quote-versions/${version.version_id}/margin-check`, { method: "POST" });
      setCreated({ total: Number(version.total), margin_percent: Number(version.margin_percent), guard, quoteId: quote.id });
      toast({ title: `КП ${number} создано`, description: `Версия ${version.version_number} · сумма ${fmtMoney(version.total)} · маржа ${fmtPercent(version.margin_percent)}` });
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Не удалось создать КП");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(o) => { if (!busy && !created) onClose(); }}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>КП из требований {rfq.number}</DialogTitle>
          <DialogDescription>Позиции — требования с подобранным оборудованием. Расчёт считает backend (ТЗ 5.18), Margin Guard проверит маржу.</DialogDescription>
        </DialogHeader>
        {created ? (
          <div className="space-y-3">
            <div className="flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 p-4 text-emerald-800">
              <CheckCircle2 className="h-5 w-5" />
              <div>
                <div className="font-semibold">КП создано и рассчитано</div>
                <div className="text-sm">Сумма: {fmtMoney(created.total)} · маржа: {fmtPercent(created.margin_percent)}</div>
              </div>
            </div>
            <div className={cn("rounded-lg border p-3 text-sm",
              created.guard.status === "OK" ? "border-emerald-200 bg-emerald-50 text-emerald-800" :
              created.guard.status === "WARNING" ? "border-amber-200 bg-amber-50 text-amber-800" :
              "border-red-200 bg-red-50 text-red-800")}>
              <span className="font-semibold">Margin Guard ({created.guard.status}):</span> {created.guard.message}
            </div>
            <DialogFooter>
              <Button onClick={onClose}>Готово</Button>
            </DialogFooter>
          </div>
        ) : (
          <>
            <div className="space-y-3">
              <div className="space-y-1.5">
                <Label className="text-sm">Название КП <span className="text-red-500">*</span></Label>
                <Input value={title} onChange={(e) => setTitle(e.target.value)} />
              </div>
              <div className="space-y-1.5 sm:w-44">
                <Label className="text-sm">Наценка, %</Label>
                <Input type="number" min="0" step="any" value={markup} onChange={(e) => setMarkup(e.target.value)} />
              </div>
              <div className="max-h-64 space-y-2 overflow-y-auto pr-1">
                {requirements.map((r) => (
                  <div key={r.id} className="flex items-start gap-3 rounded-lg border p-3">
                    <input type="checkbox" className="mt-1" checked={!!selected[r.id]} aria-label={`Включить ${r.name}`}
                           onChange={(e) => setSelected((s) => ({ ...s, [r.id]: e.target.checked }))} />
                    <div className="min-w-0 flex-1 text-sm">
                      <div className="font-medium">{r.name}</div>
                      <div className="text-xs text-zinc-500">
                        {fmtNum(r.quantity)} {r.unit} · {r.matched_equipment!.name} · закупка {fmtMoney(r.matched_equipment!.default_price)}
                      </div>
                    </div>
                    <div className="whitespace-nowrap text-sm font-medium">
                      {fmtMoney(Number(r.quantity ?? 1) * Number(r.matched_equipment!.default_price) * (1 + m / 100))}
                    </div>
                  </div>
                ))}
              </div>
              <div className="flex items-center justify-between rounded-lg bg-zinc-50 px-3 py-2 text-sm">
                <span>Позиций: {chosen.length} из {requirements.length}</span>
                <span className="font-semibold">Итого: {fmtMoney(linesTotal)}</span>
              </div>
              <ErrorText message={err} />
            </div>
            <DialogFooter className="gap-2">
              <Button variant="outline" onClick={onClose} disabled={busy}>Отмена</Button>
              <Button onClick={submit} disabled={busy}>
                {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Создать КП
              </Button>
            </DialogFooter>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}

/* ---------- Вопрос клиенту (Clarification, ТЗ 10.23) ---------- */

function ClarificationForm({ rfqId, onCreated }: { rfqId: string; onCreated: () => void }) {
  const { toast } = useToast();
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit() {
    const q = question.trim();
    if (!q) return;
    setBusy(true);
    try {
      await api(`/rfqs/${rfqId}/clarifications`, { method: "POST", body: { question: q, draft_text: q } });
      setQuestion("");
      toast({ title: "Вопрос добавлен", description: "Уточнение отправится клиенту после одобрения" });
      onCreated();
    } catch (e) {
      toast({ title: "Не удалось добавить вопрос", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mt-3 flex items-center gap-2 border-t pt-3">
      <Input placeholder="Вопрос клиенту по требованиям…" value={question}
             onChange={(e) => setQuestion(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") submit(); }} />
      <Button size="sm" variant="outline" onClick={submit} disabled={busy || !question.trim()}>
        {busy ? <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" /> : <Send className="mr-1 h-3.5 w-3.5" />}
        Добавить
      </Button>
    </div>
  );
}

/* ---------- Ответ клиента на уточнение (ANSWER, human-in-the-loop, C1-a…C1-d) ---------- */

/** Панель результата обработки ответа: статус, применённые поля (до→после),
 *  фактический статус повторного анализа (по Job — не выдан за выполненный),
 *  причина решения и затронутые КП. Данные — только backend, ничего не вычисляется здесь. */
export function AnswerOutcomeBlock({ outcome }: { outcome: AnswerOutcome }) {
  const covBefore = outcome.coverage_before ?? [];
  const covAfter = outcome.coverage_after ?? [];
  const covChanged = covBefore.some((b) => {
    const a = covAfter.find((x) => x.version_id === b.version_id);
    return a && a.coverage !== b.coverage;
  }) || covAfter.some((a) => {
    const b = covBefore.find((x) => x.version_id === a.version_id);
    return b && a.coverage !== b.coverage;
  });
  const matchBefore = outcome.matching_before ?? [];
  const matchAfter = outcome.matching_after ?? [];
  const topKey = (c: AnswerOutcomeCandidate | undefined) => c ? `${c.equipment_id}:${c.score}` : "";
  const matchChanged = topKey(matchBefore[0]) !== topKey(matchAfter[0]);
  return (
    <div className="mt-2 rounded-md border border-dashed bg-zinc-50/60 p-2">
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge variant="outline" className={cn("h-4.5 px-1.5 text-[10px]", OUTCOME_TONE[outcome.status] ?? "")}>
          {OUTCOME_LABELS[outcome.status] ?? outcome.status}
        </Badge>
        <Badge variant="outline" className="h-4.5 px-1.5 text-[10px] text-zinc-600">
          {REANALYSIS_LABELS[outcome.reanalysis_status ?? "NOT_SCHEDULED"] ?? outcome.reanalysis_status}
        </Badge>
      </div>
      {Object.keys(outcome.applied_fields ?? {}).length > 0 && (
        <div className="mt-1.5 text-[11px] text-zinc-700">
          <span className="font-medium">Изменения требования:</span>
          {" "}({Object.entries(outcome.applied_fields).map(([f, ch]) => (
            <span key={f} className="mr-1.5">
              {f}: <span className="text-zinc-500">{String(ch.from ?? "—")}</span> → <span className="font-medium">{String(ch.to ?? "—")}</span>;
            </span>
          ))}
        </div>
      )}
      {outcome.reason && <div className="mt-1 text-[11px] text-zinc-600">{outcome.reason}</div>}
      {(covChanged || matchChanged) && (
        <details className="mt-1">
          <summary className="cursor-pointer text-[11px] text-zinc-500 hover:text-zinc-700">
            Сравнение до/после{covChanged ? " · покрытие изменилось" : ""}{matchChanged ? " · подбор изменился" : ""}
          </summary>
          <div className="mt-1 space-y-1">
            {covBefore.length + covAfter.length > 0 && covChanged && covAfter.map((a) => {
              const b = covBefore.find((x) => x.version_id === a.version_id);
              if (b && b.coverage === a.coverage) return null;
              return (
                <div key={a.version_id} className="text-[11px] text-zinc-700">
                  Покрытие {a.quote_number ? `КП ${a.quote_number}` : ""} v{a.version_number}:{" "}
                  <span className="text-zinc-500">{COVERAGE_LABELS[b?.coverage ?? ""] ?? b?.coverage ?? "—"}</span>
                  {" "}→ <span className="font-medium">{COVERAGE_LABELS[a.coverage] ?? a.coverage}</span>
                </div>
              );
            })}
            {matchChanged && (
              <div className="text-[11px] text-zinc-700">
                Подбор (top-кандидат):{" "}
                <span className="text-zinc-500">{matchBefore[0]?.name ?? "нет"} ({matchBefore[0]?.score ?? "—"})</span>
                {" "}→ <span className="font-medium">{matchAfter[0]?.name ?? "нет"} ({matchAfter[0]?.score ?? "—"})</span>
              </div>
            )}
          </div>
        </details>
      )}
      {(outcome.affected_refs?.length ?? 0) > 0 && (
        <div className="mt-1 text-[11px] text-zinc-500">
          Затронуто: {outcome.affected_refs!.map((r) => `КП ${r.quote_number ?? ""} v${r.version_number ?? ""} (${r.linked_items} поз.)`).join(", ")}
        </div>
      )}
    </div>
  );
}

/** Диалог фиксации ответа: текст + доказательный источник (документ/внешняя ссылка)
 *  + структурированные значения (применение к требованию считает backend). */
function ClarificationAnswerDialog({ clarification, rfqId, busy, onClose, onSubmit }: {
  clarification: ClarificationRow; rfqId: string; busy: boolean; onClose: () => void;
  onSubmit: (text: string, payload: Record<string, unknown>) => void;
}) {
  const [text, setText] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [docs, setDocs] = useState<RfqDocRow[]>([]);
  const [docId, setDocId] = useState<string>("none");
  const [sourceRef, setSourceRef] = useState("");
  const [fields, setFields] = useState<Record<string, string>>({});
  useEffect(() => {
    // документы ЭТОГО RFQ — кандидаты в доказательный источник ответа (C1-a);
    // недоступность списка не блокирует фиксацию ответа (честный MANUAL)
    let alive = true;
    (async () => {
      for (const et of ["RFQ", "rfq"]) {
        try {
          const r = await apiList<RfqDocRow>(`/documents?entity_type=${et}&entity_id=${rfqId}&page_size=50`);
          if (r.rows.length > 0) { if (alive) setDocs(r.rows); return; }
        } catch { /* пробуем второй вариант написания entity_type */ }
      }
    })();
    return () => { alive = false; };
  }, [rfqId]);

  const fieldValues = Object.fromEntries(
    Object.entries(fields)
      .filter(([, v]) => v !== "" && v != null)
      .map(([k, v]) => [k, ANSWER_FIELD_LABELS.find((f) => f.key === k)?.type === "number" ? Number(v) : v]));
  const canSubmit = !!text.trim();

  return (
    <Dialog open onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Ответ на уточнение</DialogTitle>
          <DialogDescription>
            Зафиксируйте ответ клиента с доказательным источником (ТЗ §7). Структурированные значения
            применяет backend по детерминированной политике — конфликт/запоздалый ответ будет виден честно.
          </DialogDescription>
        </DialogHeader>
        <form className="space-y-3" onSubmit={(e) => {
          e.preventDefault();
          if (!text.trim()) { setErr("Введите текст ответа"); return; }
          setErr(null);
          onSubmit(text.trim(), {
            source_document_id: docId !== "none" ? docId : undefined,
            source_ref: sourceRef.trim() || undefined,
            fields: clarification.requirement_id && Object.keys(fieldValues).length > 0 ? fieldValues : undefined,
            dedup_key: (globalThis.crypto?.randomUUID?.() ?? `ans-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`),
          });
        }}>
          <div className="rounded-lg border bg-zinc-50 px-3 py-2 text-sm">{clarification.question}</div>
          <div className="space-y-1.5">
            <Label htmlFor="clar-answer">Ответ клиента</Label>
            <Textarea id="clar-answer" rows={3} value={text} onChange={(e) => setText(e.target.value)}
                      placeholder="Например: поставку подтвердили — срок до 20.11" aria-label="Ответ клиента" />
            <ErrorText message={err} />
          </div>
          <div className="space-y-1.5 rounded-lg border p-3">
            <div className="text-xs font-semibold text-zinc-700">Доказательный источник (ТЗ §7)</div>
            <div className="grid gap-2 sm:grid-cols-2">
              <div className="space-y-1">
                <Label className="text-xs" htmlFor="clar-doc">Документ-источник</Label>
                <Select value={docId} onValueChange={setDocId}>
                  <SelectTrigger id="clar-doc" aria-label="Документ-источник"><SelectValue placeholder="не указан" /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="none">не указан (ручная фиксация)</SelectItem>
                    {docs.map((d) => <SelectItem key={d.id} value={d.id}>{d.name}</SelectItem>)}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1">
                <Label className="text-xs" htmlFor="clar-ref">Ссылка/идентификатор (письмо, сообщение)</Label>
                <Input id="clar-ref" value={sourceRef} onChange={(e) => setSourceRef(e.target.value)}
                       placeholder="например: email от 21.10, msg#412" />
              </div>
            </div>
            <p className="text-[11px] text-zinc-500">
              Без источника ответ сохранится как ручная фиксация — без выдуманного подтверждения.
            </p>
          </div>
          {clarification.requirement_id && (
            <div className="space-y-1.5 rounded-lg border p-3">
              <div className="text-xs font-semibold text-zinc-700">
                Значения из ответа — применить к требованию «{clarification.requirement_name ?? clarification.requirement_id}»
              </div>
              <div className="grid gap-2 sm:grid-cols-2">
                {ANSWER_FIELD_LABELS.map((f) => (
                  <div key={f.key} className="space-y-1">
                    <Label className="text-xs" htmlFor={`clar-f-${f.key}`}>{f.label}</Label>
                    <Input id={`clar-f-${f.key}`} type={f.type === "number" ? "number" : f.type === "date" ? "date" : "text"}
                           step="any" min={f.type === "number" ? 0 : undefined}
                           value={fields[f.key] ?? ""} placeholder={f.placeholder}
                           onChange={(e) => setFields((prev) => ({ ...prev, [f.key]: e.target.value }))} />
                  </div>
                ))}
              </div>
              <p className="text-[11px] text-zinc-500">
                Пустые поля не изменяются. Если требование уже подтверждено (APPROVED) или значения изменились позже —
                backend зафиксирует конфликт/запоздалый ответ, не применяя молча.
              </p>
            </div>
          )}
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy || !canSubmit}>
              {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Сохранить ответ
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/* ================= КП ================= */

interface DraftItem {
  description: string; quantity: string; unit: string; cost_price: string; markup_percent: string; discount: string;
  /** Связь с требованием сохраняется при создании новой версии (ТЗ §6: иначе связь теряется молча). */
  requirement_id?: string | null; equipment_id?: string | null;
}

function emptyDraftItem(): DraftItem {
  return { description: "", quantity: "1", unit: "шт", cost_price: "0", markup_percent: "25", discount: "0" };
}

/** Диалог отправки КП клиенту: подключён SMTP-ящик — реальная отправка с DOCX-вложением, иначе честный черновик + скачивание DOCX. */
function SendQuoteDialog({ quote, open, onOpenChange, onSent }: {
  quote: QuoteRow;
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onSent: () => void;
}) {
  const { toast } = useToast();
  const [recipient, setRecipient] = useState("");
  const [message, setMessage] = useState("");
  const [withDoc, setWithDoc] = useState(true);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [hasMailbox, setHasMailbox] = useState(false);
  const [checklist, setChecklist] = useState<SendChecklist | null>(null);

  // Pre-send Checklist (P0-3): живая оценка ворот отправки — считает backend, UI только отображает.
  // Перезапрашиваем при вводе email: блокер «получатель не определён» снимается живо
  // (debounce 300 мс, backend — единый источник истины)
  useEffect(() => {
    if (!open) return;
    setChecklist(null);
    const timer = setTimeout(() => {
      const q = recipient.trim() ? `?recipient=${encodeURIComponent(recipient.trim())}` : "";
      api<SendChecklist>(`/quotes/${quote.id}/send-checklist${q}`)
        .then(setChecklist)
        .catch(() => setChecklist(null));
    }, 300);
    return () => clearTimeout(timer);
  }, [open, quote.id, recipient]);
  const hasBlockers = !!checklist && checklist.items.some((i) => i.status === "FAIL" && i.blocker);

  const defaultLetter = `Добрый день!\n\nНаправляем коммерческое предложение ${quote.number}${quote.title ? ` «${quote.title}»` : ""}.\nИтоговая стоимость: ${fmtMoney(quote.total)}${quote.valid_until ? `. Предложение действительно до ${fmtDate(quote.valid_until)}` : ""}.\n\nБудем рады ответить на ваши вопросы.`;

  useEffect(() => {
    if (open) {
      setRecipient("");
      setMessage(defaultLetter);
      setWithDoc(true);
      setErr(null);
    }
  }, [open, quote.id, defaultLetter]);

  // Подключён ли почтовый ящик (SMTP) — письмо уйдёт реально, а не черновиком
  useEffect(() => {
    if (!open) return;
    apiList<{ id: string; provider: string; health: string }>("/integrations?page_size=100")
      .then((r) => setHasMailbox(r.rows.some((i) => i.provider === "mailbox" && i.health === "CONNECTED")))
      .catch(() => setHasMailbox(false));
  }, [open]);

  async function submit() {
    if (hasMailbox && !recipient.trim()) {
      setErr("Укажите email клиента — почтовый ящик подключён, письмо уйдёт напрямую из системы");
      return;
    }
    setBusy(true);
    setErr(null);
    try {
      const res = await api<{ email_id: string; quote_status: string; transitioned: boolean; delivery: string }>(`/quotes/${quote.id}/send`, {
        method: "POST",
        body: { recipient: recipient.trim() || null, message: message.trim() || null },
      });
      if (withDoc) {
        await apiDownload(`/quotes/${quote.id}/export`, `${quote.number}.docx`);
      }
      const viaSmtp = res.delivery === "SMTP";
      toast({
        title: viaSmtp ? "КП отправлено клиенту" : (res.transitioned ? "КП отправлено — статус «Отправлено»" : "Письмо подготовлено"),
        description: viaSmtp
          ? `Письмо с DOCX-вложением отправлено через подключённый почтовый ящик на ${recipient.trim()}.`
          : "SMTP-ящик не подключён: письмо сохранено черновиком, DOCX скачан — приложите его и отправьте с корпоративной почты. Подключить: Настройки → Интеграции → «Почтовый ящик (SMTP)».",
      });
      onOpenChange(false);
      onSent();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Не удалось подготовить отправку");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!busy) onOpenChange(o); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Отправить КП клиенту — {quote.number}</DialogTitle>
          <DialogDescription>
            {hasMailbox
              ? "Почтовый ящик подключён: письмо с DOCX-вложением будет отправлено клиенту напрямую из системы. КП в статусе «Согласовано» переведётся в «Отправлено»."
              : "Письмо сохраняется в системе как исходящий черновик, DOCX скачивается для приложения. Статус КП «Согласовано» автоматически переводится в «Отправлено»."}
          </DialogDescription>
        </DialogHeader>
        <SendChecklistCard checklist={checklist} />
        <form onSubmit={(e) => { e.preventDefault(); void submit(); }} className="space-y-4">
          <div className="space-y-1.5">
            <Label htmlFor={`send-to-${quote.id}`}>Email клиента (необязательно)</Label>
            <Input id={`send-to-${quote.id}`} type="email" value={recipient}
                   onChange={(e) => setRecipient(e.target.value)} placeholder="zakupka@client.ru" />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor={`send-msg-${quote.id}`}>Текст письма</Label>
            <Textarea id={`send-msg-${quote.id}`} rows={7} value={message}
                      onChange={(e) => setMessage(e.target.value)} />
          </div>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={withDoc} onChange={(e) => setWithDoc(e.target.checked)}
                   className="h-4 w-4 accent-zinc-900" aria-label="Скачивать DOCX" />
            Скачать КП (DOCX) для приложения к письму
          </label>
          <ErrorText message={err} />
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy || hasBlockers}
                    title={hasBlockers ? "Чеклист отправки содержит блокеры — устраните их, затем повторите" : undefined}>
              {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              <Send className="mr-2 h-4 w-4" /> {hasMailbox ? "Отправить клиенту" : "Подготовить отправку"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/* ---------- Сравнение версий КП (diff, ТЗ 19 ч.2) ---------- */

interface QuoteDiffResult {
  items_added: number;
  items_removed: number;
  price_changes: { description: string; field: string; old: number; new: number }[];
  margin_delta_percent: number;
  total_delta: number;
}

/** Подписанное значение: "+1 234 ₽" / "-1 234 ₽". */
function signedMoney(n: number): string {
  return n > 0 ? `+${fmtMoney(n)}` : fmtMoney(n);
}
function signedPercent(n: number): string {
  return n > 0 ? `+${fmtPercent(n)}` : fmtPercent(n);
}

/** Диалог «Сравнить с предыдущей»: две последние версии КП — добавленные позиции, изменения цен, дельта маржи. */
function QuoteDiffDialog({ quote, versions, onClose }: {
  quote: QuoteRow; versions: QuoteVersion[]; onClose: () => void;
}) {
  const [diff, setDiff] = useState<QuoteDiffResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const toVersion = versions[versions.length - 1];
  const fromVersion = versions[versions.length - 2];

  useEffect(() => {
    let alive = true;
    api<QuoteDiffResult>(
      `/quotes/${quote.id}/diff?from_version=${fromVersion.version_number}&to_version=${toVersion.version_number}`,
    )
      .then((d) => { if (alive) setDiff(d); })
      .catch((e) => { if (alive) setErr(e instanceof Error ? e.message : "Не удалось загрузить сравнение"); });
    return () => { alive = false; };
  }, [quote.id, fromVersion.version_number, toVersion.version_number]);

  const marginDelta = diff ? Number(diff.margin_delta_percent ?? 0) : 0;

  return (
    <Dialog open onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <GitCompare className="h-4 w-4" /> Сравнение версий КП
          </DialogTitle>
          <DialogDescription>
            {quote.number} · версия {fromVersion.version_number} → версия {toVersion.version_number}
            {diff && (
              <> · дельта маржи{" "}
                <span className={cn("font-semibold", marginDelta >= 0 ? "text-emerald-600" : "text-red-600")}>
                  {signedPercent(marginDelta)}
                </span>{" "}
                · дельта суммы {signedMoney(Number(diff.total_delta ?? 0))}
              </>
            )}
          </DialogDescription>
        </DialogHeader>
        {err && <ErrorText message={err} />}
        {!diff && !err && (
          <div className="flex items-center gap-2 py-6 text-sm text-zinc-400">
            <Loader2 className="h-4 w-4 animate-spin" /> Загрузка сравнения…
          </div>
        )}
        {diff && (
          <div className="space-y-4">
            <div className="grid grid-cols-3 gap-3">
              <div className="rounded-lg border p-3">
                <div className="text-xs text-zinc-500">Добавлено позиций</div>
                <div className="text-lg font-semibold">{diff.items_added}</div>
              </div>
              <div className="rounded-lg border p-3">
                <div className="text-xs text-zinc-500">Удалено позиций</div>
                <div className="text-lg font-semibold">{diff.items_removed}</div>
              </div>
              <div className="rounded-lg border p-3">
                <div className="text-xs text-zinc-500">Изменений цен</div>
                <div className="text-lg font-semibold">{diff.price_changes.length}</div>
              </div>
            </div>
            {diff.price_changes.length === 0 ? (
              <p className="rounded-lg border border-dashed p-4 text-center text-sm text-zinc-400">Изменений цен нет</p>
            ) : (
              <div className="max-h-72 overflow-y-auto rounded-lg border">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Позиция</TableHead>
                      <TableHead className="text-right">Было</TableHead>
                      <TableHead className="text-right">Стало</TableHead>
                      <TableHead className="text-right">Изменение</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {diff.price_changes.map((ch, i) => {
                      const delta = Number(ch.new ?? 0) - Number(ch.old ?? 0);
                      return (
                        <TableRow key={`${ch.description}-${i}`}>
                          <TableCell>{ch.description}</TableCell>
                          <TableCell className="text-right text-zinc-500">{fmtMoney(ch.old)}</TableCell>
                          <TableCell className="text-right">{fmtMoney(ch.new)}</TableCell>
                          <TableCell className={cn("text-right font-medium", delta > 0 ? "text-red-600" : delta < 0 ? "text-emerald-600" : "")}>
                            {signedMoney(delta)}
                          </TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
              </div>
            )}
            <p className="text-xs text-zinc-400">
              Позиции сопоставляются по оборудованию и описанию; рост цены — красным, снижение — зелёным.
            </p>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

function QuotesTab({ me, deepLinkId }: { me: Me; deepLinkId?: string | null }) {
  const { toast } = useToast();
  const [quotes, setQuotes] = useState<QuoteRow[] | null>(null);
  const [selected, setSelected] = useState<QuoteRow | null>(null);
  const [versions, setVersions] = useState<QuoteVersion[] | null>(null);
  const [items, setItems] = useState<Record<string, QuoteItem[]>>({});
  const [guards, setGuards] = useState<Record<string, { status: string; message: string; required_margin: number }>>({});
  const [createOpen, setCreateOpen] = useState(false);
  const [newVersionFor, setNewVersionFor] = useState<QuoteRow | null>(null);
  const [sendFor, setSendFor] = useState<QuoteRow | null>(null);
  const [contractFor, setContractFor] = useState<QuoteRow | null>(null);
  const [diffOpen, setDiffOpen] = useState(false);
  const [overrideState, setOverrideState] = useState<MarginOverrideState | null>(null);
  const [overrideOpen, setOverrideOpen] = useState(false);
  const [statusFilter, setStatusFilter] = useState("ALL");
  const canCreate = can(me.permissions, "quote.create");
  const canUpdate = can(me.permissions, "quote.update");
  const canApprove = can(me.permissions, "quote.approve");
  const canDelete = can(me.permissions, "quote.delete");
  const canContract = can(me.permissions, "contract.create");
  const canOverride = can(me.permissions, "margin.override"); // право проверяет и backend (P0-2)

  const load = useCallback(() => {
    apiList<QuoteRow>("/quotes?page_size=50").then((r) => setQuotes(r.rows)).catch(() => setQuotes([]));
  }, []);
  useEffect(() => { load(); }, [load]);

  const loadItems = useCallback(async (versionId: string) => {
    if (items[versionId]) return;
    try {
      const rows = await api<QuoteItem[]>(`/quote-versions/${versionId}/items`);
      setItems((prev) => ({ ...prev, [versionId]: rows }));
    } catch { /* ignore */ }
  }, [items]);

  async function open(q: QuoteRow) {
    setSelected(q);
    setVersions(null);
    setOverrideState(null);
    // R-06-058: выбор КП синхронен с URL (#/quotes/<id>)
    replaceObjectHash("quotes", q.id);
    try {
      const vs = await api<QuoteVersion[]>(`/quotes/${q.id}/versions`);
      setVersions(vs);
      const first = vs[vs.length - 1];
      if (first) void loadItems(first.id);
    } catch { /* ignore */ }
    // Состояние Margin Guard + журнал override (P0-2): нарушение видно всегда,
    // даже после override (backend пересчитывает порог из данных версии)
    api<MarginOverrideState>(`/quotes/${q.id}/margin-override`)
      .then(setOverrideState)
      .catch(() => setOverrideState(null));
  }

  // R-06-058: deep link #/quotes/<id> — открыть панель, если КП загружено; иначе точечный GET; 404 — честный тост.
  // (после объявления open; setState — из таймера/промиса, не синхронно в теле эффекта)
  useEffect(() => {
    if (!deepLinkId) return;
    const inList = quotes?.find((q) => q.id === deepLinkId);
    if (!inList && quotes === null) return; // список ещё грузится — не фейкаем 404
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    if (inList) {
      timer = setTimeout(() => { if (alive) void open(inList); }, 0);
    } else {
      api<QuoteRow>(`/quotes/${deepLinkId}`)
        .then((row) => {
          if (!alive) return;
          setQuotes((prev) => (prev?.some((q) => q.id === row.id) ? prev : [row, ...(prev ?? [])]));
          void open(row);
        })
        .catch(() => {
          if (alive) toast({ title: "КП по ссылке не найдено", description: "Возможно, оно удалено или нет права quote.read", variant: "destructive" });
        });
    }
    return () => { alive = false; if (timer) clearTimeout(timer); };
  }, [deepLinkId, quotes === null]);

  /** Margin Guard backend-проверка версии (ТЗ 5.19). */
  async function runGuard(v: QuoteVersion) {
    try {
      const res = await api<{ status: string; message: string; required_margin: number }>(`/quote-versions/${v.id}/margin-check`, { method: "POST" });
      setGuards((g) => ({ ...g, [v.id]: res }));
      toast({ title: `Margin Guard: ${res.status}`, description: res.message });
    } catch (e) {
      toast({ title: "Проверка не удалась", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    }
  }

  async function submitApproval(q: QuoteRow) {
    try {
      await api<{ approval_id: string }>(`/quotes/${q.id}/submit-approval`, { method: "POST", body: {} });
      toast({ title: "Отправлено на согласование", description: "Создано согласование LOW_MARGIN — вкладка «Согласования»" });
      setSelected(null);
      load();
    } catch (e) {
      toast({ title: "Не удалось отправить", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    }
  }

  /** Удаление КП: бэк каскадом удаляет версии/позиции/margin checks, блокирует при договоре/проекте. */
  async function removeQuote(q: QuoteRow) {
    await api(`/quotes/${q.id}`, { method: "DELETE" });
    toast({ title: "КП удалено", description: `${q.number} — ${q.title}` });
    setSelected((cur) => (cur && cur.id === q.id ? null : cur));
    load();
  }

  /** Скачивание клиентской выгрузки КП (DOCX: позиции, цены, итог — без себестоимости). */
  async function downloadQuote(q: QuoteRow) {
    try {
      await apiDownload(`/quotes/${q.id}/export`, `${q.number}.docx`);
      toast({ title: "Файл сформирован", description: `${q.number}.docx — клиентский формат (DOCX)` });
    } catch (e) {
      toast({ title: "Скачивание не удалось", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    }
  }

  const latest = versions && versions.length > 0 ? versions[versions.length - 1] : null;
  const visibleQuotes = !quotes || statusFilter === "ALL" ? quotes : quotes.filter((q) => q.status === statusFilter);

  return (
    <div className="space-y-4">
      {/* Тулбар: сохранённые виды + фильтр статуса + создание КП */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <SavedViewsBar
            resource="quote"
            filters={{ status: statusFilter }}
            onApply={(v) => setStatusFilter(String(v.filters.status ?? "ALL"))}
            onClear={() => setStatusFilter("ALL")}
          />
          <Select value={statusFilter} onValueChange={setStatusFilter}>
            <SelectTrigger size="sm" className="w-[180px]" aria-label="Фильтр по статусу КП">
              <SelectValue placeholder="Статус" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="ALL">Все статусы</SelectItem>
              {QUOTE_STATUSES.map((s) => (
                <SelectItem key={s} value={s}>{statusLabel(s)}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <ExportButton resource="quotes" me={me} query={statusFilter !== "ALL" ? `status=${statusFilter}` : undefined} />
          {canCreate && (
            <Button size="sm" onClick={() => setCreateOpen(true)}>
              <Plus className="mr-2 h-4 w-4" /> Создать КП
            </Button>
          )}
        </div>
      </div>
      {!visibleQuotes ? <Skeleton className="h-64" /> : visibleQuotes.length === 0 ? (
        <Card><CardContent className="p-6 text-sm text-zinc-500">
          {statusFilter === "ALL"
            ? "КП пока нет — создайте вручную или из требований RFQ."
            : `Нет КП в статусе «${statusLabel(statusFilter)}» — выберите другой статус или сбросьте фильтр.`}
        </CardContent></Card>
      ) : (
        visibleQuotes.map((q) => (
          <Card key={q.id} className="cursor-pointer transition-shadow hover:shadow-md" onClick={() => open(q)}>
            <CardContent className="flex flex-wrap items-center justify-between gap-3 p-4">
              <div>
                <div className="font-medium">{q.title}</div>
                <div className="text-xs text-zinc-500">{q.number} · действует до {fmtDate(q.valid_until)}</div>
              </div>
              <div className="flex flex-wrap items-center gap-3">
                <div className="text-right">
                  <div className="text-sm font-semibold">{fmtMoney(q.total)}</div>
                  <div className="text-xs text-zinc-500">маржа {fmtPercent(q.margin_percent)} ({fmtMoney(q.margin)})</div>
                </div>
                <Badge variant="outline" className={cn(toneBadge(q.status), q.margin_percent >= 18 ? "" : "border-amber-300")}>
                  {statusLabel(q.status)}
                </Badge>
              </div>
            </CardContent>
          </Card>
        ))
      )}

      {selected && versions && (
        <Card>
          <CardHeader className="flex-row items-start justify-between space-y-0">
            <div className="space-y-1.5">
              <CardTitle className="flex items-center gap-2 text-base">
                <Gauge className="h-4 w-4" /> {selected.number}: версии и панель маржи
              </CardTitle>
              <CardDescription>
                Margin Guard: минимальная маржа 18%, критическая 10%. Любое изменение — новая версия (ТЗ 19 ч.2).
              </CardDescription>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <CopyLinkButton entity="quotes" id={selected.id} label="КП" />
              <StatusMenu
                endpoint="quotes" id={selected.id} current={selected.status}
                targets={QUOTE_TRANSITIONS[selected.status] ?? []}
                guardApproveOnly canApprove={canApprove} askReason
                disabled={!canUpdate} onChanged={() => { setSelected(null); load(); }}
              />
              {latest && (
                <Button size="sm" variant="outline" title="Скачать DOCX — клиентский формат (без себестоимости и маржи)"
                        onClick={() => void downloadQuote(selected)}>
                  <Download className="mr-1 h-3.5 w-3.5" /> Скачать КП
                </Button>
              )}
              {canUpdate && latest && (
                <Button size="sm" variant="outline" onClick={() => setSendFor(selected)}>
                  <Send className="mr-1 h-3.5 w-3.5" /> Отправить клиенту
                </Button>
              )}
              {selected.status === "WON" && canContract && (
                <Button size="sm" variant="outline" title="Заключить договор по выигранному КП"
                        onClick={() => setContractFor(selected)}>
                  <FileText className="mr-1 h-3.5 w-3.5" /> Создать договор
                </Button>
              )}
              {canUpdate && latest && (
                <Button size="sm" variant="outline" onClick={() => setNewVersionFor(selected)}>
                  <FilePlus2 className="mr-1 h-3.5 w-3.5" /> Новая версия
                </Button>
              )}
              {canUpdate && latest && Number(latest.margin_percent) < 18 && (
                <Button size="sm" variant="outline" onClick={() => submitApproval(selected)}>
                  <ShieldAlert className="mr-1 h-3.5 w-3.5 text-amber-500" /> На согласование
                </Button>
              )}
              {canOverride && latest && overrideState?.guard?.violation && selected
                && ["MARGIN_CHECK", "APPROVAL_REQUIRED"].includes(selected.status) && (
                <Button size="sm" variant="outline" className="border-red-200 text-red-700 hover:bg-red-50"
                        title="Осознанно утвердить КП ниже критического порога: причина, влияние, подтверждение, аудит (P0-2)"
                        onClick={() => setOverrideOpen(true)}>
                  <ShieldAlert className="mr-1 h-3.5 w-3.5 text-red-500" /> Override порога
                </Button>
              )}
              {canDelete && (
                <ConfirmDeleteDialog
                  trigger={
                    <Button size="sm" variant="outline" className="text-red-600 hover:bg-red-50" title="Удалить КП">
                      <Trash2 className="mr-1 h-3.5 w-3.5" /> Удалить
                    </Button>
                  }
                  title="Удалить КП?"
                  description={`${selected.number} «${selected.title}» будет удалено безвозвратно вместе со всеми версиями, позициями и проверками Margin Guard. Удаление блокируется, если по КП есть договор или проект.`}
                  confirmLabel="Удалить КП"
                  onConfirm={() => removeQuote(selected)}
                />
              )}
            </div>
          </CardHeader>
          <CardContent className="space-y-4">
            <QuoteLifecycle status={selected.status} />
            <div className="flex flex-wrap gap-2">
              {versions.map((v) => (
                <div key={v.id} className="flex items-center gap-1">
                  <Button size="sm" variant="outline"
                          title={`Маржинальность версии v${v.version_number} этого КП: (продажа − себестоимость) / продажа; по данным сохранённой версии`}
                          onClick={() => loadItems(v.id)}>
                    v{v.version_number} · {fmtMoney(v.total)} · маржа {fmtPercent(v.margin_percent)}
                    {v.margin_percent < 18 && <ShieldAlert className="ml-1 h-3.5 w-3.5 text-amber-500" />}
                  </Button>
                  {canUpdate && v.id === latest?.id && !guards[v.id] && (
                    <Button size="icon" variant="ghost" className="h-8 w-8" title="Margin Guard проверка" onClick={() => runGuard(v)} aria-label="Margin Guard">
                      <RefreshCw className="h-3.5 w-3.5" />
                    </Button>
                  )}
                </div>
              ))}
              {versions.length >= 2 && (
                <Button size="sm" variant="outline" onClick={() => setDiffOpen(true)}
                        title="Что изменилось между последними версиями: позиции, цены, маржа">
                  <GitCompare className="mr-1 h-3.5 w-3.5" /> Сравнить с предыдущей
                </Button>
              )}
            </div>

            {(() => {
              const g = (latest && guards[latest.id]) || (overrideState?.guard ?? null);
              if (!g) return null;
              return (
                <div className={cn("rounded-lg border p-3 text-sm",
                  g.status === "OK" ? "border-emerald-200 bg-emerald-50 text-emerald-800" :
                  g.status === "WARNING" ? "border-amber-200 bg-amber-50 text-amber-800" :
                  "border-red-200 bg-red-50 text-red-800")}>
                  <span className="font-semibold">Margin Guard ({g.status}):</span> {g.message}
                  {canOverride && g.status === "BLOCKED" && selected
                    && ["MARGIN_CHECK", "APPROVAL_REQUIRED"].includes(selected.status) && (
                    <span className="ml-2 text-xs">
                      Доступен управляемый override (кнопка «Override порога»): причина, влияние, подтверждение, аудит.
                    </span>
                  )}
                </div>
              );
            })()}

            {overrideState && overrideState.overrides.length > 0 && (
              <div className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="flex items-center gap-1.5 font-semibold">
                    <ShieldAlert className="h-4 w-4" /> Утверждено с нарушением порога (Override Margin Guard)
                  </span>
                  {/* Семантика состояний P0-2: намеренное «утверждено с исключением»,
                      чтобы не путать с ошибкой (workflow APPROVED · guard BLOCKED · override ACTIVE) */}
                  {overrideState.effective_state === "APPROVED_WITH_EXCEPTION" && (
                    <Badge variant="outline" className="border-red-300 bg-white font-mono text-[10px] text-red-700">
                      APPROVED_WITH_EXCEPTION
                    </Badge>
                  )}
                </div>
                <p className="mt-1 text-xs" data-testid="margin-guard-semantics">
                  Состояния: workflow — {overrideState.workflow_status ?? "APPROVED"} ·
                  {" "}Margin Guard — {overrideState.margin_guard_status ?? "BLOCKED"} (нарушение сохранено) ·
                  {" "}Override — {overrideState.override_status ?? "ACTIVE"}.
                </p>
                <p className="mt-1 text-xs">
                  Нарушение сохранено: маржа {fmtPercent(overrideState.guard.margin_percent)} ниже
                  критического порога {fmtPercent(overrideState.guard.critical_margin)}.
                  Override не отменяет нарушение — записи остаются в журнале и аудите навсегда.
                </p>
                <div className="mt-2 space-y-2">
                  {overrideState.overrides.map((o) => (
                    <div key={o.id} className="rounded-md border border-red-200 bg-white p-2.5 text-xs text-zinc-700">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-semibold text-red-700">{o.violation_type} · версия v{o.entity_version_number ?? "—"}</span>
                        <span>{fmtDate(o.created_at)}</span>
                      </div>
                      <div className="mt-1 grid gap-0.5">
                        <span><span className="font-medium">Причина:</span> {o.reason}</span>
                        <span><span className="font-medium">Финансовое влияние:</span> {o.financial_impact || "—"}
                          {o.schedule_impact ? <> · <span className="font-medium">Сроки:</span> {o.schedule_impact}</> : null}</span>
                        <span><span className="font-medium">Обоснование:</span> {o.justification}</span>
                        <span className="text-zinc-500">
                          Порог {fmtPercent(o.threshold)} · фактическая маржа {fmtPercent(o.actual_value)} ·
                          {" "}{o.before_state} → {o.after_state} · {o.result} · кто: {o.actor_role || "—"}
                        </span>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            <ReadinessPanel quoteId={selected.id} />

            {versions.map((v) => (
              <div key={`d-${v.id}`} className="rounded-lg border">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b bg-zinc-50 px-4 py-2.5">
                  <div className="text-sm font-medium">
                    Версия {v.version_number} · {statusLabel(v.status)}
                    {v.change_note && <span className="ml-2 text-xs text-zinc-500">{v.change_note}</span>}
                  </div>
                  <div className="flex items-center gap-3 text-sm">
                    <span>Себестоимость: {fmtMoney(v.cost)}</span>
                    <span className={cn("font-semibold", v.margin_percent >= 18 ? "text-emerald-600" : "text-amber-600")}>
                      Маржа: {fmtPercent(v.margin_percent)}
                    </span>
                  </div>
                </div>
                {items[v.id] && (
                  <CoveragePanel versionId={v.id} />
                )}
                {items[v.id] && (
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Позиция</TableHead>
                        <TableHead>Требование</TableHead>
                        <TableHead className="text-right">Кол-во</TableHead>
                        <TableHead className="text-right">Закуп.</TableHead>
                        <TableHead className="text-right">Продажа</TableHead>
                        <TableHead className="text-right">Наценка</TableHead>
                        <TableHead className="text-right">Сумма</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {items[v.id].map((it) => (
                        <TableRow key={it.id}>
                          <TableCell>
                            {it.description}
                            {it.is_alternative && <Badge variant="outline" className="ml-2 text-[10px]">аналог</Badge>}
                          </TableCell>
                          <TableCell>
                            {it.requirement_id
                              ? <Badge variant="outline" className="border-emerald-200 bg-emerald-50 text-[10px] text-emerald-700"
                                       title={`Доказанная связь с требованием ${it.requirement_id}`}>
                                  по требованию
                                </Badge>
                              : <span className="text-xs text-zinc-300" title="Позиция без связи с требованием RFQ">—</span>}
                          </TableCell>
                          <TableCell className="text-right">{fmtNum(it.quantity)} {it.unit}</TableCell>
                          <TableCell className="text-right text-zinc-500">{fmtMoney(it.cost_price)}</TableCell>
                          <TableCell className="text-right">{fmtMoney(it.unit_price)}</TableCell>
                          <TableCell className="text-right">{fmtPercent(it.markup_percent, 0)}</TableCell>
                          <TableCell className="text-right font-medium">{fmtMoney(it.total)}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                )}
              </div>
            ))}
          </CardContent>
        </Card>
      )}

      {createOpen && (
        <CreateQuoteDialog onClose={() => setCreateOpen(false)} onCreated={(q) => { setCreateOpen(false); load(); open(q); }} />
      )}
      {newVersionFor && (
        <NewVersionDialog
          quote={newVersionFor}
          baseItems={latest ? items[latest.id] : undefined}
          onClose={() => setNewVersionFor(null)}
          onCreated={async (q) => {
            setNewVersionFor(null);
            await open(q);
            load();
          }}
        />
      )}
      {sendFor && (
        <SendQuoteDialog
          quote={sendFor}
          open
          onOpenChange={(o) => { if (!o) setSendFor(null); }}
          onSent={() => { setSelected(null); load(); }}
        />
      )}
      {contractFor && (
        <ContractDialog
          open
          onOpenChange={(o) => { if (!o) setContractFor(null); }}
          initialQuote={{ id: contractFor.id, number: contractFor.number, title: contractFor.title ?? "", total: contractFor.total }}
          onCreated={(r) => {
            setContractFor(null);
            toast({
              title: `Договор ${r.number} создан`,
              description: r.projectId
                ? "Проект создан и привязан к договору и КП — цепочка сквозная"
                : "Реквизиты и сумма взяты из КП",
            });
            load();
          }}
        />
      )}
      {diffOpen && selected && versions && versions.length >= 2 && (
        <QuoteDiffDialog quote={selected} versions={versions} onClose={() => setDiffOpen(false)} />
      )}
      {overrideOpen && selected && overrideState?.guard && (
        <MarginOverrideDialog
          quote={selected}
          guard={overrideState.guard}
          open
          onOpenChange={(o) => { if (!o) setOverrideOpen(false); }}
          onOverridden={async () => {
            setOverrideOpen(false);
            const cur = selected;
            setSelected(null);
            load();
            if (cur) {
              try {
                const fresh = await api<QuoteRow>(`/quotes/${cur.id}`);
                await open(fresh);
              } catch { /* ignore */ }
            }
          }}
        />
      )}
    </div>
  );
}

/* ---------- Override Margin Guard (P0-2) ---------- */

/** Диалог Override Margin Guard (P0-2): обязательная последовательность
 *  НАРУШЕНИЕ → ПРИЧИНА → ВЛИЯНИЕ → ПРОВЕРКА ПРАВА → ПОДТВЕРЖДЕНИЕ → EXECUTION → AUDIT.
 *  Нарушение и право проверяются на backend — UI только собирает поля и подтверждение. */
function MarginOverrideDialog({ quote, guard, open, onOpenChange, onOverridden }: {
  quote: QuoteRow; guard: MarginGuardInfo; open: boolean;
  onOpenChange: (o: boolean) => void; onOverridden: () => void;
}) {
  const { toast } = useToast();
  const [reason, setReason] = useState("");
  const [financialImpact, setFinancialImpact] = useState("");
  const [scheduleImpact, setScheduleImpact] = useState("");
  const [justification, setJustification] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setReason(""); setFinancialImpact(""); setScheduleImpact("");
      setJustification(""); setConfirmed(false); setErr(null);
    }
  }, [open, quote.id]);

  const valid = reason.trim().length >= 10 && financialImpact.trim().length > 0
    && justification.trim().length >= 10 && confirmed;

  async function submit() {
    setBusy(true);
    setErr(null);
    try {
      await api(`/quotes/${quote.id}/margin-override`, {
        method: "POST",
        body: {
          reason: reason.trim(),
          financial_impact: financialImpact.trim(),
          schedule_impact: scheduleImpact.trim() || null,
          justification: justification.trim(),
          confirm: confirmed,
        },
      });
      toast({
        title: "Override выполнен — КП утверждено",
        description: "Нарушение порога зафиксировано в журнале override и аудите и не удаляется.",
      });
      onOpenChange(false);
      onOverridden();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Override не выполнен");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!busy) onOpenChange(o); }}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <ShieldAlert className="h-4 w-4 text-red-500" /> Override Margin Guard — {quote.number}
          </DialogTitle>
          <DialogDescription>
            Осознанное утверждение КП ниже критического порога уполномоченным пользователем.
            Нарушение, маржа, порог и влияние остаются в системе навсегда (журнал override + аудит).
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={(e) => { e.preventDefault(); if (valid && !busy) void submit(); }} className="space-y-4">
          {/* 1. НАРУШЕНИЕ — определено системой, не редактируется */}
          <div className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">
            <div className="font-semibold">1. Выявленное нарушение (определено системой)</div>
            <div className="mt-1 text-xs">
              Фактическая маржа <span className="font-semibold">{fmtPercent(guard.margin_percent)}</span> ниже
              критического порога <span className="font-semibold">{fmtPercent(guard.critical_margin)}</span>
              {" "}(минимальный {fmtPercent(guard.minimum_margin)}). Сумма КП: {fmtMoney(quote.total)} ·
              версия v{guard.quote_version_number ?? "—"}.
            </div>
          </div>
          {/* 2. ПРИЧИНА */}
          <div className="space-y-1.5">
            <Label htmlFor={`ov-reason-${quote.id}`}>2. Причина override (обязательно, от 10 символов)</Label>
            <Textarea id={`ov-reason-${quote.id}`} rows={2} value={reason} onChange={(e) => setReason(e.target.value)}
                      placeholder="Например: стратегический клиент, гарантированный объём в следующем квартале" />
          </div>
          {/* 3. ВЛИЯНИЕ */}
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor={`ov-fin-${quote.id}`}>3a. Финансовое влияние (обязательно)</Label>
              <Input id={`ov-fin-${quote.id}`} value={financialImpact} onChange={(e) => setFinancialImpact(e.target.value)}
                     placeholder="−100 000 ₽ маржи при сумме 2,1 млн ₽" />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor={`ov-sched-${quote.id}`}>3b. Влияние на сроки (необязательно)</Label>
              <Input id={`ov-sched-${quote.id}`} value={scheduleImpact} onChange={(e) => setScheduleImpact(e.target.value)}
                     placeholder="Поставка в срок / сдвиг на 1 неделю" />
            </div>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor={`ov-just-${quote.id}`}>Обоснование / доказательства (обязательно, от 10 символов)</Label>
            <Textarea id={`ov-just-${quote.id}`} rows={2} value={justification} onChange={(e) => setJustification(e.target.value)}
                      placeholder="Протокол согласования №7 от 12.05, письмо клиента приложено к сделке" />
          </div>
          {/* 5. ПОДТВЕРЖДЕНИЕ */}
          <label className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
            <input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)}
                   className="mt-0.5 h-4 w-4 accent-amber-600" aria-label="Подтверждаю override" />
            Подтверждаю: я уполномочен выполнять override; нарушение порога будет зафиксировано в аудите и не будет удалено.
          </label>
          <ErrorText message={err} />
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy || !valid} className="bg-red-600 text-white hover:bg-red-700">
              {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              <ShieldAlert className="mr-2 h-4 w-4" /> Утвердить с нарушением (override)
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/* ---------- Создание КП вручную ---------- */

function useOptions(path: string, enabled: boolean): Option[] | null {
  const [rows, setRows] = useState<Option[] | null>(null);
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    apiList<Record<string, unknown>>(path).then((r) => {
      if (!alive) return;
      setRows(r.rows.map((x) => ({
        id: String(x.id),
        name: String(x.name ?? x.title ?? x.number ?? x.id),
      })));
    }).catch(() => { if (alive) setRows([]); });
    return () => { alive = false; };
  }, [path, enabled]);
  return rows;
}

function CreateQuoteDialog({ onClose, onCreated }: { onClose: () => void; onCreated: (q: QuoteRow) => void }) {
  const clients = useOptions("/clients?page_size=100", true);
  const rfqs = useOptions("/rfqs?page_size=100", true);
  const [title, setTitle] = useState("");
  const [clientId, setClientId] = useState(NONE);
  const [rfqId, setRfqId] = useState(NONE);
  const [validUntil, setValidUntil] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!title.trim()) { setErr("Укажите название КП"); return; }
    setBusy(true);
    setErr(null);
    try {
      const body: Record<string, unknown> = {
        number: await nextNumber("quotes", "KP"),
        title: title.trim(),
        status: "DRAFT",
      };
      if (clientId !== NONE) body.client_id = clientId;
      if (rfqId !== NONE) body.rfq_id = rfqId;
      if (validUntil) body.valid_until = validUntil;
      const created = await api<QuoteRow>("/quotes", { method: "POST", body });
      onCreated(created);
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось создать КП");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(o) => { if (!busy) onClose(); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Новое КП</DialogTitle>
          <DialogDescription>Черновик КП; позиции добавляются версиями (любое изменение — новая версия, ТЗ 19 ч.2)</DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <div className="space-y-1.5">
            <Label className="text-sm">Название <span className="text-red-500">*</span></Label>
            <Input autoFocus value={title} onChange={(e) => setTitle(e.target.value)}
                   placeholder="Поставка оборудования НС-2, Берёзовский" />
          </div>
          <div className="space-y-1.5">
            <Label className="text-sm">Клиент</Label>
            <Select value={clientId} onValueChange={setClientId}>
              <SelectTrigger aria-label="Клиент">
                <SelectValue placeholder={clients === null ? "Загрузка…" : "Без привязки"} />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value={NONE}>— Без привязки —</SelectItem>
                {(clients ?? []).map((c) => <SelectItem key={c.id} value={c.id}>{c.name}</SelectItem>)}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1.5">
            <Label className="text-sm">RFQ</Label>
            <Select value={rfqId} onValueChange={setRfqId}>
              <SelectTrigger aria-label="RFQ">
                <SelectValue placeholder={rfqs === null ? "Загрузка…" : "Без RFQ"} />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value={NONE}>— Без RFQ —</SelectItem>
                {(rfqs ?? []).map((r) => <SelectItem key={r.id} value={r.id}>{r.name}</SelectItem>)}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1.5 sm:w-52">
            <Label className="text-sm">Действует до</Label>
            <Input type="date" value={validUntil} onChange={(e) => setValidUntil(e.target.value)} />
          </div>
          <ErrorText message={err} />
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy}>
              {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Создать
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/* ---------- Новая версия КП (редактор позиций) ---------- */

function NewVersionDialog({ quote, baseItems, onClose, onCreated }: {
  quote: QuoteRow; baseItems: QuoteItem[] | undefined;
  onClose: () => void; onCreated: (q: QuoteRow) => void;
}) {
  const { toast } = useToast();
  const [rows, setRows] = useState<DraftItem[]>(() =>
    baseItems && baseItems.length > 0
      ? baseItems.map((it) => ({
          description: it.description, quantity: String(it.quantity), unit: it.unit ?? "шт",
          cost_price: String(it.cost_price), markup_percent: String(it.markup_percent), discount: "0",
          // сохраняем доказанную связь с требованием/оборудованием (backend отдаёт в items)
          requirement_id: it.requirement_id ?? null, equipment_id: (it as unknown as { equipment_id?: string | null }).equipment_id ?? null,
        }))
      : [emptyDraftItem()]
  );
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  function patch(i: number, p: Partial<DraftItem>) {
    setRows((rs) => rs.map((r, idx) => (idx === i ? { ...r, ...p } : r)));
  }
  function lineTotal(r: DraftItem): number {
    const qty = numOrNull(r.quantity) ?? 0;
    const cost = numOrNull(r.cost_price) ?? 0;
    const m = numOrNull(r.markup_percent) ?? 0;
    const disc = numOrNull(r.discount) ?? 0;
    return qty * cost * (1 + m / 100) - disc;
  }
  const total = rows.reduce((s, r) => s + lineTotal(r), 0);
  const cost = rows.reduce((s, r) => s + (numOrNull(r.quantity) ?? 0) * (numOrNull(r.cost_price) ?? 0), 0);

  async function submit() {
    const valid = rows.filter((r) => r.description.trim());
    if (valid.length === 0) { setErr("Добавьте хотя бы одну позицию с названием"); return; }
    setBusy(true);
    setErr(null);
    try {
      await api(`/quotes/${quote.id}/versions`, {
        method: "POST",
        body: {
          change_note: note.trim() || undefined,
          items: valid.map((r) => ({
            description: r.description.trim(),
            quantity: numOrNull(r.quantity) ?? 1,
            unit: r.unit.trim() || "шт",
            cost_price: numOrNull(r.cost_price) ?? 0,
            markup_percent: numOrNull(r.markup_percent) ?? 0,
            discount: numOrNull(r.discount) ?? 0,
            requirement_id: r.requirement_id ?? null,
            equipment_id: r.equipment_id ?? null,
          })),
        },
      });
      toast({ title: "Версия создана", description: `${quote.number}: расчёт и наценка пересчитаны backend'ом; связи с требованиями сохранены — покрытие пересчитано` });
      onCreated(quote);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Не удалось создать версию");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(o) => { if (!busy) onClose(); }}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>Новая версия КП {quote.number}</DialogTitle>
          <DialogDescription>Измените позиции — backend пересчитает суммы и маржу. Предыдущие версии сохраняются.</DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="space-y-2">
            {rows.map((r, i) => (
              <div key={i} className="grid grid-cols-2 items-end gap-2 rounded-lg border p-2 sm:grid-cols-12">
                <div className="col-span-2 space-y-1 sm:col-span-5">
                  <Label className="text-xs">Позиция</Label>
                  <Input value={r.description} onChange={(e) => patch(i, { description: e.target.value })} placeholder="Наименование" />
                </div>
                <div className="space-y-1 sm:col-span-1">
                  <Label className="text-xs">Кол-во</Label>
                  <Input value={r.quantity} onChange={(e) => patch(i, { quantity: e.target.value })} inputMode="decimal" />
                </div>
                <div className="space-y-1 sm:col-span-1">
                  <Label className="text-xs">Ед.</Label>
                  <Input value={r.unit} onChange={(e) => patch(i, { unit: e.target.value })} />
                </div>
                <div className="space-y-1 sm:col-span-2">
                  <Label className="text-xs">Закупка, ₽</Label>
                  <Input value={r.cost_price} onChange={(e) => patch(i, { cost_price: e.target.value })} inputMode="decimal" />
                </div>
                <div className="space-y-1 sm:col-span-1">
                  <Label className="text-xs">Наценка %</Label>
                  <Input value={r.markup_percent} onChange={(e) => patch(i, { markup_percent: e.target.value })} inputMode="decimal" />
                </div>
                <div className="space-y-1 sm:col-span-1">
                  <Label className="text-xs">Скидка ₽</Label>
                  <Input value={r.discount} onChange={(e) => patch(i, { discount: e.target.value })} inputMode="decimal" />
                </div>
                <div className="flex items-center justify-between gap-1 sm:col-span-1">
                  <span className="whitespace-nowrap text-xs font-medium">{fmtMoney(lineTotal(r))}</span>
                  <Button size="icon" variant="ghost" className="h-7 w-7" aria-label="Удалить позицию"
                          onClick={() => setRows((rs) => (rs.length > 1 ? rs.filter((_, idx) => idx !== i) : [emptyDraftItem()]))}>
                    <Trash2 className="h-3.5 w-3.5 text-red-500" />
                  </Button>
                </div>
              </div>
            ))}
          </div>
          <div className="flex items-center gap-2">
            <Button size="sm" variant="outline" onClick={() => setRows((rs) => [...rs, emptyDraftItem()])}>
              <Plus className="mr-1 h-3.5 w-3.5" /> Позиция
            </Button>
            <div className="flex-1" />
            <div className="text-sm text-zinc-500">Себестоимость: <span className="font-medium text-zinc-700">{fmtMoney(cost)}</span></div>
            <div className="text-sm font-semibold">Итого: {fmtMoney(total)}</div>
          </div>
          <div className="space-y-1.5">
            <Label className="text-sm">Примечание к версии</Label>
            <Input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Например: скидка после переговоров" />
          </div>
          <ErrorText message={err} />
          <DialogFooter className="gap-2">
            <Button variant="outline" onClick={onClose} disabled={busy}>Отмена</Button>
            <Button onClick={submit} disabled={busy}>
              {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Сохранить версию
            </Button>
          </DialogFooter>
        </div>
      </DialogContent>
    </Dialog>
  );
}

/* ================= Согласования ================= */

/* --- W2-4 (roadmap C-4): метка полосы согласования (ТЗ 10.26) --- */
const LANE_LABELS: Record<string, string> = {
  NO_APPROVAL: "Без согласования", MANAGER: "Полоса: менеджер", DIRECTOR: "Полоса: директор", BLOCKED: "Заблокировано",
};

function ApprovalsTab() {
  const [approvals, setApprovals] = useState<ApprovalRow[] | null>(null);
  /* W2-4: очередь «Мои согласования» — только шаги, назначенные текущему
   * пользователю/его роли (backend GET /approval-requests/my); решение —
   * approve/reject с причиной (ТЗ 10.56: audit с причиной). Права —
   * существующие RBAC-обёртки backend: quote.read на очередь, назначение
   * шага (_user_may_decide) на решение — право не дублируется на frontend. */
  const [mine, setMine] = useState<ApprovalRow[] | null>(null);
  const [decideTarget, setDecideTarget] = useState<{ id: string; decision: "APPROVE" | "REJECT" } | null>(null);
  const [reason, setReason] = useState("");
  const load = () => {
    apiList<ApprovalRow>("/approval-requests").then((r) => setApprovals(r.rows)).catch(() => setApprovals([]));
    apiList<ApprovalRow>("/approval-requests/my").then((r) => setMine(r.rows)).catch(() => setMine([]));
  };
  useEffect(() => { load(); }, []);

  async function decide(id: string, decision: "APPROVE" | "REJECT", comment?: string) {
    try {
      await api(`/approval-requests/${id}/${decision.toLowerCase()}`, {
        method: "POST", body: { decision, comment: comment || null },
      });
      setDecideTarget(null);
      setReason("");
      load();
    } catch { /* нет права или шаг уже решён — контракт backend (403/409) */ }
  }

  function openDecision(id: string, decision: "APPROVE" | "REJECT") {
    setReason("");
    setDecideTarget({ id, decision });
  }

  if (!approvals || !mine) return <Skeleton className="h-64" />;
  /* RBAC-отображение: действия решения показываем только по заявкам из
   * назначенной текущему пользователю очереди (GET /approval-requests/my).
   * Правило НЕ дублируется: backend остаётся единственным источником —
   * не назначенному согласующему POST вернёт 403, а UI просто не рисует
   * недоступные кнопки (VIEWER без назначений — действий не видно). */
  const mineIds = new Set(mine.map((a) => a.id));
  return (
    <div className="space-y-4">
      {decideTarget && (
        <Dialog open onOpenChange={(o) => !o && setDecideTarget(null)}>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>{decideTarget.decision === "APPROVE" ? "Согласовать заявку" : "Отклонить заявку"}</DialogTitle>
              <DialogDescription>
                {decideTarget.decision === "REJECT"
                  ? "Причина отклонения обязательна: она сохраняется в истории решений (ТЗ 10.56)."
                  : "Комментарий сохраняется в истории решений (ТЗ 10.56)."}
              </DialogDescription>
            </DialogHeader>
            <Textarea
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder={decideTarget.decision === "REJECT" ? "Причина отклонения (обязательно)" : "Комментарий (необязательно)"}
              rows={3}
            />
            <DialogFooter>
              <Button variant="outline" onClick={() => setDecideTarget(null)}>Отмена</Button>
              <Button
                className={decideTarget.decision === "APPROVE" ? "bg-emerald-600 hover:bg-emerald-500" : "text-red-600"}
                disabled={decideTarget.decision === "REJECT" && reason.trim().length < 3}
                onClick={() => decide(decideTarget.id, decideTarget.decision, reason.trim())}
              >
                {decideTarget.decision === "APPROVE" ? "Согласовать" : "Отклонить"}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
      {mine.length > 0 && (
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-base">Мои согласования</CardTitle>
            <CardDescription>Заявки, ожидающие вашего решения (полоса согласования и дедлайн SLA — ТЗ 10.26, 14.95)</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            {mine.map((a) => {
              const overdue = a.due_at ? new Date(a.due_at).getTime() < Date.now() : false;
              return (
                <div key={a.id} className={cn("rounded-lg border p-3", overdue ? "border-red-300 bg-red-50" : "")}>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-medium">{a.title}</span>
                    {a.band && <Badge variant="outline">{LANE_LABELS[a.band] || a.band}</Badge>}
                    {a.mode === "PARALLEL" && <Badge variant="outline">Параллельное</Badge>}
                    {a.due_at && (
                      <span className={cn("text-xs", overdue ? "font-medium text-red-600" : "text-zinc-500")}>
                        SLA до {fmtDate(a.due_at)}{overdue ? " — просрочено" : ""}
                      </span>
                    )}
                  </div>
                  <div className="mt-2 flex gap-2">
                    <Button size="sm" className="bg-emerald-600 hover:bg-emerald-500" onClick={() => openDecision(a.id, "APPROVE")}>Согласовать</Button>
                    <Button size="sm" variant="outline" className="text-red-600" onClick={() => openDecision(a.id, "REJECT")}>Отклонить</Button>
                  </div>
                </div>
              );
            })}
          </CardContent>
        </Card>
      )}
      {approvals.length === 0 && (
        <Card><CardContent className="space-y-1 p-6 text-sm text-zinc-500">
          <div className="flex items-center gap-2">
            <CheckCircle2 className="h-5 w-5 text-emerald-500" /> Нет ожидающих согласований
          </div>
          <p className="text-xs text-zinc-400">
            Запись появляется, когда КП отправляют на согласование: кнопкой «На согласование» (маржа ниже 18%) или сменой статуса на «Требует согласования».
          </p>
        </CardContent></Card>
      )}
      {approvals.map((a) => (
        <Card key={a.id}>
          <CardHeader className="pb-2">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <CardTitle className="text-base">{a.title}</CardTitle>
                <CardDescription>
                  {a.entity_type} · {a.approval_type.replaceAll("_", " ")}
                </CardDescription>
              </div>
              <Badge variant="outline" className={toneBadge(a.status)}>{statusLabel(a.status)}</Badge>
            </div>
          </CardHeader>
          <CardContent>
            <div className="flex flex-wrap items-center gap-2">
              {a.steps.map((s) => (
                <div key={s.order} className={cn("rounded-lg border px-3 py-2 text-xs",
                  s.status === "CURRENT" ? "border-sky-300 bg-sky-50" :
                  s.status === "APPROVED" ? "border-emerald-200 bg-emerald-50" :
                  s.status === "REJECTED" ? "border-red-200 bg-red-50" : "")}>
                  <div className="font-medium">Шаг {s.order}: {statusLabel(s.status)}{s.approver_role ? ` · роль ${s.approver_role}` : ""}</div>
                  {s.decision && <div className="text-zinc-500">{s.decision}</div>}
                </div>
              ))}
            </div>
            {a.status === "PENDING" && mineIds.has(a.id) && (
              <div className="mt-3 flex gap-2">
                <Button size="sm" onClick={() => openDecision(a.id, "APPROVE")} className="bg-emerald-600 hover:bg-emerald-500">Согласовать</Button>
                <Button size="sm" variant="outline" onClick={() => openDecision(a.id, "REJECT")} className="text-red-600">Отклонить</Button>
              </div>
            )}
          </CardContent>
        </Card>
      ))}
    </div>
  );
}
