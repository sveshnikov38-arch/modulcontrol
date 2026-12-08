"use client";

import { useCallback, useEffect, useState } from "react";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel,
  DropdownMenuSeparator, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Progress } from "@/components/ui/progress";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { api, apiList, apiUpload, can, ApiError, type Me } from "@/lib/mc-api";
import {
  fmtDate, fmtDateTime, fmtMoney, fmtNum, fmtPercent,
  HEALTH_DIMENSION_LABELS, marginKindTitle, statusLabel,
} from "@/lib/mc-format";
import { DocumentViewer } from "@/components/mc/document-viewer";
import { ContractDialog } from "@/components/mc/create-menu";
import { ContractCard } from "@/components/mc/contract-card";
import { CommentThread } from "@/components/mc/comment-thread";
import { cn } from "@/lib/utils";
import { useToast } from "@/hooks/use-toast";
import {
  AlertTriangle, ArrowLeft, ArrowRight, Check, CheckCircle2, ChevronUp, ClipboardCheck, Download, Eye, FileCheck2, FileText, GitCompare,
  Loader2, Lock, Play, Plus, ShieldAlert, ShieldCheck, Trash2, Upload, X,
} from "lucide-react";
import { severityBadge, toneBadge } from "./dashboard";
import { ExportButton } from "@/components/mc/export-button";
import { CopyLinkButton } from "@/components/mc/copy-link-button";

/**
 * R-06-015 (ТЗ 6.16 Project Workspace): ровно 17 вкладок в порядке ТЗ —
 * Overview, Project Truth, Contract, Baseline, Specifications, Documents, Changes,
 * Procurement, Supply, Execution, Finance, Issues, Risks, Tasks, As-Built, Handover, AI Analysis.
 * Табы, входящие в mc-hash PROJECT_TABS (B1), доступны deep link'ом #/projects/<id>?tab=<id>;
 * остальные — локальные (внутри сессии). health/timeline — legacy-алиасы (слиты в Project Truth).
 */
const PROJECT_WORKSPACE_TABS = [
  "overview", "truth", "contract", "baseline", "specs", "documents", "changes",
  "procurement", "supply", "execution", "finance", "issues", "risks", "tasks",
  "as-built", "handover", "ai",
] as const;

const PROJECT_TAB_ALIASES: Record<string, string> = { health: "truth", timeline: "truth" };

/** Разрешает активный таб: валидные id ТЗ, legacy-алиасы → целевой таб, иначе «Обзор». */
function resolveProjectTab(activeTab: string | null | undefined): string {
  if (!activeTab) return "overview";
  if ((PROJECT_WORKSPACE_TABS as readonly string[]).includes(activeTab)) return activeTab;
  return PROJECT_TAB_ALIASES[activeTab] ?? "overview";
}

interface ProjectRow {
  id: string; number: string; name: string; description: string | null; status: string;
  health_status: string; client_id: string | null; quote_id: string | null; contract_id: string | null;
  planned_start_date: string | null; planned_end_date: string | null; actual_start_date: string | null;
  planned_revenue: number | null; planned_cost: number | null; planned_margin: number | null;
  actual_revenue: number | null; actual_cost: number | null; actual_margin: number | null;
}

interface ContractRow {
  id: string; number: string; name: string; status: string;
  contract_value: number | null; currency: string; quote_id: string | null;
  client_id: string | null; contract_date: string | null;
}

interface QuoteLite {
  id: string; number: string; title: string | null; status: string; total: number;
}

interface TruthLine {
  key: string; name: string; equipment_id: string | null; manufacturer: string | null;
  agreed: number; planned: number; ordered: number; delivered: number; installed: number;
  approved: number; shortage: number; at_risk: number;
  match_basis?: string;
  initial_quantity?: number | null; initial_unit_price?: number | null; current_unit_price?: number | null;
  lineage: { stage: string; ref: string; qty: number; source_document_ref?: string }[];
}

interface TruthSummary {
  project_id: string;
  totals: Record<string, number>;
  lines: TruthLine[];
  financial: { revenue: number; cost: number; margin: number };
  open_issues: number;
  open_risks: number;
  documents_missing: string[];
  conflicts?: TruthConflict[];
  conflicts_count?: number;
  // MASTER SPEC S1 (ТЗ 40 ч.2): сводка as-built — измерение Truth
  as_built?: { documents: number; checked: number; approved: number; conflict: number;
               items: number; items_deviation: number } | null;
  baseline?: { id: string; version_number: number; status: string; approved_at: string | null } | null;
}

/* P1-3: конфликт источников Truth (CONTRACT vs SPECIFICATION и др.) — система не выбирает молча */
interface TruthConflictSource {
  source_type: string; label: string; source_ref: string; value: number; rank: number;
  recorded_at?: string | null; status?: string;
}

/* FINALIZATION §4: явное решение пользователя по конфликту */
interface TruthConflictResolution {
  id: string; conflict_id: string; chosen_source_type: string; chosen_source_ref: string | null;
  chosen_value: number; reason: string; resolved_by: string | null; resolved_by_label: string | null;
  resolved_at: string; snapshot_id: string | null;
}

interface TruthConflict {
  entity: string; field: string; conflict_id?: string;
  source_a: TruthConflictSource;
  source_b: TruthConflictSource;
  priority: string; resolution_status: string; impact: string; action_required: string;
  authoritative_value?: number;
  resolution?: TruthConflictResolution;
}

/* FINALIZATION §3: снимок Project Truth (append-only история) */
interface TruthSnapshot {
  id: string; project_id: string; snapshot_version: number; fingerprint: string | null;
  conflicts_count: number; generated_by: string | null; created_at: string;
  summary?: { totals?: Record<string, number>; baseline?: { version_number?: number } | null };
}

interface TruthSnapshotsPayload {
  snapshots: TruthSnapshot[];
  resolutions: TruthConflictResolution[];
}

/* FINALIZATION §5: сквозная трассировка по позициям (old→new по CR) */
interface TraceChange {
  change_request_id: string; number: string; status: string; reason: string | null;
  requested_by: string | null; created_at: string; field_name: string | null;
  old_value: Record<string, unknown> | null; new_value: Record<string, unknown> | null;
}

interface TraceLine {
  equipment_id: string; name: string | null; part_number: string | null; match_basis: string;
  specification: {
    initial: { version_number: number; quantity: number; unit_price: number | null; specification_name: string } | null;
    current: { version_number: number; quantity: number; unit_price: number | null; specification_name: string } | null;
  } | null;
  baseline: { baseline_id: string; baseline_version: number } | null;
  changes: TraceChange[];
  unmatched_stages: string[];
}

interface TraceabilityPayload {
  project_id: string;
  lines: TraceLine[];
  unmatched: TraceLine[];
  note: string;
}

interface Health {
  overall: string;
  components: Record<string, { status: string; explanation: string; reasons: unknown[] }>;
}

interface SpecInfo {
  id: string; name: string; number: string | null; status: string;
  versions: { id: string; version_number: number; status: string; created_at: string; change_note: string | null; items_count: number }[];
}

interface Tabular {
  [k: string]: string | number | boolean | null | Record<string, unknown> | unknown[] | undefined;
}

interface IssueRow extends Tabular {
  id: string; number: string; title: string; type: string; severity: string; status: string;
  financial_impact: number | null; created_at: string;
}

interface RiskRow extends Tabular {
  id: string; title: string; category: string | null; probability: number; impact: number;
  risk_score: number | null; risk_level: string; status: string; mitigation: string | null;
}

const STAGE_LABELS: Record<string, string> = {
  SPECIFICATION: "Спецификация", PURCHASE_ORDER: "Заказ", DELIVERY: "Поставка",
  INSTALLED: "Установка",
};

export function ProjectsView({ openProjectId, onOpenProject, activeTab, onTabChange, me }: {
  openProjectId: string | null;
  onOpenProject: (id: string | null, tab?: string | null) => void;
  /** Активный таб из deep link (#/projects/<id>?tab=...) — синхронизируется извне. */
  activeTab?: string | null;
  /** Вызывается при переключении таба внутри карточки проекта. */
  onTabChange?: (tab: string) => void;
  /** Текущий пользователь — для проверки прав (привязка КП/договора). */
  me?: Me;
}) {
  const [projects, setProjects] = useState<ProjectRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [contracts, setContracts] = useState<ContractRow[] | null>(null);
  const [openContractId, setOpenContractId] = useState<string | null>(null);
  const [quoteNumbers, setQuoteNumbers] = useState<Record<string, string>>({});

  useEffect(() => {
    apiList<ProjectRow>("/projects?page_size=50")
      .then((r) => setProjects(r.rows))
      .catch((e) => setError(e instanceof Error ? e.message : "Ошибка загрузки"));
  }, []);

  // Договоры + номера КП для списка под сеткой проектов (скрывается внутри карточки проекта)
  const reloadContracts = useCallback(() => {
    apiList<ContractRow>("/contracts?page_size=50").then((r) => setContracts(r.rows)).catch(() => setContracts([]));
  }, []);
  useEffect(() => {
    if (openProjectId) return;
    reloadContracts();
    apiList<QuoteLite>("/quotes?page_size=100").then((r) => {
      const map: Record<string, string> = {};
      for (const q of r.rows) map[q.id] = q.number;
      setQuoteNumbers(map);
    }).catch(() => {});
  }, [openProjectId, reloadContracts]);

  if (openProjectId) {
    return (
      <ProjectCard
        key={openProjectId}
        projectId={openProjectId}
        onBack={() => onOpenProject(null)}
        activeTab={activeTab}
        onTabChange={onTabChange}
        me={me}
      />
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Проекты</h1>
          <p className="text-sm text-zinc-500">Проектная карточка отвечает на 11 вопросов ТЗ с трассировкой до документов</p>
        </div>
        <ExportButton resource="projects" me={me} />
      </div>
      {error && <Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert>}
      {!projects && !error && (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">{Array.from({ length: 2 }).map((_, i) => <Skeleton key={i} className="h-40" />)}</div>
      )}
      {projects && projects.length === 0 && (
        <Card>
          <CardContent className="space-y-1 p-6 text-sm text-zinc-500">
            <p>Проектов пока нет.</p>
            <p className="text-xs text-zinc-400">
              Проект появляется, когда выигранное КП переходит в договор, либо создайте его вручную через кнопку «Создать» в шапке (лид / RFQ / проект / проблема).
            </p>
          </CardContent>
        </Card>
      )}
      {/* grid-cols-1: неявная auto-колонка грида без явных base-колонок ширится по max-content
          карточек (длинные названия проектов, grid-cols-3 внутри) → переполнение на 390px */}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        {projects?.map((p) => (
          <Card key={p.id} className="cursor-pointer transition-shadow hover:shadow-md" onClick={() => onOpenProject(p.id)}>
            <CardHeader className="pb-2">
              <div className="flex items-start justify-between gap-2">
                <CardTitle className="text-base leading-snug">{p.name}</CardTitle>
                <Badge className={cn("shrink-0 border", toneBadge(p.health_status))}>{statusLabel(p.health_status)}</Badge>
              </div>
              <CardDescription>{p.number} · {statusLabel(p.status)}</CardDescription>
            </CardHeader>
            <CardContent className="space-y-3 text-sm">
              <div className="grid grid-cols-3 gap-2">
                <div>
                  <div className="text-xs text-zinc-400">Выручка (план)</div>
                  <div className="font-medium">{fmtMoney(p.planned_revenue)}</div>
                </div>
                <div>
                  <div className="text-xs text-zinc-400">Маржа (план)</div>
                  <div className="font-medium">{fmtMoney(p.planned_margin)}</div>
                </div>
                <div>
                  <div className="text-xs text-zinc-400">Срок</div>
                  <div className="font-medium">{fmtDate(p.planned_end_date)}</div>
                </div>
              </div>
              {/* flex-wrap: два nowrap-бейджа «сохранённых значений» не помещаются в строку
                  на 390px — перенос исключает горизонтальное переполнение (контент полон) */}
              <div className="flex flex-wrap gap-2">
                {p.actual_revenue != null && (
                  <Badge
                    variant="outline"
                    title="Сохранённое поле проекта (actual_revenue); не пересчитывается живым расчётом"
                  >
                    Выручка (сохранённое значение): {fmtMoney(p.actual_revenue)}
                  </Badge>
                )}
                {p.actual_margin != null && (
                  <Badge
                    variant="outline"
                    className={p.actual_margin >= (p.planned_margin ?? 0) ? "border-emerald-300 text-emerald-700" : "border-amber-300 text-amber-700"}
                    title="Сохранённое поле проекта (actual_margin, устаревший кэш): не пересчитывается по текущей формуле и может отличаться от расчёта в карточке проекта"
                  >
                    Маржа (сохранённое значение): {fmtMoney(p.actual_margin)}
                  </Badge>
                )}
              </div>
            </CardContent>
          </Card>
        ))}
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Договоры</CardTitle>
          <CardDescription>
            Заключаются из выигранных КП — реквизиты, сумма и валюта подтягиваются автоматически
          </CardDescription>
        </CardHeader>
        <CardContent className="p-0">
          {contracts === null ? (
            <div className="p-4"><Skeleton className="h-24" /></div>
          ) : contracts.length === 0 ? (
            <p className="p-4 text-sm text-zinc-500">
              Договоров пока нет. Выиграйте КП и нажмите «Создать договор» в карточке КП
              (раздел «Коммерция») или через меню «+ Создать» → Договор.
            </p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Номер</TableHead>
                  <TableHead>Название</TableHead>
                  <TableHead>КП</TableHead>
                  <TableHead>Стоимость</TableHead>
                  <TableHead>Статус</TableHead>
                  <TableHead>Дата</TableHead>
                  <TableHead>Действия</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {contracts.map((c) => (
                  <TableRow key={c.id} className="cursor-pointer transition-colors hover:bg-zinc-50"
                            onClick={() => setOpenContractId(c.id)}>
                    <TableCell className="font-medium">{c.number}</TableCell>
                    <TableCell className="max-w-xs truncate" title={c.name}>{c.name}</TableCell>
                    <TableCell className="text-xs text-zinc-500">
                      {c.quote_id ? (quoteNumbers[c.quote_id] ?? "—") : "—"}
                    </TableCell>
                    <TableCell>{fmtMoney(c.contract_value)}</TableCell>
                    <TableCell><Badge variant="outline">{statusLabel(c.status)}</Badge></TableCell>
                    <TableCell className="text-xs text-zinc-500">{fmtDate(c.contract_date)}</TableCell>
                    <TableCell onClick={(e) => e.stopPropagation()}>
                      <div className="flex items-center gap-1">
                        <Button size="sm" variant="ghost" className="h-7 px-2 text-xs"
                                onClick={() => setOpenContractId(c.id)}>
                          Карточка
                        </Button>
                        <LifecycleMenu endpoint="contracts" id={c.id} current={c.status}
                                       allowed={me ? can(me.permissions, "contract.update") : false}
                                       onChanged={reloadContracts} />
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
      {openContractId && (
        <ContractCard contractId={openContractId} me={me}
                      onOpenChange={(o) => { if (!o) { setOpenContractId(null); reloadContracts(); } }} />
      )}
    </div>
  );
}

/* ---------------- Жизненный цикл: переходы статусов проекта/договора ---------------- */
/** Зеркало workflow-машин backend (app/domain/workflows.py); сервер всё равно проверяет. */
const PROJECT_TRANSITIONS: Record<string, string[]> = {
  PLANNING: ["ACTIVE"],
  ACTIVE: ["ON_HOLD", "COMPLETED"],
  ON_HOLD: ["ACTIVE", "CANCELLED"],
};

const CONTRACT_TRANSITIONS: Record<string, string[]> = {
  DRAFT: ["INTERNAL_REVIEW"],
  INTERNAL_REVIEW: ["LEGAL_REVIEW", "DRAFT"],
  LEGAL_REVIEW: ["APPROVAL", "DRAFT"],
  APPROVAL: ["SIGNED", "DRAFT"],
  SIGNED: ["ACTIVE"],
  ACTIVE: ["COMPLETED", "CANCELLED"],
};

/** Название перехода: COMPLETED/отмена требуют пояснения пользователю. */
const LIFECYCLE_HINTS: Record<string, string> = {
  COMPLETED: "Завершить (авто-проверка готовности)",
  CANCELLED: "Отменить",
};

/* ---------------- Closure override (P0-4): типы и компоненты ---------------- */
interface ClosureBlocker {
  id: string; type: string; description: string; impact?: string | null;
}
interface ClosureStateInfo {
  workflow_status: string;
  closure_gate_status: string;
  closure_override_status: "ACTIVE" | "NONE";
  effective_state: string;
  gate?: { status: string; blockers: ClosureBlocker[]; warnings: string[]; open_shortages: number } | null;
  override?: { reason: string; financial_impact: string; schedule_impact: string | null;
               actor_role: string | null; created_at: string } | null;
}

/** Названия типов блокеров (определяются системой, closure_service.py). */
const CLOSURE_BLOCKER_LABELS: Record<string, string> = {
  SHORTAGE: "Недопоставка",
  OPEN_ISSUE: "Открытая критическая проблема",
  UNSIGNED_DOCUMENT: "Неподписанный/отсутствующий документ",
  FINANCIAL_DISCREPANCY: "Финансовое расхождение",
  OTHER_GATE: "Другой критический gate",
};

/** Диалог Override закрытия проекта (P0-4): обязательная последовательность
 *  НАРУШЕНИЕ → ПРИЧИНА (по каждому блокеру) → ВЛИЯНИЕ → ПРАВО → ПОДТВЕРЖДЕНИЕ
 *  → EXECUTION → AUDIT. Блокеры определяет backend — UI только собирает причины,
 *  влияние и подтверждение. Право closure.override проверяет backend. */
function ClosureOverrideDialog({ projectId, gate, open, onOpenChange, onOverridden }: {
  projectId: string;
  gate: { blockers: ClosureBlocker[] } | null;
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onOverridden: () => void;
}) {
  const { toast } = useToast();
  const [reason, setReason] = useState("");
  const [blockerReasons, setBlockerReasons] = useState<Record<string, string>>({});
  const [financialImpact, setFinancialImpact] = useState("");
  const [scheduleImpact, setScheduleImpact] = useState("");
  const [justification, setJustification] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const blockers = gate?.blockers ?? [];

  useEffect(() => {
    if (open) {
      setReason(""); setBlockerReasons({}); setFinancialImpact("");
      setScheduleImpact(""); setJustification(""); setConfirmed(false); setErr(null);
    }
  }, [open, projectId]);

  const allBlockersExplained = blockers.every((b) => (blockerReasons[b.id] ?? "").trim().length >= 5);
  const valid = reason.trim().length >= 10 && blockers.length > 0 && allBlockersExplained
    && financialImpact.trim().length > 0 && justification.trim().length >= 10 && confirmed;

  async function submit() {
    setBusy(true);
    setErr(null);
    try {
      await api(`/projects/${projectId}/closure-override`, {
        method: "POST",
        body: {
          reason: reason.trim(),
          blocker_reasons: blockers.map((b) => ({
            blocker_id: b.id, blocker_type: b.type,
            reason: (blockerReasons[b.id] ?? "").trim(),
          })),
          financial_impact: financialImpact.trim(),
          schedule_impact: scheduleImpact.trim() || null,
          justification: justification.trim(),
          confirm: confirmed,
        },
      });
      toast({
        title: "Проект закрыт с активным исключением",
        description: "Блокеры сохранены: ворота остаются BLOCKED, решение зафиксировано в аудите.",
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
            <ShieldAlert className="h-4 w-4 text-red-500" /> Закрытие проекта с блокерами (override)
          </DialogTitle>
          <DialogDescription>
            Осознанное завершение проекта при активных блокерах уполномоченным пользователем.
            Блокеры не исправляются и не удаляются: недопоставки, проблемы и документы остаются
            в системе, решение навсегда фиксируется в журнале override и аудите.
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={(e) => { e.preventDefault(); if (valid && !busy) void submit(); }} className="space-y-4">
          {/* 1. БЛОКЕРЫ — определены системой, не редактируются */}
          <div className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">
            <div className="font-semibold">1. Активные блокеры ({blockers.length}) — определены системой</div>
            <ul className="mt-2 space-y-1.5">
              {blockers.map((b) => (
                <li key={b.id} className="text-xs">
                  <span className="font-medium">{CLOSURE_BLOCKER_LABELS[b.type] ?? b.type}:</span> {b.description}
                  {b.impact ? <span className="block text-red-600/80">Влияние: {b.impact}</span> : null}
                </li>
              ))}
            </ul>
          </div>
          {/* 2. ПРИЧИНА общая */}
          <div className="space-y-1.5">
            <Label htmlFor={`cl-reason-${projectId}`}>2. Причина закрытия с блокерами (обязательно, от 10 символов)</Label>
            <Textarea id={`cl-reason-${projectId}`} rows={2} value={reason}
                      onChange={(e) => setReason(e.target.value)}
                      placeholder="Например: клиент принял работы фактически, остаток компенсируется отдельным соглашением" />
          </div>
          {/* 3. ПРИЧИНА по каждому блокеру */}
          <div className="space-y-2">
            <Label>3. Причина по каждому критическому блокеру (обязательно)</Label>
            {blockers.map((b, i) => (
              <div key={b.id} className="space-y-1">
                <div className="text-xs text-zinc-500">
                  {i + 1}) {CLOSURE_BLOCKER_LABELS[b.type] ?? b.type}: {b.description}
                </div>
                <Textarea id={`cl-blk-${b.id}`} rows={2} className="text-sm"
                          value={blockerReasons[b.id] ?? ""}
                          onChange={(e) => setBlockerReasons((m) => ({ ...m, [b.id]: e.target.value }))}
                          placeholder="Почему бизнес сознательно принимает этот блокер" />
              </div>
            ))}
          </div>
          {/* 4. ВЛИЯНИЕ */}
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor={`cl-fin-${projectId}`}>4a. Финансовое влияние (обязательно)</Label>
              <Input id={`cl-fin-${projectId}`} value={financialImpact}
                     onChange={(e) => setFinancialImpact(e.target.value)}
                     placeholder="Претензия к поставщику на ~65 000 ₽" />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor={`cl-sched-${projectId}`}>4b. Влияние на сроки (необязательно)</Label>
              <Input id={`cl-sched-${projectId}`} value={scheduleImpact}
                     onChange={(e) => setScheduleImpact(e.target.value)}
                     placeholder="Без влияния / гарантийные работы до 01.09" />
            </div>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor={`cl-just-${projectId}`}>Обоснование / доказательства (обязательно, от 10 символов)</Label>
            <Textarea id={`cl-just-${projectId}`} rows={2} value={justification}
                      onChange={(e) => setJustification(e.target.value)}
                      placeholder="Служебная записка, письмо клиента о приёмке, протокол комиссии" />
          </div>
          {/* 5. ПОДТВЕРЖДЕНИЕ */}
          <label className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
            <input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)}
                   className="mt-0.5 h-4 w-4 accent-amber-600" aria-label="Подтверждаю закрытие с исключением" />
            Подтверждаю: я уполномочен закрывать проект с исключением; блокеры будут сохранены,
            а решение зафиксировано в аудите и не будет удалено.
          </label>
          {err && <div className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">{err}</div>}
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy || !valid} className="bg-red-600 text-white hover:bg-red-700">
              {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              <ShieldAlert className="mr-2 h-4 w-4" /> Закрыть с исключением (override)
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** Карточка состояния закрытия (P0-4): однозначная семантика workflow/ворота/override
 *  и перечень блокеров. Блокеры не удаляются override'ом — они остаются видимыми здесь. */
function ClosureStateCard({ projectId, closure }: { projectId: string; closure: ClosureStateInfo | null }) {
  const [fetched, setFetched] = useState<ClosureStateInfo | null>(null);
  useEffect(() => {
    if (closure) return; // состояние уже пришло с dashboard — запрос не нужен
    let alive = true;
    api<ClosureStateInfo>(`/projects/${projectId}/closure-override`)
      .then((s) => { if (alive) setFetched(s); })
      .catch(() => { /* ворота недоступны — карточка не мешает обзору */ });
    return () => { alive = false; };
  }, [projectId, closure]);
  const state = closure ?? fetched;

  if (!state) return null;
  const blockers = state.gate?.blockers ?? [];
  const warnings = state.gate?.warnings ?? [];
  const blocked = state.closure_gate_status === "BLOCKED" && blockers.length > 0;
  const withException = state.effective_state === "COMPLETED_WITH_EXCEPTION";

  if (!blocked && warnings.length === 0 && !withException) {
    // READY: ворота открыты — компактная зелёная плашка
    return (
      <div className="flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50/60 px-4 py-3 text-sm text-emerald-800"
           data-testid="closure-state-card">
        <ShieldCheck className="h-4 w-4 shrink-0" aria-hidden />
        Ворота закрытия: блокеров нет — проект готов к завершению (обычный переход в статус «Завершён»).
      </div>
    );
  }

  return (
    <Card className={cn("border", withException ? "border-red-200" : "border-amber-200")}>
      <CardHeader className="pb-3">
        <CardTitle className="flex flex-wrap items-center gap-2 text-base">
          {withException ? (
            <>
              <ShieldAlert className="h-4 w-4 text-red-500" aria-hidden />
              Проект закрыт с активным исключением
            </>
          ) : (
            <>
              <AlertTriangle className="h-4 w-4 text-amber-600" aria-hidden />
              Ворота закрытия: BLOCKED
            </>
          )}
          <Badge variant="outline" className="text-[10px]"
                 data-testid="closure-effective-state">{state.effective_state}</Badge>
        </CardTitle>
        <CardDescription>
          {withException
            ? "Блокеры сохранены и не исправлены: override фиксирует осознанное решение бизнеса завершить проект."
            : "Завершение заблокировано системой до устранения блокеров (или управляемого override уполномоченным пользователем)."}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {/* Однозначная семантика состояний (аналог P0-2) */}
        <div className="flex flex-wrap gap-x-4 gap-y-1 rounded-md bg-zinc-50 px-3 py-2 text-xs text-zinc-600"
             data-testid="closure-semantics">
          <span>workflow — <span className="font-semibold">{statusLabel(state.workflow_status)}</span></span>
          <span>ворота закрытия — <span className={cn("font-semibold", blocked ? "text-red-600" : "text-emerald-600")}>{state.closure_gate_status}</span></span>
          <span>override — <span className={cn("font-semibold", state.closure_override_status === "ACTIVE" ? "text-amber-700" : "text-zinc-500")}>{state.closure_override_status}</span></span>
        </div>
        {withException && state.override && (
          <div className="rounded-md border border-red-200 bg-red-50/60 p-3 text-sm text-red-900">
            <div className="font-medium">Решение об исключении</div>
            <div className="mt-1 text-xs">Причина: {state.override.reason}</div>
            <div className="text-xs">Финансовое влияние: {state.override.financial_impact}</div>
            {state.override.schedule_impact ? <div className="text-xs">Сроковое влияние: {state.override.schedule_impact}</div> : null}
            <div className="mt-1 text-[11px] text-red-700/80">
              {state.override.actor_role ?? "—"} · {fmtDateTime(state.override.created_at)}
            </div>
          </div>
        )}
        {blockers.length > 0 && (
          <div>
            <div className="mb-1.5 text-sm font-medium">Активные блокеры ({blockers.length})</div>
            <ul className="space-y-1.5">
              {blockers.map((b) => (
                <li key={b.id}
                    className="rounded-md border border-amber-200 bg-amber-50/60 px-3 py-2 text-sm text-amber-900">
                  <span className="font-medium">{CLOSURE_BLOCKER_LABELS[b.type] ?? b.type}:</span> {b.description}
                  {b.impact ? <span className="block text-xs text-amber-700/90">Влияние: {b.impact}</span> : null}
                </li>
              ))}
            </ul>
          </div>
        )}
        {warnings.length > 0 && (
          <div className="text-xs text-zinc-500">Предупреждения (не блокируют): {warnings.slice(0, 3).join("; ")}</div>
        )}
      </CardContent>
    </Card>
  );
}

/** W13-3: зафиксированный финансовый результат закрытия (ТЗ 9.71) — срез канона
 *  на момент COMPLETED + честная пометка актуальности (stale). Расхождения не
 *  переписываются задним числом: показываются и срез, и текущий расчёт. */
function ClosureResultBlock({ projectId }: { projectId: string }) {
  const [data, setData] = useState<{
    recorded: { effective_state: string; gate_status: string; override_used: boolean;
                revenue_recognized: number; cost_current: number; margin_current: number;
                margin_percent: number; currency: string; created_at: string } | null;
    current: { revenue_recognized: number; cost_current: number;
               margin_current: number; margin_percent: number | null } | null;
    stale: boolean; stale_reason: string | null;
    state?: { effective_state: string };
  } | null>(null);

  useEffect(() => {
    let alive = true;
    api<NonNullable<typeof data>>(`/projects/${projectId}/closure-result`)
      .then((r) => { if (alive) setData(r); })
      .catch(() => { /* finance.read может отсутствовать — блок не мешает обзору */ });
    return () => { alive = false; };
  }, [projectId]);

  if (!data) return null;
  const r = data.recorded;
  if (!r && !data.stale) return null;
  const currency = r?.currency ?? "RUB";

  return (
    <Card data-testid="closure-result-block">
      <CardHeader className="pb-3">
        <CardTitle className="flex flex-wrap items-center gap-2 text-base">
          <FileCheck2 className="h-4 w-4 text-emerald-600" aria-hidden />
          Финансовый результат закрытия
          {r && <Badge variant="outline" className="text-[10px]">{r.effective_state}</Badge>}
        </CardTitle>
        <CardDescription>
          {r
            ? `Срез канона на момент закрытия · зафиксирован ${fmtDateTime(r.created_at)}${r.override_used ? " · закрытие с исключением" : ""}`
            : "Проект закрыт до включения фиксации — срез недоступен"}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {r && (
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div className="rounded-lg border p-3">
              <div className="text-xs text-zinc-500">Признанная выручка</div>
              <div className="text-lg font-bold">{fmtMoney(r.revenue_recognized, r.currency)}</div>
            </div>
            <div className="rounded-lg border p-3">
              <div className="text-xs text-zinc-500">Затраты (текущие)</div>
              <div className="text-lg font-bold">{fmtMoney(r.cost_current, r.currency)}</div>
            </div>
            <div className={cn("rounded-lg border p-3", r.margin_current < 0 ? "border-red-200 bg-red-50/40" : "")}>
              <div className="text-xs text-zinc-500">Маржа</div>
              <div className={cn("text-lg font-bold", r.margin_current < 0 && "text-red-600")}>
                {fmtMoney(r.margin_current, r.currency)}
              </div>
            </div>
            <div className="rounded-lg border p-3">
              <div className="text-xs text-zinc-500">Маржинальность</div>
              <div className="text-lg font-bold">{fmtPercent(r.margin_percent)}</div>
            </div>
          </div>
        )}
        {data.stale && data.stale_reason && (
          <div className="rounded-md border border-amber-200 bg-amber-50/60 px-3 py-2 text-xs text-amber-800">
            <AlertTriangle className="mr-1.5 inline h-3.5 w-3.5" aria-hidden />
            {data.stale_reason}
          </div>
        )}
        {data.current && r && data.stale && (
          <div className="flex flex-wrap gap-x-6 gap-y-1 rounded-md bg-zinc-50 px-3 py-2 text-xs text-zinc-600">
            <span>Актуально сейчас: выручка <span className="font-semibold">{fmtMoney(data.current.revenue_recognized, currency)}</span></span>
            <span>затраты <span className="font-semibold">{fmtMoney(data.current.cost_current, currency)}</span></span>
            <span>маржа <span className={cn("font-semibold", data.current.margin_current < 0 && "text-red-600")}>{fmtMoney(data.current.margin_current, currency)}</span></span>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function LifecycleMenu({ endpoint, id, current, onChanged, allowed }: {
  endpoint: "projects" | "contracts";
  id: string;
  current: string;
  onChanged: () => void;
  /** Есть ли у пользователя право на переход (project.update / contract.update). */
  allowed: boolean;
}) {
  const { toast } = useToast();
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const [closureGate, setClosureGate] = useState<{ blockers: ClosureBlocker[] } | null>(null);
  const targets = (endpoint === "projects" ? PROJECT_TRANSITIONS : CONTRACT_TRANSITIONS)[current] ?? [];
  if (!allowed || targets.length === 0) return null;

  async function doTransition(to: string, why?: string) {
    setBusy(true);
    try {
      const res = await api<{ gate?: { readiness?: string; warnings?: string[]; overall?: number | null } | null }>(
        `/${endpoint}/${id}/transition`, { method: "POST", body: { to_status: to, reason: why || null } });
      const gate = res?.gate;
      toast({
        title: `Статус: ${statusLabel(current)} → ${statusLabel(to)}`,
        description: gate?.readiness
          ? (gate.readiness === "READY_WITH_WARNINGS"
              ? `Проверка готовности: пройдена с предупреждениями — ${(gate.warnings ?? []).slice(0, 2).join("; ")}`
              : `Проверка готовности к сдаче: ${statusLabel(gate.readiness)}`)
          : undefined,
      });
      onChanged();
    } catch (e) {
      toast({ title: "Переход не выполнен", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally {
      setBusy(false);
    }
  }

  /** P0-4: при закрытии проекта сначала спрашиваем живые ворота (backend — единый
   *  источник): есть блокеры → диалог override; нет — обычный переход. */
  async function onProjectCompleteClick() {
    setBusy(true);
    try {
      const st = await api<ClosureStateInfo>(`/projects/${id}/closure-override`);
      const blockers = st.gate?.blockers ?? [];
      if (st.closure_gate_status === "BLOCKED" && blockers.length > 0) {
        setClosureGate({ blockers });
      } else {
        await doTransition("COMPLETED");
      }
    } catch (e) {
      toast({ title: "Ворота закрытия недоступны", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally {
      setBusy(false);
    }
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
          {targets.map((t) => (
            <DropdownMenuItem key={t}
                              onClick={() => {
                                if (t === "CANCELLED") { setReason(""); setPending(t); }
                                else if (endpoint === "projects" && t === "COMPLETED") { void onProjectCompleteClick(); }
                                else void doTransition(t);
                              }}>
              {LIFECYCLE_HINTS[t] ?? statusLabel(t)}
            </DropdownMenuItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>
      {endpoint === "projects" && (
        <ClosureOverrideDialog projectId={id} gate={closureGate} open={closureGate !== null}
                               onOpenChange={(o) => { if (!o) setClosureGate(null); }}
                               onOverridden={onChanged} />
      )}
      <Dialog open={pending !== null} onOpenChange={(o) => { if (!busy && !o) setPending(null); }}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Отмена {endpoint === "projects" ? "проекта" : "договора"}</DialogTitle>
            <DialogDescription>
              Статус станет терминальным — вернуть его обратно нельзя. Зафиксируйте основание:
              оно сохранится в аудите и таймлайне.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-1.5">
            <Label htmlFor={`cancel-reason-${id}`}>Основание</Label>
            <Textarea id={`cancel-reason-${id}`} rows={3} value={reason} onChange={(e) => setReason(e.target.value)}
                      placeholder="Например: решение клиента, расторжение по соглашению сторон" />
          </div>
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" disabled={busy} onClick={() => setPending(null)}>Отмена</Button>
            <Button type="button" variant="destructive" disabled={busy}
                    onClick={async () => { const target = pending; setPending(null); if (target) await doTransition(target, reason.trim() || undefined); }}>
              {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              Подтвердить отмену
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

function ProjectCard({ projectId, onBack, activeTab, onTabChange, me }: {
  projectId: string;
  onBack: () => void;
  activeTab?: string | null;
  onTabChange?: (tab: string) => void;
  me?: Me;
}) {
  // Таб контролируется извне (deep linking: #/projects/<id>?tab=...) — без локального дублирующего состояния.
  // R-06-015 (ТЗ 6.16): ровно 17 вкладок Project Workspace. mc-hash.ts PROJECT_TABS (B1, не расширяем)
  // содержит прежние 12 id — новые табы (contract/baseline/tasks/as-built/handover/ai) и слитые
  // changes/discussion работают как локальные: deep-link ?tab=<новый> после перезагрузки мягко
  // вернёт «Обзор», внутри сессии таб и changeProjectTab работают полностью.
  // Legacy-алиасы: health/timeline слиты во вкладку Project Truth.
  const tab = resolveProjectTab(activeTab);
  const [project, setProject] = useState<ProjectRow | null>(null);
  const [dashboard, setDashboard] = useState<{
    financial: { revenue: number; cost: number; margin: number; kind?: string; revenue_prepayments?: number; actual_margin?: number; warnings?: { type: string; note?: string }[] };
    equipment: Record<string, number>;
    critical_issues: number;
    documents_missing: string[];
    closure?: ClosureStateInfo | null;
  } | null>(null);
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(() => {
    (async () => {
      try {
        const dash = await api<{
          project: ProjectRow & { health?: string };
          financial: { revenue: number; cost: number; margin: number };
          equipment: Record<string, number>;
          critical_issues: number;
          documents_missing: string[];
          closure?: ClosureStateInfo | null;
        }>(`/projects/${projectId}/dashboard`);
        // API возвращает ключ "health" — нормализуем в health_status
        setProject({ ...dash.project, health_status: dash.project.health ?? dash.project.health_status ?? "UNKNOWN" });
        setDashboard(dash);
      } catch (e) {
        setError(e instanceof Error ? e.message : "Ошибка загрузки проекта");
      }
    })();
  }, [projectId]);

  useEffect(() => { reload(); }, [reload]);

  if (error) {
    return (
      <div className="space-y-4">
        <Button variant="ghost" size="sm" onClick={onBack}><ArrowLeft className="mr-1 h-4 w-4" /> Назад</Button>
        <Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert>
      </div>
    );
  }
  if (!project || !dashboard) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-8 w-64" />
        <Skeleton className="h-40" />
        <Skeleton className="h-96" />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div>
        <Button variant="ghost" size="sm" onClick={onBack} className="mb-2 -ml-2">
          <ArrowLeft className="mr-1 h-4 w-4" /> Все проекты
        </Button>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="flex flex-wrap items-center gap-2 text-2xl font-bold tracking-tight">
              {project.name}
              {/* R-06-058: пообъектная ссылка #/projects/<id> */}
              <CopyLinkButton entity="projects" id={projectId} label="Проект" />
            </h1>
            <p className="text-sm text-zinc-500">
              {project.number} · {statusLabel(project.status)} · срок {fmtDate(project.planned_end_date)}
            </p>
          </div>
          {/* flex-wrap: на мобильном кнопка/бейджи переносятся, а не растягивают тело (P0-7 E2E) */}
          <div className="flex flex-wrap items-center justify-end gap-2">
            <HandoverCheckButton projectId={projectId} me={me} />
            {dashboard.closure?.effective_state === "COMPLETED_WITH_EXCEPTION" && (
              <Badge className="border-red-300 bg-red-50 px-3 py-1 text-red-700" data-testid="closure-exception-badge">
                <ShieldAlert className="mr-1 h-4 w-4" /> Закрыт с исключением
              </Badge>
            )}
            <LifecycleMenu endpoint="projects" id={projectId} current={project.status}
                           allowed={me ? can(me.permissions, "project.update") : false}
                           onChanged={reload} />
            <Badge className={cn("border px-3 py-1", toneBadge(project.health_status))}>
              <ShieldCheck className="mr-1 h-4 w-4" /> Health: {statusLabel(project.health_status)}
            </Badge>
          </div>
        </div>
      </div>

      <Tabs value={tab} onValueChange={(v) => onTabChange?.(v)} className="space-y-4">
        {/* R-06-015 (ТЗ 6.16): 17 вкладок Project Workspace в порядке ТЗ */}
        <TabsList className="flex h-auto flex-wrap justify-start gap-1">
          <TabsTrigger value="overview">Обзор</TabsTrigger>
          <TabsTrigger value="truth">Project Truth</TabsTrigger>
          <TabsTrigger value="contract">Договор</TabsTrigger>
          <TabsTrigger value="baseline">Baseline</TabsTrigger>
          <TabsTrigger value="specs">Спецификации</TabsTrigger>
          <TabsTrigger value="documents">Документы</TabsTrigger>
          <TabsTrigger value="changes">Изменения</TabsTrigger>
          <TabsTrigger value="procurement">Закупка</TabsTrigger>
          <TabsTrigger value="supply">Поставки</TabsTrigger>
          <TabsTrigger value="execution">Исполнение</TabsTrigger>
          <TabsTrigger value="finance">Финансы</TabsTrigger>
          <TabsTrigger value="issues">Проблемы</TabsTrigger>
          <TabsTrigger value="risks">Риски</TabsTrigger>
          <TabsTrigger value="tasks">Задачи</TabsTrigger>
          <TabsTrigger value="as-built">As-Built</TabsTrigger>
          <TabsTrigger value="handover">Сдача</TabsTrigger>
          <TabsTrigger value="ai">AI-анализ</TabsTrigger>
        </TabsList>

        <TabsContent value="overview" className="space-y-4">
          <ClosureStateCard projectId={projectId} closure={dashboard.closure ?? null} />
          <ClosureResultBlock projectId={projectId} />
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <KpiCard label="Выручка (факт)" value={fmtMoney(dashboard.financial.revenue)} />
            <KpiCard label="Затраты" value={fmtMoney(dashboard.financial.cost)} />
            <KpiCard label="Маржа (текущая оценка)" value={fmtMoney(dashboard.financial.margin)}
                     hint={marginKindTitle()}
                     accent={dashboard.financial.margin >= 0 ? "text-emerald-600" : "text-red-600"} />
            <KpiCard label="Критические проблемы" value={String(dashboard.critical_issues)}
                     accent={dashboard.critical_issues > 0 ? "text-red-600" : "text-emerald-600"} />
          </div>
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader><CardTitle className="text-base">Оборудование: сводка</CardTitle></CardHeader>
              <CardContent>
                <div className="grid grid-cols-3 gap-3 text-sm">
                  {[
                    ["Согласовано", dashboard.equipment.agreed],
                    ["Заказано", dashboard.equipment.ordered],
                    ["Поставлено", dashboard.equipment.delivered],
                    ["Установлено", dashboard.equipment.installed],
                    ["Принято", dashboard.equipment.approved],
                    ["Дефицит", dashboard.equipment.shortage],
                  ].map(([label, value]) => (
                    <div key={String(label)} className="rounded-lg border p-3">
                      <div className="text-xs text-zinc-500">{String(label)}</div>
                      <div className={cn("text-xl font-semibold", label === "Дефицит" && Number(value) > 0 && "text-red-600")}>
                        {fmtNum(value)}
                      </div>
                    </div>
                  ))}
                </div>
              </CardContent>
            </Card>
            <Card>
              <CardHeader>
                <CardTitle className="text-base">Документы проекта</CardTitle>
                <CardDescription>Обязательные: договор, спецификация, акт, as-built</CardDescription>
              </CardHeader>
              <CardContent>
                {dashboard.documents_missing.length === 0 ? (
                  <div className="flex items-center gap-2 text-sm text-emerald-600">
                    <ShieldCheck className="h-4 w-4" /> Все обязательные документы на месте
                  </div>
                ) : (
                  <div className="space-y-2 text-sm">
                    <div className="text-amber-700">Отсутствуют:</div>
                    <ul className="list-inside list-disc text-zinc-600">
                      {dashboard.documents_missing.map((d) => <li key={d}>{d}</li>)}
                    </ul>
                  </div>
                )}
                {project.description && <p className="mt-4 text-sm text-zinc-500">{project.description}</p>}
              </CardContent>
            </Card>
          </div>
          {/* Обсуждение проекта (бывший локальный таб discussion, R-06-015): внизу «Обзора» */}
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Обсуждение</CardTitle>
              <CardDescription>Комментарии команды по проекту</CardDescription>
            </CardHeader>
            <CardContent>
              <CommentThread entityType="project" entityId={projectId} />
            </CardContent>
          </Card>
        </TabsContent>

        {/* Project Truth (ТЗ 6.18): измерения Truth + состояние (Health, слит из legacy-таба) + Timeline (ТЗ 6.19) */}
        <TabsContent value="truth" className="space-y-4">
          <TruthTab projectId={projectId} me={me} onTabChange={onTabChange} />
          <HealthTab projectId={projectId} />
          <div id="truth-timeline">
            <TimelineTab projectId={projectId} />
          </div>
        </TabsContent>
        {/* Contract (ТЗ 6.16): привязка сделки КП → Договор (панель перенесена из «Обзора») */}
        <TabsContent value="contract" className="space-y-4">
          <DealLinkCard
            projectId={projectId}
            quoteId={project.quote_id ?? null}
            contractId={project.contract_id ?? null}
            me={me}
            onChanged={reload}
          />
        </TabsContent>
        <TabsContent value="baseline"><BaselineTab projectId={projectId} me={me} /></TabsContent>
        <TabsContent value="specs"><SpecsTab projectId={projectId} me={me} /></TabsContent>
        <TabsContent value="documents"><DocumentsTab projectId={projectId} me={me} /></TabsContent>
        <TabsContent value="changes"><ChangesTab projectId={projectId} me={me} /></TabsContent>
        <TabsContent value="procurement"><ProcurementTab projectId={projectId} /></TabsContent>
        <TabsContent value="supply"><SupplyTab projectId={projectId} /></TabsContent>
        <TabsContent value="execution"><ExecutionTab projectId={projectId} /></TabsContent>
        <TabsContent value="finance"><FinanceTab projectId={projectId} me={me} /></TabsContent>
        <TabsContent value="issues"><IssuesTab projectId={projectId} /></TabsContent>
        <TabsContent value="risks"><RisksTab projectId={projectId} /></TabsContent>
        <TabsContent value="tasks"><TasksTab projectId={projectId} /></TabsContent>
        <TabsContent value="as-built"><AsBuiltTab projectId={projectId} me={me} /></TabsContent>
        <TabsContent value="handover"><HandoverTab projectId={projectId} me={me} /></TabsContent>
        <TabsContent value="ai"><AiAnalysisTab projectId={projectId} me={me} /></TabsContent>
      </Tabs>
    </div>
  );
}

/* ---------------- Сделка: КП → Договор ---------------- */
/** Привязка проекта к сделке: КП → Договор (сквозная цепочка, ТЗ 4.20). */
function DealLinkCard({ projectId, quoteId, contractId, me, onChanged }: {
  projectId: string;
  quoteId: string | null;
  contractId: string | null;
  me?: Me;
  onChanged: () => void;
}) {
  const { toast } = useToast();
  const [quote, setQuote] = useState<QuoteLite | null>(null);
  const [contract, setContract] = useState<ContractRow | null>(null);
  const [wonQuotes, setWonQuotes] = useState<QuoteLite[]>([]);
  const [selected, setSelected] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const [contractFor, setContractFor] = useState<QuoteLite | null>(null);
  const [openContractId, setOpenContractId] = useState<string | null>(null);

  const canLink = me ? can(me.permissions, "project.update") : false;
  const canCreateContract = me ? can(me.permissions, "contract.create") : false;
  const canTransitionContract = me ? can(me.permissions, "contract.update") : false;

  const load = useCallback(() => {
    if (quoteId) {
      api<QuoteLite>(`/quotes/${quoteId}`).then(setQuote).catch(() => setQuote(null));
    } else {
      setQuote(null);
      apiList<QuoteLite>("/quotes?status=WON&page_size=100").then((r) => setWonQuotes(r.rows)).catch(() => setWonQuotes([]));
    }
    if (contractId) {
      api<ContractRow>(`/contracts/${contractId}`).then(setContract).catch(() => setContract(null));
    } else {
      setContract(null);
    }
  }, [quoteId, contractId]);
  useEffect(() => { load(); }, [load]);

  async function patch(body: Record<string, unknown>, okMsg: string) {
    setBusy(true);
    try {
      await api(`/projects/${projectId}`, { method: "PATCH", body });
      toast({ title: okMsg });
      onChanged();
    } catch (e) {
      toast({ title: "Не удалось обновить привязку", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-base">Сделка: КП → Договор</CardTitle>
        <CardDescription>Сквозная цепочка: выигранное КП → договор → этот проект</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        {quote ? (
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="outline" className="max-w-full truncate">
              <span className="font-medium">КП {quote.number}</span>
              {quote.title ? <span className="ml-1 text-zinc-500">· {quote.title}</span> : null}
              <span className="ml-1 text-zinc-500">· {statusLabel(quote.status)}</span>
            </Badge>
            {canLink && (
              <Button size="sm" variant="ghost" className="h-7 px-2 text-xs" disabled={busy}
                      onClick={() => patch({ quote_id: null }, "КП отвязано")}>
                Отвязать
              </Button>
            )}
          </div>
        ) : (
          <div className="flex flex-wrap items-end gap-2">
            <div className="min-w-56 flex-1 space-y-1">
              <Label className="text-xs text-zinc-500">Привязать выигранное КП</Label>
              <Select value={selected} onValueChange={setSelected} disabled={!canLink}>
                <SelectTrigger aria-label="Выигранное КП">
                  <SelectValue placeholder="Выберите КП в статусе «Выиграно»" />
                </SelectTrigger>
                <SelectContent>
                  {wonQuotes.length === 0 && <SelectItem value="__empty" disabled>Нет выигранных КП</SelectItem>}
                  {wonQuotes.map((q) => (
                    <SelectItem key={q.id} value={q.id}>{q.number}{q.title ? ` · ${q.title}` : ""}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <Button size="sm" variant="outline" disabled={!canLink || !selected || selected === "__empty" || busy}
                    onClick={() => patch({ quote_id: selected }, "КП привязано к проекту")}>
              Привязать
            </Button>
          </div>
        )}
        {contract ? (
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="outline" className="max-w-full truncate">
              <span className="font-medium">Договор {contract.number}</span>
              <span className="ml-1 text-zinc-500">· {contract.name}</span>
            </Badge>
            <Badge variant="outline">{statusLabel(contract.status)}</Badge>
            <span className="text-xs text-zinc-500">{fmtMoney(contract.contract_value)} · {fmtDate(contract.contract_date)}</span>
            {/* C-3: карточка договора — статусы/версии/сверка с утверждённым КП/отклонения */}
            <Button size="sm" variant="ghost" className="h-7 px-2 text-xs"
                    onClick={() => setOpenContractId(contract.id)}>
              Карточка договора
            </Button>
            <LifecycleMenu endpoint="contracts" id={contract.id} current={contract.status}
                           allowed={canTransitionContract} onChanged={load} />
          </div>
        ) : quote ? (
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs text-zinc-500">Договор не заключён.</span>
            {quote.status === "WON" && canCreateContract && (
              <Button size="sm" variant="outline" className="h-7 text-xs"
                      onClick={() => setContractFor(quote)}>
                <FileText className="mr-1 h-3 w-3" /> Создать договор из КП
              </Button>
            )}
          </div>
        ) : (
          <p className="text-xs text-zinc-400">
            Привяжите выигранное КП — тогда договор можно заключить прямо отсюда, а сумма и клиент подтянутся автоматически.
          </p>
        )}
        {contractFor && (
          <ContractDialog
            open
            onOpenChange={(o) => { if (!o) setContractFor(null); }}
            initialQuote={{ id: contractFor.id, number: contractFor.number, title: contractFor.title ?? "", total: contractFor.total }}
            onCreated={(r) => {
              setContractFor(null);
              toast({ title: `Договор ${r.number} создан`, description: "Привязываем к проекту…" });
              void patch({ contract_id: r.id }, "Договор привязан к проекту");
            }}
          />
        )}
        {openContractId && (
          <ContractCard contractId={openContractId} me={me}
                        onOpenChange={(o) => { if (!o) { setOpenContractId(null); load(); } }} />
        )}
      </CardContent>
    </Card>
  );
}

function KpiCard({ label, value, accent, hint }: { label: string; value: string; accent?: string; hint?: string }) {
  return (
    <Card>
      <CardContent className="p-4">
        <div className="text-xs text-zinc-500" title={hint}>{label}</div>
        <div className={cn("mt-1 text-xl font-semibold", accent)}>{value}</div>
      </CardContent>
    </Card>
  );
}

/* ---------------- Baseline (ТЗ 4.21, 10.30-10.31; вкладка R-06-015) ---------------- */
/** Строка GET /projects/{id}/baselines (W15-B2: отличать от BaselineRow в ChangesTab-блоке ниже). */
interface WorkspaceBaselineRow {
  id: string; version_number: number; status: string;
  approved_at: string | null; created_at: string | null;
}
interface BaselineVsCurrent {
  baseline: { id: string; version_number: number; approved_at: string | null; notes: string | null };
  current: { current_spec_version: string | null };
  lines: { equipment_id: string | null; name: string | null; baseline_qty: number | null;
           current_qty: number | null; qty_delta: number | null; status: string }[];
  lines_summary: { total: number; changed: number };
  deal: { baseline_value: number | null; current_value: number; delta: number | null };
  open_changes: { id: string; number: string; title: string; type: string; status: string;
                  financial_impact: number | null; schedule_impact_days: number | null }[];
  limitations: string[];
}

const BASELINE_LINE_STATUS: Record<string, { label: string; cls: string }> = {
  ADDED: { label: "Добавлено", cls: "border-sky-300 text-sky-700" },
  REMOVED: { label: "Убрано", cls: "border-red-300 text-red-700" },
  INCREASED: { label: "Увеличено", cls: "border-emerald-300 text-emerald-700" },
  DECREASED: { label: "Уменьшено", cls: "border-amber-300 text-amber-700" },
  UNCHANGED: { label: "Без изменений", cls: "" },
};

function BaselineTab({ projectId, me }: { projectId: string; me?: Me }) {
  const { toast } = useToast();
  const [baselines, setBaselines] = useState<WorkspaceBaselineRow[] | null>(null);
  const [vs, setVs] = useState<BaselineVsCurrent | null>(null);
  // vsErr — сервер 422 «Утверждённый baseline отсутствует» — честная подсказка вместо пустоты
  const [vsErr, setVsErr] = useState<string | null>(null);
  const [notes, setNotes] = useState("");
  const [busy, setBusy] = useState(false);
  const canManage = me ? can(me.permissions, "project.update") : false;

  const load = useCallback(() => {
    api<BaselineRow[]>(`/projects/${projectId}/baselines`).then(setBaselines).catch(() => setBaselines([]));
    api<BaselineVsCurrent>(`/projects/${projectId}/baseline-vs-current`)
      .then((r) => { setVs(r); setVsErr(null); })
      .catch((e) => { setVs(null); setVsErr(e instanceof Error ? e.message : "Сравнение недоступно"); });
  }, [projectId]);
  useEffect(() => { load(); }, [load]);

  async function create() {
    setBusy(true);
    try {
      const r = await api<{ id: string; version_number: number }>(`/projects/${projectId}/baselines`, {
        method: "POST", body: { notes: notes.trim() || null },
      });
      toast({ title: `Baseline v${r.version_number} создан (черновик)`, description: "Утвердите его — после утверждения он становится неизменяемым (ТЗ 5.23)" });
      setNotes("");
      load();
    } catch (e) {
      toast({ title: "Baseline не создан", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally { setBusy(false); }
  }

  async function approve(id: string, version: number) {
    setBusy(true);
    try {
      await api(`/baselines/${id}/approve`, { method: "POST" });
      toast({ title: `Baseline v${version} утверждён`, description: "Изменения — только через Change Request (ТЗ 10.30-10.31)" });
      load();
    } catch (e) {
      toast({ title: "Утверждение не выполнено", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally { setBusy(false); }
  }

  if (!baselines) return <Skeleton className="h-64" />;
  const hasApproved = baselines.some((b) => b.status === "APPROVED");

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader className="flex flex-row items-start justify-between space-y-0">
          <div>
            <CardTitle className="text-base">Baseline проекта</CardTitle>
            <CardDescription>
              Контрольная версия (объёмы и стоимость договора); после утверждения неизменяема — изменения через Change Request
            </CardDescription>
          </div>
          {canManage && !hasApproved && (
            <div className="flex items-end gap-2">
              <div className="space-y-1">
                <Label htmlFor="baseline-notes" className="text-xs text-zinc-500">Заметка (необязательно)</Label>
                <Input id="baseline-notes" value={notes} onChange={(e) => setNotes(e.target.value)}
                       placeholder="Почему фиксируем baseline сейчас" className="w-64" />
              </div>
              <Button size="sm" onClick={() => void create()} disabled={busy}>
                {busy ? <Loader2 className="mr-1.5 h-4 w-4 animate-spin" /> : <Plus className="mr-1.5 h-4 w-4" />}
                Зафиксировать baseline
              </Button>
            </div>
          )}
        </CardHeader>
        <CardContent className="space-y-2">
          {baselines.length === 0 && (
            <p className="py-3 text-sm text-zinc-400">
              Baseline ещё не фиксировался{canManage ? " — зафиксируйте первый из текущего состояния проекта" : ""}
            </p>
          )}
          {baselines.map((b) => (
            <div key={b.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border p-3">
              <div>
                <div className="text-sm font-medium">v{b.version_number}</div>
                <div className="text-xs text-zinc-500">
                  создан {fmtDate(b.created_at)}{b.approved_at ? ` · утверждён ${fmtDate(b.approved_at)}` : ""}
                </div>
              </div>
              <div className="flex items-center gap-2">
                <Badge variant="outline" className={toneBadge(b.status)}>{statusLabel(b.status)}</Badge>
                {canManage && b.status !== "APPROVED" && (
                  <Button size="sm" variant="outline" disabled={busy}
                          onClick={() => void approve(b.id, b.version_number)}>
                    <Check className="mr-1.5 h-4 w-4" /> Утвердить
                  </Button>
                )}
              </div>
            </div>
          ))}
        </CardContent>
      </Card>

      {vs && (
        <Card>
          <CardHeader>
            <CardTitle className="flex flex-wrap items-center gap-2 text-base">
              <GitCompare className="h-4 w-4" /> Baseline v{vs.baseline.version_number} vs текущее состояние
            </CardTitle>
            <CardDescription>
              Изменено позиций: {vs.lines_summary.changed} из {vs.lines_summary.total}
              {vs.current.current_spec_version ? ` · текущая спецификация: v${vs.current.current_spec_version}` : ""}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
              <div className="rounded-lg border p-3"><div className="text-xs text-zinc-500">Baseline договора</div><div className="font-semibold">{vs.deal.baseline_value != null ? fmtMoney(vs.deal.baseline_value) : "—"}</div></div>
              <div className="rounded-lg border p-3"><div className="text-xs text-zinc-500">Текущая оценка</div><div className="font-semibold">{fmtMoney(vs.deal.current_value)}</div></div>
              <div className="rounded-lg border p-3"><div className="text-xs text-zinc-500">Δ стоимости</div><div className={cn("font-semibold", (vs.deal.delta ?? 0) < 0 && "text-red-600")}>{vs.deal.delta != null ? fmtMoney(vs.deal.delta) : "—"}</div></div>
              <div className="rounded-lg border p-3"><div className="text-xs text-zinc-500">Открытых CR</div><div className="font-semibold">{vs.open_changes.length}</div></div>
            </div>
            <ScrollArea className="max-h-80">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Позиция</TableHead>
                    <TableHead className="text-right">Baseline</TableHead>
                    <TableHead className="text-right">Текущая</TableHead>
                    <TableHead className="text-right">Δ</TableHead>
                    <TableHead>Статус</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {vs.lines.map((l) => {
                    const st = BASELINE_LINE_STATUS[l.status] ?? { label: l.status, cls: "" };
                    return (
                      <TableRow key={l.equipment_id ?? l.name ?? l.status}>
                        <TableCell className="max-w-64 truncate" title={l.name ?? undefined}>{l.name ?? "—"}</TableCell>
                        <TableCell className="text-right">{l.baseline_qty != null ? fmtNum(l.baseline_qty) : "—"}</TableCell>
                        <TableCell className="text-right">{l.current_qty != null ? fmtNum(l.current_qty) : "—"}</TableCell>
                        <TableCell className={cn("text-right", (l.qty_delta ?? 0) < 0 && "text-red-600")}>{l.qty_delta != null ? fmtNum(l.qty_delta) : "—"}</TableCell>
                        <TableCell><Badge variant="outline" className={st.cls}>{st.label}</Badge></TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </ScrollArea>
            {vs.open_changes.length > 0 && (
              <div className="space-y-1.5">
                <div className="text-sm font-semibold">Несведённые изменения (открытые CR)</div>
                {vs.open_changes.map((c) => (
                  <div key={c.id} className="flex flex-wrap items-center justify-between gap-2 rounded border border-amber-200 bg-amber-50/60 px-3 py-2 text-sm">
                    <span>{c.number} · {c.title}</span>
                    <span className="text-xs text-zinc-600">
                      {c.financial_impact != null ? `влияние ${fmtMoney(c.financial_impact)}` : ""}
                      {c.schedule_impact_days ? `${c.financial_impact != null ? " · " : ""}${c.schedule_impact_days} дн.` : ""}
                    </span>
                  </div>
                ))}
              </div>
            )}
            {vs.limitations.map((lim) => (
              <p key={lim} className="text-xs text-zinc-400">Ограничение: {lim}</p>
            ))}
          </CardContent>
        </Card>
      )}
      {!vs && vsErr && (
        <Alert className="border-amber-300 bg-amber-50">
          <AlertDescription className="text-sm">Сравнение с baseline недоступно: {vsErr}</AlertDescription>
        </Alert>
      )}
    </div>
  );
}

/* ---------------- Задачи проекта (ТЗ 9.58; вкладка R-06-015) ---------------- */
interface ProjectTaskRow {
  id: string; title: string; status: string; priority: string; due_date: string | null;
  work_package_id: string | null;
}

function TasksTab({ projectId }: { projectId: string }) {
  const [tasks, setTasks] = useState<ProjectTaskRow[] | null>(null);
  useEffect(() => {
    apiList<ProjectTaskRow>(`/tasks?project_id=${projectId}&page_size=50`)
      .then((r) => setTasks(r.rows)).catch(() => setTasks([]));
  }, [projectId]);
  if (!tasks) return <Skeleton className="h-64" />;
  const open = tasks.filter((t) => !["DONE", "CANCELLED"].includes(t.status)).length;
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Задачи проекта</CardTitle>
        <CardDescription>
          Задачи проекта (Автоматическая генерация задач и ручные); всего: {tasks.length} · открытых: {open}.
          Полный реестр с созданием — в разделе «Исполнение».
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {tasks.length === 0 && (
          <div className="py-6 text-center text-sm text-zinc-400">Задач по проекту нет</div>
        )}
        {tasks.map((t) => (
          <div key={t.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border p-3">
            <div className="min-w-0">
              <div className="truncate text-sm font-medium">{t.title}</div>
              <div className="text-xs text-zinc-500">
                Приоритет: {statusLabel(t.priority)}{t.due_date ? ` · срок ${fmtDate(t.due_date)}` : ""}
                {t.work_package_id ? ` · пакет ${t.work_package_id.slice(0, 8)}…` : ""}
              </div>
            </div>
            <div className="flex items-center gap-2">
              <Badge variant="outline" className={severityBadge(t.priority)}>{statusLabel(t.priority)}</Badge>
              <Badge variant="outline" className={toneBadge(t.status)}>{statusLabel(t.status)}</Badge>
            </div>
          </div>
        ))}
      </CardContent>
    </Card>
  );
}

/* ---------------- As-Built (ТЗ 6.29; вкладка R-06-015) ---------------- */
interface ProjectAsBuiltRow {
  id: string; status: string; checked_at: string | null; document_id: string | null;
  approved_at?: string | null; approved_by?: string | null;
  conflict_summary?: { conflicts?: { type?: string; item?: string; message?: string }[];
                       summary?: Record<string, number> } | null;
}

const PROJECT_AB_LABELS: Record<string, string> = {
  RECEIVED: "Получено", CHECKED: "Сверено", CONFLICT: "Конфликт", APPROVED: "Утверждено",
};

function AsBuiltTab({ projectId, me }: { projectId: string; me?: Me }) {
  const { toast } = useToast();
  const [rows, setRows] = useState<ProjectAsBuiltRow[] | null>(null);
  const [busy, setBusy] = useState(false);
  // ai.run есть не у всех: кнопка AI-сверки показывается только с правом (честно)
  const canAi = me ? can(me.permissions, "ai.run") : false;

  const load = useCallback(() => {
    apiList<ProjectAsBuiltRow>(`/as-built-documents?project_id=${projectId}&page_size=50`)
      .then((r) => setRows(r.rows)).catch(() => setRows([]));
  }, [projectId]);
  useEffect(() => { load(); }, [load]);

  async function runAiCheck() {
    setBusy(true);
    try {
      const r = await api<{ job_id: string; status: string }>(`/projects/${projectId}/as-built-analysis`, { method: "POST" });
      toast({
        title: "AI-сверка as-built поставлена в очередь",
        description: `Job ${r.job_id.slice(0, 8)}… — результат придёт в уведомления и Timeline проекта`,
      });
    } catch (e) {
      toast({ title: "AI-сверка не запущена", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally { setBusy(false); }
  }

  if (!rows) return <Skeleton className="h-64" />;
  const conflicts = rows.filter((r) => r.status === "CONFLICT").length;

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader className="flex flex-row items-start justify-between space-y-0">
          <div>
            <CardTitle className="text-base">As-Built Control</CardTitle>
            <CardDescription>
              Сверка: спецификация vs установленное оборудование vs исполнительная документация (ТЗ 6.29)
              {conflicts > 0 ? ` · конфликтных: ${conflicts}` : ""}
            </CardDescription>
          </div>
          {canAi && (
            <Button size="sm" variant="outline" onClick={() => void runAiCheck()} disabled={busy}>
              {busy ? <Loader2 className="mr-1.5 h-4 w-4 animate-spin" /> : <Play className="mr-1.5 h-4 w-4" />}
              AI-сверка as-built
            </Button>
          )}
        </CardHeader>
        <CardContent className="p-0">
          {rows.length === 0 ? (
            <div className="flex flex-col items-center gap-2 px-6 py-10 text-center">
              <FileCheck2 className="h-8 w-8 text-zinc-300" />
              <p className="text-sm text-zinc-500">Исполнительная документация не зарегистрирована</p>
              <p className="text-xs text-zinc-400">
                Загрузите as-built документ во вкладке «Документы» (тип «Исполнительная (as-built)») и проведите сверку
              </p>
            </div>
          ) : (
            <ScrollArea className="max-h-96">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Статус сверки</TableHead>
                    <TableHead>Сверено</TableHead>
                    <TableHead>Расхождения</TableHead>
                    <TableHead>Документ</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {rows.map((r) => (
                    <TableRow key={r.id}>
                      <TableCell>
                        <Badge variant="outline" className={cn(toneBadge(r.status === "CONFLICT" ? "FAILED" : r.status === "APPROVED" ? "APPROVED" : "INSTALLED"))}>
                          {PROJECT_AB_LABELS[r.status] ?? statusLabel(r.status)}
                        </Badge>
                      </TableCell>
                      <TableCell className="text-xs text-zinc-500">{r.checked_at ? fmtDateTime(r.checked_at) : "—"}</TableCell>
                      <TableCell className="text-xs">
                        {r.conflict_summary?.conflicts && r.conflict_summary.conflicts.length > 0 ? (
                          <span className="text-red-600">
                            {r.conflict_summary.conflicts.slice(0, 2).map((c) => c.item || c.type).filter(Boolean).join(", ")}
                            {r.conflict_summary.conflicts.length > 2 ? ` +${r.conflict_summary.conflicts.length - 2}` : ""}
                          </span>
                        ) : r.status === "CONFLICT" ? "есть" : "—"}
                      </TableCell>
                      <TableCell className="text-xs text-zinc-500">
                        {r.document_id ? `doc ${r.document_id.slice(0, 8)}…` : "—"}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </ScrollArea>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

/* ---------------- Сдача (Handover, ТЗ 6.16/10.45; вкладка R-06-015) ---------------- */
function HandoverTab({ projectId, me }: { projectId: string; me?: Me }) {
  // Проверка готовности к сдаче (панель перенесена из заголовка карточки; право project.update)
  const canRun = me ? can(me.permissions, "project.update") : false;
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Готовность к сдаче проекта</CardTitle>
        <CardDescription>
          Комплексная проверка по категориям: оборудование, документы, работы, согласования, проблемы, финансы.
          Пороги: Готово ≥80 · Замечания ≥60 · ниже — Критично.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {canRun ? (
          <HandoverCheckButton projectId={projectId} me={me} />
        ) : (
          <p className="text-sm text-zinc-500">
            Проверка запускается пользователями с правом project.update. Обратитесь к менеджеру проекта —
            результат появится здесь после запуска.
          </p>
        )}
        <p className="text-xs text-zinc-400">
          Блокеры сдачи показываются в диалоге результата; критические блокеры требуется закрыть до ворот закрытия проекта.
        </p>
      </CardContent>
    </Card>
  );
}

/* ---------------- AI Analysis (ТЗ 6.16/6.41; вкладка R-06-015) ---------------- */
function AiAnalysisTab({ projectId, me }: { projectId: string; me?: Me }) {
  const { toast } = useToast();
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const canAi = me ? can(me.permissions, "ai.run") : false;

  async function run(kind: "audit" | "as-built") {
    setBusyKey(kind);
    try {
      const r = kind === "audit"
        ? await api<{ job_id: string }>(`/projects/${projectId}/run-audit`, { method: "POST" })
        : await api<{ job_id: string }>(`/projects/${projectId}/as-built-analysis`, { method: "POST" });
      toast({
        title: kind === "audit" ? "AI-аудит проекта поставлен в очередь" : "AI-сверка as-built поставлена в очередь",
        description: `Job ${r.job_id.slice(0, 8)}… (202) — результат придёт в уведомления и Timeline проекта`,
      });
    } catch (e) {
      toast({ title: "Запуск не выполнен", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally { setBusyKey(null); }
  }

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle className="text-base">AI Analysis</CardTitle>
          <CardDescription>
            AI-агенты проекта: аудит состояния и сверка исполнительной документации (ТЗ 6.41, 10.45).
            Запуск ставит job в очередь AI — результат асинхронный.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          {canAi ? (
            <div className="flex flex-wrap gap-2">
              <Button size="sm" onClick={() => void run("audit")} disabled={busyKey !== null}>
                {busyKey === "audit" ? <Loader2 className="mr-1.5 h-4 w-4 animate-spin" /> : <Play className="mr-1.5 h-4 w-4" />}
                Запустить AI-аудит проекта
              </Button>
              <Button size="sm" variant="outline" onClick={() => void run("as-built")} disabled={busyKey !== null}>
                {busyKey === "as-built" ? <Loader2 className="mr-1.5 h-4 w-4 animate-spin" /> : <FileCheck2 className="mr-1.5 h-4 w-4" />}
                AI-сверка as-built
              </Button>
            </div>
          ) : (
            <p className="text-sm text-zinc-500">
              Запуск AI-анализа требует права ai.run. Состояние проекта сейчас — во вкладке «Project Truth» (Health),
              сверка as-built — во вкладке «As-Built».
            </p>
          )}
          <div className="rounded-lg border bg-zinc-50 p-3 text-xs text-zinc-500">
            <div className="font-semibold text-zinc-600">Где появляется результат</div>
            <div>· Уведомления (колокольчик) — по завершении job;</div>
            <div>· Timeline проекта — событие AI-анализа;</div>
            <div>· Раздел «AI-ассистент» — диалоговые вопросы по проекту.</div>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}

/* ---------------- Project Truth ---------------- */
function TruthTab({ projectId, me, onTabChange }: { projectId: string; me?: Me; onTabChange?: (tab: string) => void }) {
  const [truth, setTruth] = useState<TruthSummary | null>(null);
  const [snaps, setSnaps] = useState<TruthSnapshotsPayload | null>(null);
  const [trace, setTrace] = useState<TraceabilityPayload | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [writeNote, setWriteNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [resolveFor, setResolveFor] = useState<TruthConflict | null>(null);
  const [chosenSource, setChosenSource] = useState<string>("");
  const [reason, setReason] = useState("");
  // R-06-017: фильтр измерений «Все | Оборудование | Документы | Деньги | Сроки»
  type Dimension = "all" | "equipment" | "documents" | "money" | "schedule";
  const [dimension, setDimension] = useState<Dimension>("all");
  const { toast } = useToast();
  const canWrite = me ? can(me.permissions, "project.update") : false;

  const DIMENSIONS: { key: Dimension; label: string }[] = [
    { key: "all", label: "Все" }, { key: "equipment", label: "Оборудование" },
    { key: "documents", label: "Документы" }, { key: "money", label: "Деньги" },
    { key: "schedule", label: "Сроки" },
  ];

  const load = useCallback(() => {
    api<TruthSummary>(`/projects/${projectId}/truth`).then(setTruth)
      .catch((e) => setErr(e instanceof Error ? e.message : "Ошибка"));
    // FINALIZATION §3: история снимков и трассировка — отдельные чтения; недоступность
    // (backend ещё не перезапущен после обновления) не ломает основную вкладку.
    api<TruthSnapshotsPayload>(`/projects/${projectId}/truth/snapshots`).then(setSnaps)
      .catch(() => setSnaps(null));
    api<TraceabilityPayload>(`/projects/${projectId}/truth/traceability`).then(setTrace)
      .catch(() => setTrace(null));
  }, [projectId]);
  useEffect(load, [load]);

  async function saveSnapshot() {
    setBusy(true);
    setWriteNote(null);
    try {
      const r = await api<{ created: boolean; snapshot: TruthSnapshot }>(
        `/projects/${projectId}/truth/snapshots`, { method: "POST" });
      toast({
        title: r.created ? `Снимок v${r.snapshot.snapshot_version} зафиксирован` : "Состояние не изменилось",
        description: r.created
          ? `Отпечаток ${r.snapshot.fingerprint ?? "—"} · конфликтов: ${r.snapshot.conflicts_count}`
          : "Идемпотентность: снимок с тем же отпечатком уже в истории",
      });
      load();
    } catch (e) {
      setWriteNote(e instanceof Error ? e.message : "Ошибка");
    } finally {
      setBusy(false);
    }
  }

  async function resolveConflict() {
    if (!resolveFor?.conflict_id || !chosenSource) return;
    setBusy(true);
    try {
      const r = await api<{ created: boolean }>(
        `/projects/${projectId}/truth/conflicts/${resolveFor.conflict_id}/resolve`,
        { method: "POST", body: { chosen_source_type: chosenSource, reason } });
      toast({
        title: r.created ? "Решение зафиксировано (RESOLVED_BY_USER)" : "Решение уже зафиксировано",
        description: "Исходные документы не изменены; решение и история сохранены в аудите.",
      });
      setResolveFor(null);
      setChosenSource("");
      setReason("");
      load();
    } catch (e) {
      toast({
        title: "Разрешение не выполнено",
        description: e instanceof Error ? e.message : "Ошибка",
        variant: "destructive",
      });
    } finally {
      setBusy(false);
    }
  }

  if (err) return <Alert variant="destructive"><AlertDescription>{err}</AlertDescription></Alert>;
  if (!truth) return <Skeleton className="h-96" />;

  const traceByEquipment = new Map<string, TraceLine>();
  (trace?.lines ?? []).forEach((tl) => traceByEquipment.set(tl.equipment_id, tl));
  const unmatched = trace?.unmatched ?? [];

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <CardTitle className="text-base">Производная модель по каждой позиции</CardTitle>
              <CardDescription>
                Baseline → Согл. → Заказ. → Пост. → Устан. → Принято. Lineage до документа — под таблицей.
              </CardDescription>
            </div>
            <div className="flex items-center gap-2">
              {truth.baseline && (
                <Badge variant="outline" className="text-xs">
                  Baseline v{truth.baseline.version_number} ({truth.baseline.status})
                </Badge>
              )}
              <Button variant="outline" size="sm" onClick={saveSnapshot} disabled={busy || !canWrite}
                title={canWrite ? "Явная фиксация снимка Project Truth" : "Требуется право project.update"}>
                <ClipboardCheck className="mr-1 h-4 w-4" /> Сохранить снимок
              </Button>
            </div>
          </div>
        </CardHeader>
        <CardContent>
          {/* R-06-017: фильтр измерений Truth — «Все|Оборудование|Документы|Деньги|Сроки» */}
          <div className="mb-4 flex flex-wrap items-center gap-1.5" role="group" aria-label="Фильтр измерений Project Truth">
            {DIMENSIONS.map((d) => (
              <button key={d.key} type="button" onClick={() => setDimension(d.key)} aria-pressed={dimension === d.key}
                      className={cn("cursor-pointer rounded-full border px-3 py-1 text-xs font-medium transition-colors",
                        dimension === d.key
                          ? "border-zinc-900 bg-zinc-900 text-white"
                          : "border-zinc-200 bg-white text-zinc-600 hover:bg-zinc-100")}>
                {d.label}
              </button>
            ))}
          </div>
          <div className="space-y-6">
            {/* Измерение «Деньги»: финансовая сводка Truth */}
            {(dimension === "all" || dimension === "money") && (
              <div className="grid grid-cols-3 gap-3 text-sm">
                <div className="rounded-lg border p-3"><div className="text-xs text-zinc-500">Выручка (канон)</div><div className="font-semibold">{fmtMoney(truth.financial.revenue)}</div></div>
                <div className="rounded-lg border p-3"><div className="text-xs text-zinc-500">Затраты</div><div className="font-semibold">{fmtMoney(truth.financial.cost)}</div></div>
                <div className="rounded-lg border p-3"><div className="text-xs text-zinc-500">Маржа</div><div className={cn("font-semibold", truth.financial.margin < 0 && "text-red-600")}>{fmtMoney(truth.financial.margin)}</div></div>
              </div>
            )}
            {/* Измерение «Сроки»: открытые проблемы/риски (сроковые следствия — в карточках Issues/Риски) */}
            {(dimension === "all" || dimension === "schedule") && (
              <div className="flex flex-wrap items-center gap-2 text-sm">
                <Badge variant="outline" className={cn(truth.open_issues > 0 && "border-amber-300 text-amber-700")}>Открытых проблем: {truth.open_issues}</Badge>
                <Badge variant="outline" className={cn(truth.open_risks > 0 && "border-amber-300 text-amber-700")}>Открытых рисков: {truth.open_risks}</Badge>
                {onTabChange && (
                  <>
                    {/* R-06-015: Timeline слит в Project Truth — скролл к секции Timeline */}
                    <Button size="sm" variant="ghost" className="h-7 text-xs"
                            onClick={() => document.getElementById("truth-timeline")?.scrollIntoView({ behavior: "smooth", block: "start" })}>Timeline →</Button>
                    <Button size="sm" variant="ghost" className="h-7 text-xs" onClick={() => onTabChange("issues")}>Проблемы →</Button>
                  </>
                )}
              </div>
            )}
            {/* Измерение «Документы»: обязательные документы + as-built сводка */}
            {(dimension === "all" || dimension === "documents") && (
              <div className="space-y-2 text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  {truth.documents_missing.length === 0 ? (
                    <Badge variant="outline" className="border-emerald-200 text-emerald-700">Обязательные документы на месте</Badge>
                  ) : (
                    <>
                      <span className="text-xs font-semibold text-zinc-500">Отсутствуют:</span>
                      {truth.documents_missing.map((d) => <Badge key={d} variant="outline" className="border-amber-300 text-amber-700">{d}</Badge>)}
                    </>
                  )}
                </div>
                {truth.as_built && truth.as_built.documents > 0 && (
                  <div className="flex flex-wrap items-center gap-2 text-xs text-zinc-600">
                    <span className="text-xs font-semibold text-zinc-500">As-built:</span>
                    <Badge variant="outline" className="text-xs">документов: {truth.as_built.documents}</Badge>
                    <Badge variant="outline" className="border-sky-200 text-xs text-sky-700">сверено: {truth.as_built.checked}</Badge>
                    <Badge variant="outline" className="border-emerald-200 text-xs text-emerald-700">утверждено: {truth.as_built.approved}</Badge>
                    {truth.as_built.conflict > 0 && (
                      <Badge variant="outline" className="border-amber-300 text-xs text-amber-700">с расхождениями: {truth.as_built.conflict}</Badge>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>
          {/* Типы значений (FINALIZATION §6): подтверждённый факт / расчёт / решение */}
          <div className="mb-4 flex flex-wrap items-center gap-2 text-xs text-zinc-500">
            <span>Типы значений:</span>
            <Badge variant="outline" className="bg-emerald-50 text-emerald-700">подтверждённый факт (источник APPROVED/SIGNED)</Badge>
            <Badge variant="outline" className="bg-zinc-50 text-zinc-600">расчётное (Σ по позициям канона)</Badge>
            <Badge variant="outline" className="bg-amber-50 text-amber-700">неразрешённый конфликт</Badge>
            <Badge variant="outline" className="bg-sky-50 text-sky-700">решение пользователя</Badge>
          </div>
          {writeNote && (
            <Alert className="mb-4 border-amber-300 bg-amber-50">
              <AlertDescription className="text-sm">
                Фиксация снимка недоступна: {writeNote}. Функция активируется после штатного
                перезапуска backend (новые эндпоинты разворачиваются при старте).
              </AlertDescription>
            </Alert>
          )}
          {/* MASTER SPEC S1 (ТЗ 40 ч.2): сводка as-built — измерение Truth */}
          {truth.as_built && truth.as_built.documents > 0 && (
            <div className="mb-5 flex flex-wrap items-center gap-2 text-xs text-zinc-600">
              <span className="text-xs font-semibold text-zinc-500">As-built:</span>
              <Badge variant="outline" className="text-xs">документов: {truth.as_built.documents}</Badge>
              <Badge variant="outline" className="border-sky-200 text-xs text-sky-700">сверено: {truth.as_built.checked}</Badge>
              <Badge variant="outline" className="border-emerald-200 text-xs text-emerald-700">утверждено: {truth.as_built.approved}</Badge>
              {truth.as_built.conflict > 0 && (
                <Badge variant="outline" className="border-amber-300 text-xs text-amber-700">
                  с расхождениями: {truth.as_built.conflict}
                </Badge>
              )}
              {truth.as_built.items_deviation > 0 && (
                <span className="text-xs text-amber-700">позиций с расхождением: {truth.as_built.items_deviation}</span>
              )}
            </div>
          )}
          {/* P1-3: конфликты источников — измерение «Деньги» (или «Все») */}
          {(dimension === "all" || dimension === "money") && !!truth.conflicts?.length && (
            <div className="mb-5 space-y-3">
              {truth.conflicts.map((c, i) => (
                <Alert key={c.conflict_id ?? i} className={cn(
                  c.resolution_status === "RESOLVED_BY_USER"
                    ? "border-sky-300 bg-sky-50" : "border-amber-300 bg-amber-50")}>
                  <AlertDescription>
                    <div className="space-y-2 text-sm">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge variant="outline"
                          className={c.resolution_status === "RESOLVED_BY_USER"
                            ? "bg-sky-100 text-sky-700" : "bg-amber-100 text-amber-800"}>
                          {c.resolution_status === "RESOLVED_BY_USER" ? "Решение пользователя" : "Неразрешённый конфликт"}
                        </Badge>
                        {c.conflict_id && <span className="font-mono text-xs text-zinc-500">{c.conflict_id}</span>}
                      </div>
                      <div className="grid gap-2 sm:grid-cols-2">
                        {[c.source_a, c.source_b].map((s) => (
                          <div key={s.source_type} className={cn(
                            "rounded-md border p-2.5",
                            s.source_type === c.resolution?.chosen_source_type
                              ? "border-sky-300 bg-sky-50" : "bg-white/60")}>
                            <div className="flex items-center justify-between gap-2">
                              <span className="font-medium text-zinc-700">{s.label}</span>
                              {s.status && <Badge variant="outline" className="text-[10px]">{s.status}</Badge>}
                            </div>
                            <div className="mt-1 text-lg font-semibold text-zinc-900">{fmtMoney(s.value)}</div>
                            <div className="text-xs text-zinc-500">
                              Источник: {s.source_ref} · приоритет (ранг {s.rank})
                              {s.recorded_at && ` · от ${fmtDate(s.recorded_at)}`}
                            </div>
                            <div className="mt-1 text-[11px] text-zinc-400">
                              Тип значения: подтверждённый факт источника
                            </div>
                          </div>
                        ))}
                      </div>
                      <div className="text-zinc-600">
                        Основание приоритета: {c.priority}. Авторитетное значение (расчётное, выбрано по
                        корпоративному правилу): {fmtMoney(c.authoritative_value ?? c.source_a.value)}.
                      </div>
                      <div className="text-zinc-600">Влияние: {c.impact}</div>
                      {c.resolution ? (
                        <div className="rounded-md border border-sky-200 bg-sky-50 p-2.5 text-sm">
                          <div className="font-medium text-sky-800">Решение пользователя</div>
                          <div className="mt-1 text-zinc-700">
                            Выбран источник: <b>{c.resolution.chosen_source_type}</b>
                            {c.resolution.chosen_source_ref && ` (${c.resolution.chosen_source_ref})`}
                            {" · "}значение {fmtMoney(c.resolution.chosen_value)}
                          </div>
                          <div className="text-zinc-600">Основание: {c.resolution.reason}</div>
                          <div className="text-xs text-zinc-500">
                            {c.resolution.resolved_by_label || c.resolution.resolved_by || "—"} ·{" "}
                            {fmtDateTime(c.resolution.resolved_at)}
                            {c.resolution.snapshot_id && ` · снимок: ${c.resolution.snapshot_id.slice(0, 8)}…`}
                          </div>
                          <div className="mt-1 text-xs text-zinc-500">
                            Исходные документы не изменены. Новое расхождение создаст новый конфликт.
                          </div>
                        </div>
                      ) : (
                        <>
                          <div className="font-medium text-zinc-700">Действие: {c.action_required}</div>
                          {canWrite && (
                            <Button size="sm" variant="outline"
                              onClick={() => { setResolveFor(c); setChosenSource(c.source_a.source_type); setReason(""); }}>
                              Разрешить конфликт…
                            </Button>
                          )}
                        </>
                      )}
                    </div>
                  </AlertDescription>
                </Alert>
              ))}
            </div>
          )}
          {/* Измерение «Оборудование»: цепочка qty по позициям (или «Все») */}
          {(dimension === "all" || dimension === "equipment") && (
          <ScrollArea className="max-h-[32rem]">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Позиция</TableHead>
                  <TableHead className="text-right">Баз. план</TableHead>
                  <TableHead className="text-right">Согл.</TableHead>
                  <TableHead className="text-right">Заказ.</TableHead>
                  <TableHead className="text-right">Пост.</TableHead>
                  <TableHead className="text-right">Устан.</TableHead>
                  <TableHead className="text-right">Принято</TableHead>
                  <TableHead className="text-right">Дефицит</TableHead>
                  {/* R-06-018: колонки UNKNOWN и AT RISK (at_risk из API truth) */}
                  <TableHead className="text-right" title="Позиции с риском (at_risk из Truth)">At Risk</TableHead>
                  <TableHead title="UNKNOWN: нет доказанной связи (UNMATCHED/без equipment_id)">Unknown</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {truth.lines.map((l) => {
                  const unknown = !l.equipment_id || (l.match_basis != null && l.match_basis !== "EQUIPMENT_ID" && l.match_basis !== "PART_NUMBER");
                  return (
                  <TableRow key={l.key}>
                    <TableCell>
                      <div className="font-medium">{l.name}</div>
                      <div className="text-xs text-zinc-400">{l.manufacturer} · {l.key}</div>
                      {l.match_basis && l.match_basis !== "EQUIPMENT_ID" && (
                        <Badge variant="outline" className="mt-1 text-[10px] text-amber-700">
                          связь: {l.match_basis === "PART_NUMBER" ? "по артикулу" : "нет доказанной связи (UNMATCHED)"}
                        </Badge>
                      )}
                    </TableCell>
                    <TableCell className={cn("text-right", (l.planned ?? 0) > 0 ? "" : "text-zinc-300")}>
                      {fmtNum(l.planned)}
                    </TableCell>
                    <TableCell className="text-right">{fmtNum(l.agreed)}</TableCell>
                    <TableCell className="text-right">{fmtNum(l.ordered)}</TableCell>
                    <TableCell className="text-right">{fmtNum(l.delivered)}</TableCell>
                    <TableCell className="text-right">{fmtNum(l.installed)}</TableCell>
                    <TableCell className="text-right">{fmtNum(l.approved)}</TableCell>
                    <TableCell className={cn("text-right font-semibold", l.shortage > 0 ? "text-red-600" : "text-emerald-600")}>
                      {fmtNum(l.shortage)}
                    </TableCell>
                    <TableCell className={cn("text-right", l.at_risk > 0 ? "font-semibold text-red-600" : "text-zinc-300")}>
                      {fmtNum(l.at_risk)}
                    </TableCell>
                    <TableCell>
                      {unknown ? (
                        <Badge variant="outline" className="border-zinc-300 bg-zinc-50 text-[10px] text-zinc-500">UNKNOWN</Badge>
                      ) : (
                        <span className="text-xs text-zinc-300">—</span>
                      )}
                    </TableCell>
                  </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </ScrollArea>
          )}

          {(dimension === "all" || dimension === "equipment") && (
          <div className="mt-6 space-y-4">
            <div className="text-sm font-semibold">Lineage по позициям</div>
            {truth.lines.map((l) => {
              const tl = l.equipment_id ? traceByEquipment.get(l.equipment_id) : undefined;
              const changes = tl?.changes ?? [];
              return (
                <div key={`lin-${l.key}`} className="rounded-lg border p-4">
                  <div className="mb-2 text-sm font-medium">{l.name} <span className="text-xs text-zinc-400">({l.key})</span></div>
                  <div className="flex flex-wrap gap-2">
                    {l.lineage.map((step, i) => (
                      <button key={i} type="button"
                              onClick={() => {
                                // R-06-019: drill-down по этапу lineage → вкладка раздела
                                const stageTab: Record<string, string> = {
                                  SPECIFICATION: "specs", PURCHASE_ORDER: "procurement",
                                  DELIVERY: "supply", INSTALLED: "execution",
                                };
                                onTabChange?.(stageTab[step.stage] ?? "documents");
                              }}
                              title={`Открыть этап в разделе (ref: ${step.ref})`}
                              className="flex cursor-pointer items-center gap-1.5 rounded-md bg-zinc-100 px-2.5 py-1.5 text-xs transition-colors hover:bg-zinc-200">
                        <FileText className="h-3 w-3 text-zinc-400" />
                        <span className="font-medium">{STAGE_LABELS[step.stage] ?? step.stage}</span>
                        <span className="text-zinc-500">{step.ref} · {fmtNum(step.qty)}</span>
                        {i < l.lineage.length - 1 && <ArrowRightSmall />}
                      </button>
                    ))}
                  </div>
                  {/* R-06-019: сквозной drill-down строки Truth — Timeline/Документы/Проблемы/Финансы */}
                  {onTabChange && (
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {/* R-06-015: Timeline слит в Project Truth — скролл к секции Timeline */}
                      <Button size="sm" variant="ghost" className="h-7 text-xs"
                              onClick={() => document.getElementById("truth-timeline")?.scrollIntoView({ behavior: "smooth", block: "start" })}>Timeline</Button>
                      <Button size="sm" variant="ghost" className="h-7 text-xs" onClick={() => onTabChange("documents")}>Документы</Button>
                      <Button size="sm" variant="ghost" className="h-7 text-xs" onClick={() => onTabChange("issues")}>Проблемы</Button>
                      <Button size="sm" variant="ghost" className="h-7 text-xs" onClick={() => onTabChange("finance")}>Финансы</Button>
                    </div>
                  )}
                  {/* FINALIZATION §5: baseline vs current + old→new */}
                  {(tl?.specification?.initial || tl?.specification?.current) && (
                    <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-zinc-600">
                      {tl?.specification?.initial && (
                        <span className="rounded bg-zinc-100 px-2 py-1">
                          Исходно (v{tl.specification.initial.version_number}): {fmtNum(tl.specification.initial.quantity)}
                          {tl.specification.initial.unit_price != null && ` × ${fmtMoney(tl.specification.initial.unit_price)}`}
                        </span>
                      )}
                      {tl?.specification?.current && (
                        <span className="rounded bg-zinc-100 px-2 py-1">
                          Текущая (v{tl.specification.current.version_number}): {fmtNum(tl.specification.current.quantity)}
                          {tl.specification.current.unit_price != null && ` × ${fmtMoney(tl.specification.current.unit_price)}`}
                        </span>
                      )}
                    </div>
                  )}
                  {changes.map((ch) => (
                    <div key={ch.change_request_id + (ch.field_name ?? "")} className="mt-2 rounded-md border border-sky-100 bg-sky-50/60 p-2.5 text-xs">
                      <div className="font-medium text-sky-800">
                        Изменение {ch.number} ({ch.status}) · {ch.field_name ?? "—"}
                      </div>
                      <div className="mt-1 flex flex-wrap items-center gap-2 text-zinc-700">
                        <span className="rounded bg-white px-1.5 py-0.5 line-through decoration-zinc-400">
                          было: {JSON.stringify(ch.old_value ?? {})}
                        </span>
                        <ArrowRightSmall />
                        <span className="rounded bg-white px-1.5 py-0.5 font-medium">
                          стало: {JSON.stringify(ch.new_value ?? {})}
                        </span>
                      </div>
                      {ch.reason && <div className="mt-1 text-zinc-500">Причина: {ch.reason}</div>}
                      <div className="mt-1 text-zinc-400">
                        {ch.requested_by ? `автор: ${ch.requested_by.slice(0, 8)}… · ` : ""}
                        {fmtDateTime(ch.created_at)}
                      </div>
                    </div>
                  ))}
                </div>
              );
            })}
          </div>
          )}

          {/* FINALIZATION §5: недоказанные связи — честный UNMATCHED (измерение «Оборудование») */}
          {(dimension === "all" || dimension === "equipment") && !!unmatched.length && (
            <div className="mt-6 rounded-lg border border-amber-200 bg-amber-50 p-4">
              <div className="text-sm font-medium text-amber-800">
                UNMATCHED: позиции закупки/поставки без связи со спецификацией ({unmatched.length})
              </div>
              <ul className="mt-2 list-inside list-disc text-xs text-zinc-600">
                {unmatched.map((u) => (
                  <li key={u.equipment_id}>
                    {u.name ?? u.equipment_id}{u.part_number ? ` · ${u.part_number}` : ""} —
                    этапы: {u.unmatched_stages.join(", ") || "—"}; подстановка по названию/цене запрещена
                  </li>
                ))}
              </ul>
            </div>
          )}
        </CardContent>
      </Card>

      {/* FINALIZATION §3: история снимков (append-only) */}
      {snaps && (
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-base">История снимков Project Truth</CardTitle>
            <CardDescription>
              Append-only: снимок создаётся явной фиксацией; повторная фиксация неизменившегося
              состояния дубль не создаёт. Решения конфликтов — в общем журнале.
            </CardDescription>
          </CardHeader>
          <CardContent>
            {snaps.snapshots.length === 0 ? (
              <div className="text-sm text-zinc-500">Снимков ещё нет — зафиксируйте первое состояние кнопкой выше.</div>
            ) : (
              <ScrollArea className="max-h-72">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Версия</TableHead>
                      <TableHead>Отпечаток</TableHead>
                      <TableHead className="text-right">Конфликтов</TableHead>
                      <TableHead>Автор</TableHead>
                      <TableHead>Время</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {snaps.snapshots.map((s) => (
                      <TableRow key={s.id}>
                        <TableCell className="font-medium">v{s.snapshot_version}</TableCell>
                        <TableCell className="font-mono text-xs text-zinc-500">{s.fingerprint}</TableCell>
                        <TableCell className="text-right">{s.conflicts_count}</TableCell>
                        <TableCell className="text-xs text-zinc-500">{s.generated_by?.slice(0, 8) ?? "—"}</TableCell>
                        <TableCell className="text-xs text-zinc-500">{fmtDateTime(s.created_at)}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </ScrollArea>
            )}
            {!!snaps.resolutions.length && (
              <div className="mt-4 space-y-2">
                <div className="text-sm font-medium">Решения конфликтов (журнал)</div>
                {snaps.resolutions.map((r) => (
                  <div key={r.id} className="rounded-md border p-2.5 text-xs">
                    <span className="font-mono text-zinc-500">{r.conflict_id}</span> → выбран{" "}
                    <b>{r.chosen_source_type}</b> ({fmtMoney(r.chosen_value)}) · {r.reason} ·{" "}
                    {r.resolved_by_label || r.resolved_by || "—"} · {fmtDateTime(r.resolved_at)}
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>
      )}

      {/* FINALIZATION §4: явное разрешение конфликта пользователем */}
      <Dialog open={!!resolveFor} onOpenChange={(o) => !o && setResolveFor(null)}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>Разрешение конфликта источников</DialogTitle>
            <DialogDescription>
              Выберите источник, принимаемый за основу сверки. Решение не переписывает исходные
              документы и не меняет финансовый канон; основание, автор и время сохраняются в аудите.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-4">
            <div className="space-y-2">
              <Label>Источник</Label>
              <Select value={chosenSource} onValueChange={setChosenSource}>
                <SelectTrigger><SelectValue placeholder="Выберите источник" /></SelectTrigger>
                <SelectContent>
                  {[resolveFor?.source_a, resolveFor?.source_b].filter(Boolean).map((s) => (
                    <SelectItem key={s!.source_type} value={s!.source_type}>
                      {s!.label} ({s!.source_ref}) = {fmtMoney(s!.value)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-2">
              <Label>Основание решения (обязательно)</Label>
              <Textarea value={reason} onChange={(e) => setReason(e.target.value)}
                placeholder="Например: спецификация v3 утверждена заказчиком, договор требует изменения" rows={3} />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setResolveFor(null)}>Отмена</Button>
            <Button onClick={resolveConflict} disabled={busy || !chosenSource || reason.trim().length < 5}>
              Зафиксировать решение
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function ArrowRightSmall() {
  return <span className="text-zinc-300">→</span>;
}

/* ---------------- Health ---------------- */
function HealthTab({ projectId }: { projectId: string }) {
  // R-06-015: Health слит во вкладку Project Truth; кнопка AI-аудита переехала во вкладку «AI-анализ».
  const [health, setHealth] = useState<Health | null>(null);

  const load = useCallback(() => {
    api<Health>(`/projects/${projectId}/health`).then(setHealth).catch(() => {});
  }, [projectId]);
  useEffect(load, [load]);

  if (!health) return <Skeleton className="h-96" />;
  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <Badge className={cn("border px-3 py-1 text-sm", toneBadge(health.overall))}>
          Общий статус: {statusLabel(health.overall)}
        </Badge>
      </div>
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {Object.entries(health.components).map(([dim, comp]) => (
          <Card key={dim}>
            <CardHeader className="pb-2">
              <div className="flex items-center justify-between">
                <CardTitle className="text-sm">{HEALTH_DIMENSION_LABELS[dim] ?? dim}</CardTitle>
                <span className={cn("h-2.5 w-2.5 rounded-full",
                  comp.status === "HEALTHY" ? "bg-emerald-500" :
                  comp.status === "WARNING" ? "bg-amber-500" :
                  comp.status === "CRITICAL" ? "bg-red-500" : "bg-zinc-300")} />
              </div>
            </CardHeader>
            <CardContent>
              <Badge variant="outline" className={toneBadge(comp.status)}>{statusLabel(comp.status)}</Badge>
              <p className="mt-2 text-xs leading-relaxed text-zinc-500">{comp.explanation}</p>
            </CardContent>
          </Card>
        ))}
      </div>
    </div>
  );
}

/* ---------------- Спецификации ---------------- */
type SpecItemRow = { id: string; line_number: number; name: string; part_number: string | null; quantity: number; unit: string | null; unit_price: number | null };
type DiffRow = { change_type: string; name?: string; field_name: string | null; old_value: Record<string, unknown> | null; new_value: Record<string, unknown> | null; financial_impact: number | null };

function SpecsTab({ projectId, me }: { projectId: string; me?: Me }) {
  const [specs, setSpecs] = useState<SpecInfo[] | null>(null);
  const [items, setItems] = useState<Record<string, SpecItemRow[]>>({});
  const [diff, setDiff] = useState<DiffRow[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  // W13-4 (E2E-разрыв 5): легальные UI-точки создания спецификации и версии с позициями
  const [createOpen, setCreateOpen] = useState(false);
  const [versionFor, setVersionFor] = useState<SpecInfo | null>(null);
  const canSpecCreate = !!me && can(me.permissions, "specification.create");
  const canSpecUpdate = !!me && can(me.permissions, "specification.update");

  function reload() {
    api<SpecInfo[]>(`/projects/${projectId}/specifications`).then(setSpecs)
      .catch((e) => setErr(e instanceof Error ? e.message : "Ошибка"));
  }

  useEffect(() => {
    reload();
  }, [projectId]);

  async function loadItems(v: { id: string; version_number: number }) {
    if (items[v.id]) return;
    try {
      const rows = await api<typeof items[string]>(`/specifications/${v.id}/items`);
      setItems((prev) => ({ ...prev, [v.id]: rows }));
    } catch { /* ignore */ }
  }

  async function compare(from: string, to: string) {
    try {
      const d = await api<DiffRow[]>(`/specifications/compare?from_id=${from}&to_id=${to}`);
      setDiff(d);
    } catch { /* ignore */ }
  }

  async function approveVersion(v: { id: string; version_number: number; status: string }) {
    if (v.status === "APPROVED") return;
    try {
      await api(`/specification-versions/${v.id}/approve`, { method: "POST" });
      const rows = await api<SpecInfo[]>(`/projects/${projectId}/specifications`);
      setSpecs(rows);
    } catch { /* ignore */ }
  }

  if (err) return <Alert variant="destructive"><AlertDescription>{err}</AlertDescription></Alert>;
  if (!specs) return <Skeleton className="h-96" />;

  return (
    <div className="space-y-6">
      {/* W13-4: создание спецификации (E2E-разрыв 5) — право specification.create */}
      {canSpecCreate && (
        <div className="flex justify-end">
          <Button size="sm" onClick={() => setCreateOpen(true)}>
            <Plus className="h-3.5 w-3.5" /> Создать спецификацию
          </Button>
        </div>
      )}
      {specs.length === 0 && (
        <p className="text-sm text-zinc-500">
          Спецификаций нет. Создайте первую — версии фиксируются, diff сохраняется автоматически,
          покрытие потребностей Demand Engine строится по текущей версии.
        </p>
      )}
      {specs.map((spec) => (
        <Card key={spec.id}>
          <CardHeader>
            <CardTitle className="text-base">{spec.name} <span className="text-sm font-normal text-zinc-400">{spec.number}</span></CardTitle>
            <CardDescription>Версии: любое изменение — новая версия, diff сохраняется автоматически</CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="flex flex-wrap items-center gap-2">
              {spec.versions.map((v) => (
                <Button key={v.id} variant="outline" size="sm" onClick={() => loadItems(v)}>
                  v{v.version_number} · {statusLabel(v.status)} · {v.items_count} поз.
                </Button>
              ))}
              {canSpecUpdate && (
                <Button key="new-version" size="sm" variant="secondary"
                        title="Новая версия: прежние не переписываются, diff сохранится"
                        onClick={() => setVersionFor(spec)}>
                  <Plus className="mr-1 h-4 w-4" /> Новая версия
                </Button>
              )}
              {spec.versions.filter((v) => v.status !== "APPROVED").map((v) => (
                <Button key={`apr-${v.id}`} size="sm" variant="secondary"
                        title="Утвердить версию — она станет «согласованием» в Project Truth"
                        onClick={() => approveVersion(v)}>
                  <CheckCircle2 className="mr-1 h-4 w-4" />
                  Утвердить v{v.version_number}
                </Button>
              ))}
              {spec.versions.length >= 2 && (
                <Button size="sm" variant="secondary"
                        onClick={() => compare(spec.versions[0].id, spec.versions[spec.versions.length - 1].id)}>
                  <GitCompare className="mr-1 h-4 w-4" />
                  Сравнить v{spec.versions[0].version_number} → v{spec.versions[spec.versions.length - 1].version_number}
                </Button>
              )}
            </div>

            {spec.versions.map((v) => items[v.id] && (
              <div key={v.id} className="rounded-lg border">
                <div className="border-b bg-zinc-50 px-4 py-2 text-sm font-medium">
                  v{v.version_number} {v.change_note ? `· ${v.change_note}` : ""}
                </div>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead className="w-10">#</TableHead>
                      <TableHead>Позиция</TableHead>
                      <TableHead>Артикул</TableHead>
                      <TableHead className="text-right">Кол-во</TableHead>
                      <TableHead className="text-right">Цена</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {items[v.id].map((it) => (
                      <TableRow key={it.id}>
                        <TableCell>{it.line_number}</TableCell>
                        <TableCell>{it.name}</TableCell>
                        <TableCell className="text-xs text-zinc-500">{it.part_number}</TableCell>
                        <TableCell className="text-right">{fmtNum(it.quantity)} {it.unit}</TableCell>
                        <TableCell className="text-right">{fmtMoney(it.unit_price)}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            ))}

            {diff && (
              <div className="rounded-lg border border-amber-200 bg-amber-50/50 p-4">
                <div className="mb-2 text-sm font-semibold text-amber-800">Diff версий</div>
                <div className="space-y-2">
                  {diff.map((d, i) => (
                    <div key={i} className="flex flex-wrap items-center gap-2 text-sm">
                      <Badge variant="outline" className={cn(d.change_type === "UNCHANGED" ? "border-zinc-200 text-zinc-500" : "border-amber-300 text-amber-800")}>
                        {d.change_type}
                      </Badge>
                      <span className="font-medium text-zinc-700">{String(d.name ?? "")}</span>
                      {d.old_value && d.new_value && (
                        <>
                          <span className="rounded bg-white px-1.5 py-0.5 line-through decoration-red-400">{fmtNum(d.old_value.quantity ?? "—")}</span>
                          <span>→</span>
                          <span className="rounded bg-white px-1.5 py-0.5 font-semibold text-emerald-700">{fmtNum(d.new_value.quantity ?? "—")}</span>
                        </>
                      )}
                      {d.financial_impact ? <span className="text-xs text-zinc-500">влияние: {fmtMoney(d.financial_impact)}</span> : null}
                    </div>
                  ))}
                </div>
              </div>
            )}
          </CardContent>
        </Card>
      ))}

      {createOpen && (
        <SpecCreateDialog projectId={projectId} onClose={() => setCreateOpen(false)} onCreated={() => { setCreateOpen(false); reload(); }} />
      )}
      {versionFor && (
        <SpecVersionDialog projectId={projectId} spec={versionFor} onClose={() => setVersionFor(null)} onCreated={() => { setVersionFor(null); reload(); }} />
      )}
    </div>
  );
}

/** W13-4: создание спецификации (POST /specifications, право specification.create).
 *  Статус управляется утверждением версии — прямой PATCH/POST статуса запрещён (P0-8). */
function SpecCreateDialog({ projectId, onClose, onCreated }: {
  projectId: string; onClose: () => void; onCreated: () => void;
}) {
  const { toast } = useToast();
  const [name, setName] = useState("");
  const [number, setNumber] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!name.trim()) { setErr("Имя спецификации обязательно"); return; }
    setBusy(true); setErr(null);
    try {
      await api("/specifications", { method: "POST", body: { project_id: projectId, name: name.trim(), number: number.trim() || null } });
      toast({ title: "Спецификация создана", description: "Добавьте первую версию с позициями — Demand Engine строит потребности по текущей версии." });
      onCreated();
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Ошибка сервера");
    } finally { setBusy(false); }
  }

  return (
    <Dialog open onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Создать спецификацию</DialogTitle>
          <DialogDescription>Позиции добавляются первой версией — следующий шаг после создания.</DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <div className="space-y-1.5">
            <Label htmlFor="spec-name">Имя (обязательно)</Label>
            <Input id="spec-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="Спецификация КИПиА — модернизация" />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="spec-number">Номер (необязательно)</Label>
            <Input id="spec-number" value={number} onChange={(e) => setNumber(e.target.value)} placeholder="SPEC-2026-001" />
          </div>
          {err && <p className="text-sm text-red-600">{err}</p>}
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy}>{busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Создать</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** W13-4: новая версия спецификации с позициями (POST /projects/{id}/specifications,
 *  право specification.update) — прежние версии не переписываются (ТЗ 9.40-9.41),
 *  diff сервер сохраняет автоматически. */
function SpecVersionDialog({ projectId, spec, onClose, onCreated }: {
  projectId: string; spec: SpecInfo; onClose: () => void; onCreated: () => void;
}) {
  const { toast } = useToast();
  const [changeNote, setChangeNote] = useState("");
  const [rows, setRows] = useState<{ name: string; quantity: string; unit: string; unit_price: string; manufacturer: string; model: string; part_number: string; equipment_id: string }[]>(
    [{ name: "", quantity: "1", unit: "шт", unit_price: "", manufacturer: "", model: "", part_number: "", equipment_id: "" }]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [catalog, setCatalog] = useState<{ id: string; name: string; model: string | null; part_number: string | null; manufacturer?: string | null; default_price: number | null }[] | null>(null);

  // Каталог для привязки позиций к оборудованию: без equipment_id позиция НЕ попадает
  // в потребность закупки (Demand Engine читает только привязанные позиции, ТЗ 27 ч.2).
  useEffect(() => {
    apiList<{ id: string; name: string; model: string | null; part_number: string | null; manufacturer?: string | null; default_price: number | null }>("/equipment?page_size=100")
      .then((r) => setCatalog(r.rows)).catch(() => setCatalog([]));
  }, []);

  function updateRow(i: number, patch: Partial<{ name: string; quantity: string; unit: string; unit_price: string; manufacturer: string; model: string; part_number: string; equipment_id: string }>) {
    setRows((prev) => prev.map((r, idx) => (idx === i ? { ...r, ...patch } : r)));
  }

  function pickEquipment(i: number, eqId: string) {
    const eq = catalog?.find((c) => c.id === eqId);
    if (!eq) { updateRow(i, { equipment_id: "" }); return; }
    updateRow(i, {
      equipment_id: eq.id,
      name: eq.name,
      model: eq.model ?? "",
      manufacturer: eq.manufacturer ?? "",
      unit_price: (eq.default_price != null && eq.default_price !== 0) ? String(eq.default_price) : "",
    });
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    // Валидация (регрессия W13-7 D-1): строка с данными, но без наименования —
    // блокирующая ошибка, а не молчаливое отбрасывание.
    const orphan = rows.filter((r) => !r.name.trim() && (r.quantity.trim() !== "" || r.unit_price.trim() !== "" || r.manufacturer.trim() !== "" || r.model.trim() !== "" || r.part_number.trim() !== "" || r.equipment_id !== ""));
    if (orphan.length > 0) {
      setErr(`Строк без наименования: ${orphan.length} — заполните «Наименование» или удалите строку. Позиции не теряются молча.`);
      return;
    }
    const items = rows.filter((r) => r.name.trim()).map((r, i) => ({
      name: r.name.trim(), line_number: i + 1,
      quantity: Number(r.quantity) > 0 ? Number(r.quantity) : 1,
      unit: r.unit.trim() || "шт",
      unit_price: r.unit_price.trim() !== "" ? Number(r.unit_price) : null,
      manufacturer: r.manufacturer.trim() || null,
      model: r.model.trim() || null,
      part_number: r.part_number.trim() || null,
      equipment_id: r.equipment_id || null,
    }));
    if (items.length === 0) { setErr("Добавьте хотя бы одну позицию с именем"); return; }
    setBusy(true); setErr(null);
    try {
      const res = await api<{ version_number: number; diff: DiffRow[] }>(`/projects/${projectId}/specifications`, {
        method: "POST", body: { specification_id: spec.id, items, change_note: changeNote.trim() || null },
      });
      const linked = items.filter((it) => (it as { equipment_id?: string | null }).equipment_id).length;
      toast({ title: `Версия v${res.version_number} создана`,
              description: `Позиций: ${items.length} (в каталоге: ${linked}). Diff сохранён автоматически.` });
      onCreated();
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Ошибка сервера");
    } finally { setBusy(false); }
  }

  return (
    <Dialog open onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent className="max-h-[88vh] overflow-y-auto sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>Новая версия: {spec.name}</DialogTitle>
          <DialogDescription>
            Позиции версии — исходник потребностей (Demand Engine) и coverage. Прежние версии неизменяемы.
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <div className="space-y-1.5">
            <Label htmlFor="spec-change-note">Комментарий к версии</Label>
            <Input id="spec-change-note" value={changeNote} onChange={(e) => setChangeNote(e.target.value)} placeholder="Что изменилось и почему" />
          </div>
          <div className="space-y-2">
            <Label>Позиции</Label>
            {rows.map((r, i) => (
              <div key={i} className="grid grid-cols-1 gap-2 rounded-lg border p-3 sm:grid-cols-12">
                <div className="sm:col-span-12">
                  <Select value={r.equipment_id || "__none__"}
                          onValueChange={(v) => pickEquipment(i, v === "__none__" ? "" : v)}>
                    <SelectTrigger aria-label="Оборудование из каталога" className="w-full">
                      <SelectValue placeholder="Оборудование из каталога (необязательно)" />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="__none__">— Без привязки к каталогу —</SelectItem>
                      {(catalog ?? []).map((c) => (
                        <SelectItem key={c.id} value={c.id}>
                          {c.name}{c.model ? ` · ${c.model}` : ""}{c.manufacturer ? ` (${c.manufacturer})` : ""}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  {r.equipment_id === "" && (
                    <p className="mt-1 text-[11px] text-amber-600">
                      Без привязки к каталогу позиция не попадёт в расчёт потребности закупки (Demand Engine).
                    </p>
                  )}
                </div>
                <Input className="sm:col-span-4" value={r.name} onChange={(e) => updateRow(i, { name: e.target.value })}
                       placeholder="Наименование *" aria-label="Наименование позиции" />
                <Input className="sm:col-span-2" value={r.model} onChange={(e) => updateRow(i, { model: e.target.value })}
                       placeholder="Модель" aria-label="Модель" />
                <Input className="sm:col-span-2" value={r.manufacturer} onChange={(e) => updateRow(i, { manufacturer: e.target.value })}
                       placeholder="Производитель" aria-label="Производитель" />
                <Input className="sm:col-span-1" value={r.quantity} onChange={(e) => updateRow(i, { quantity: e.target.value })}
                       placeholder="Кол-во" aria-label="Количество" inputMode="decimal" />
                <Input className="sm:col-span-2" value={r.unit_price} onChange={(e) => updateRow(i, { unit_price: e.target.value })}
                       placeholder="Цена" aria-label="Цена" inputMode="decimal" />
                <div className="sm:col-span-1 flex justify-end">
                  <Button type="button" variant="ghost" size="icon" className="h-8 w-8 text-red-500" title="Убрать позицию"
                          onClick={() => setRows((prev) => prev.filter((_, idx) => idx !== i))} disabled={rows.length === 1}>
                    <Trash2 className="h-3.5 w-3.5" />
                  </Button>
                </div>
              </div>
            ))}
            <Button type="button" variant="outline" size="sm"
                    onClick={() => setRows((prev) => [...prev, { name: "", quantity: "1", unit: "шт", unit_price: "", manufacturer: "", model: "", part_number: "", equipment_id: "" }])}>
              <Plus className="mr-1 h-3.5 w-3.5" /> Добавить позицию
            </Button>
          </div>
          {err && <p className="text-sm text-red-600">{err}</p>}
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy}>{busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Создать версию</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/* ---------------- Закупка ---------------- */
function ProcurementTab({ projectId }: { projectId: string }) {
  const [pos, setPos] = useState<{ id: string; number: string; status: string; total: number; order_date: string | null; expected_delivery_date: string | null; items: unknown[] }[] | null>(null);

  useEffect(() => {
    apiList<{ id: string; number: string; status: string; total: number; order_date: string | null; expected_delivery_date: string | null; items: unknown[] }>(`/purchase-orders?project_id=${projectId}&page_size=20`)
      .then((r) => setPos(r.rows)).catch(() => setPos([]));
  }, [projectId]);

  if (!pos) return <Skeleton className="h-64" />;
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Заказы поставщикам</CardTitle>
        <CardDescription>Статусы: DRAFT → REVIEW → APPROVAL → SENT → CONFIRMED → PARTIALLY_RECEIVED → RECEIVED</CardDescription>
      </CardHeader>
      <CardContent>
        {pos.length === 0 && <div className="py-6 text-center text-sm text-zinc-400">Заказов нет</div>}
        <div className="space-y-3">
          {pos.map((po) => (
            <div key={po.id} className="flex flex-wrap items-center justify-between gap-3 rounded-lg border p-4">
              <div>
                <div className="font-medium">{po.number}</div>
                <div className="text-xs text-zinc-500">
                  от {fmtDate(po.order_date)} · ожидается {fmtDate(po.expected_delivery_date)}
                </div>
              </div>
              <div className="flex items-center gap-3">
                <span className="text-sm font-semibold">{fmtMoney(po.total)}</span>
                <Badge variant="outline" className={toneBadge(po.status)}>{statusLabel(po.status)}</Badge>
              </div>
            </div>
          ))}
        </div>
      </CardContent>
    </Card>
  );
}

/* ---------------- Поставки ---------------- */
function SupplyTab({ projectId }: { projectId: string }) {
  const [deliveries, setDeliveries] = useState<{ id: string; number: string; status: string; delivery_date: string | null; waybill_number: string | null }[] | null>(null);
  const [audits, setAudits] = useState<Record<string, { status: string; quantity_status: string; substitution_status: string; summary: { deviations?: { type: string; equipment?: string; expected?: string; actual?: string; ordered?: number; delivered?: number; missing?: number }[] } | null }>>({});

  useEffect(() => {
    apiList<{ id: string; number: string; status: string; delivery_date: string | null; waybill_number: string | null }>(`/deliveries?project_id=${projectId}&page_size=20`)
      .then((r) => {
        setDeliveries(r.rows);
        r.rows.forEach(async (d) => {
          try {
            const a = await api<typeof audits[string]>(`/deliveries/${d.id}/audit`) ?? [];
            setAudits((prev) => ({ ...prev, [d.id]: a }));
          } catch { /* ignore */ }
        });
      })
      .catch(() => setDeliveries([]));
  }, [projectId]);

  if (!deliveries) return <Skeleton className="h-64" />;
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Поставки и аудит Ordered vs Delivered</CardTitle>
          <CardDescription>Аудит выполняется автоматически при приёмке (правила SHORTAGE / WRONG_ITEM / UNAUTHORIZED_SUBSTITUTION)</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {deliveries.map((d) => {
            const audit = audits[d.id];
            return (
              <div key={d.id} className="rounded-lg border p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="font-medium">{d.number}</div>
                    <div className="text-xs text-zinc-500">{fmtDate(d.delivery_date)} · ТТН {d.waybill_number}</div>
                  </div>
                  <Badge variant="outline" className={toneBadge(d.status)}>{statusLabel(d.status)}</Badge>
                </div>
                {audit && (
                  <div className="mt-3 rounded-md bg-zinc-50 p-3 text-sm">
                    <div className="flex flex-wrap gap-2">
                      <Badge variant="outline" className={toneBadge(audit.status)}>Аудит: {statusLabel(audit.status)}</Badge>
                      {audit.quantity_status && <Badge variant="outline">Количество: {statusLabel(audit.quantity_status)}</Badge>}
                      {audit.substitution_status && <Badge variant="outline">Замены: {statusLabel(audit.substitution_status)}</Badge>}
                    </div>
                    {audit.summary?.deviations?.map((dev, i) => (
                      <div key={i} className="mt-2 rounded border border-red-200 bg-red-50/60 px-3 py-2 text-xs text-red-800">
                        <span className="font-semibold">{dev.type.replaceAll("_", " ")}</span>
                        {" "}· {dev.equipment} {dev.expected ? `· ожидалось: ${dev.expected}` : ""} {dev.actual ? `· фактически: ${dev.actual}` : ""} {dev.missing ? `· недопоставка: ${dev.missing}` : ""}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </CardContent>
      </Card>
    </div>
  );
}

/* ---------------- Исполнение ---------------- */
type WpsRow = { id: string; name: string; code: string | null; status: string; progress_percent: number; planned_start: string | null; planned_end: string | null };
type InstalledRow = { id: string; model: string | null; serial_number: string | null; location: string | null; quantity: number; status: string; verification_status: string };

function ExecutionTab({ projectId }: { projectId: string }) {
  const [wps, setWps] = useState<WpsRow[] | null>(null);
  const [installed, setInstalled] = useState<InstalledRow[] | null>(null);

  useEffect(() => {
    apiList<WpsRow>(`/work-packages?project_id=${projectId}&page_size=50`).then((r) => setWps(r.rows)).catch(() => setWps([]));
    apiList<InstalledRow>(`/installed-equipment?project_id=${projectId}&page_size=100`).then((r) => setInstalled(r.rows)).catch(() => setInstalled([]));
  }, [projectId]);

  if (!wps || !installed) return <Skeleton className="h-64" />;
  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
      <Card>
        <CardHeader><CardTitle className="text-base">Пакеты работ</CardTitle></CardHeader>
        <CardContent className="space-y-3">
          {wps.map((w) => (
            <div key={w.id} className="rounded-lg border p-3">
              <div className="flex items-center justify-between gap-2">
                <div className="text-sm font-medium">{w.code} · {w.name}</div>
                <Badge variant="outline" className={toneBadge(w.status)}>{statusLabel(w.status)}</Badge>
              </div>
              <div className="mt-2 flex items-center gap-3">
                <Progress value={Number(w.progress_percent)} className="h-2" />
                <span className="text-xs text-zinc-500">{fmtNum(w.progress_percent)}%</span>
              </div>
              <div className="mt-1 text-xs text-zinc-400">
                {fmtDate(w.planned_start)} — {fmtDate(w.planned_end)}
              </div>
            </div>
          ))}
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Установленное оборудование</CardTitle>
          <CardDescription>Связка SPEC → DELIVERY → INSTALL с серийными номерами</CardDescription>
        </CardHeader>
        <CardContent>
          <ScrollArea className="max-h-96">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Модель</TableHead>
                  <TableHead>S/N</TableHead>
                  <TableHead>Место</TableHead>
                  <TableHead className="text-right">Кол-во</TableHead>
                  <TableHead>Статус</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {installed.map((i) => (
                  <TableRow key={i.id}>
                    <TableCell className="text-xs">{i.model}</TableCell>
                    <TableCell className="text-xs text-zinc-500">{i.serial_number ?? "—"}</TableCell>
                    <TableCell className="text-xs">{i.location}</TableCell>
                    <TableCell className="text-right">{fmtNum(i.quantity)}</TableCell>
                    <TableCell>
                      <Badge variant="outline" className={toneBadge(i.verification_status === "PENDING" ? "INSTALLED" : i.status)}>
                        {statusLabel(i.verification_status === "PENDING" ? "INSTALLED" : i.status)}
                      </Badge>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </ScrollArea>
        </CardContent>
      </Card>
    </div>
  );
}

/* ---------------- Финансы ---------------- */
type CostRow = { id: string; category: string; amount: number; currency?: string; status: string; description: string | null; date: string | null; source_type?: string | null; source_label?: string | null };
type RevenueRow = { id: string; amount: number; currency?: string; status: string; description: string | null; date: string | null; source_type?: string | null; source_label?: string | null };
type DealLink = {
  project: { id: string; number: string; status: string };
  quote: { id: string; number: string; status: string; total: number; currency: string } | null;
  contract: { id: string; number: string; name: string; status: string; value: number; currency: string } | null;
};

/** Человекочитаемое имя источника затрат/поступлений (см. models/finance.py source_type). */
const SOURCE_TYPE_LABELS: Record<string, string> = {
  PURCHASE_ORDER: "Заказ",
  DELIVERY: "Поставка",
  ACT: "Акт",
  CONTRACT: "Договор",
  QUOTE: "КП",
  MANUAL: "Ручная запись",
  AI: "AI-агент",
};

function sourceCell(row: { source_type?: string | null; source_label?: string | null }) {
  if (row.source_label) return row.source_label;
  if (row.source_type) return SOURCE_TYPE_LABELS[row.source_type] ?? row.source_type;
  return "—";
}

/* C-8 (GAP-015): шаг waterfall с источниками слагаемых (ТЗ 45/10.84/15) */
type WfSource = {
  source_type: string; source_id?: string; amount: number;
  status: "ACTUAL" | "COMMITTED"; label?: string | null;
  committed_basis?: string;
};
type WfStep = {
  label: string; amount: number; kind?: string;
  sources?: WfSource[];
  composition?: { ACTUAL: number; COMMITTED: number };
  value_kind?: "FACT" | "COMMITTED" | "MIXED";
  basis?: string; current_cost?: number; steps_sum?: number;
  converges?: boolean; convergence_note?: string;
};

function FinanceTab({ projectId, me }: { projectId: string; me?: Me }) {
  const { toast } = useToast();
  const [margin, setMargin] = useState<{
    revenue: number; cost: number; margin: number; margin_percent: number; kind: string; semantics?: string;
    revenue_breakdown?: { recognized: number; prepayments: number; other_inflows: number; recorded_total: number };
    committed_open?: number; actual_cost?: number;
    actual_margin?: { amount: number; percent: number | null; kind: string };
    forecast_margin?: { amount: number; percent: number | null; complete: boolean; revenue_basis: string; kind: string };
    warnings?: { type: string; po_number?: string; difference?: number; note?: string }[];
  } | null>(null);
  const [noAccess, setNoAccess] = useState(false);
  // C-13 (GAP-037, кр.3): живой err-контракт — ошибки загрузки видны, не глотаются.
  // 403 /margin — отдельный честный алерт о праве; остальные ошибки — Alert с «Повторить».
  const [marginErr, setMarginErr] = useState<string | null>(null);
  const [waterfall, setWaterfall] = useState<WfStep[] | null>(null);
  const [waterfallErr, setWaterfallErr] = useState<string | null>(null);
  const [forecast, setForecast] = useState<{ forecast_margin_percent: number | null; factors: { label: string; delta_percent: number }[] } | null>(null);
  const [costs, setCosts] = useState<CostRow[] | null>(null);
  const [costsErr, setCostsErr] = useState<string | null>(null);
  const [revenues, setRevenues] = useState<RevenueRow[] | null>(null);
  const [revenuesErr, setRevenuesErr] = useState<string | null>(null);
  const [deal, setDeal] = useState<DealLink | null>(null);
  const [budgets, setBudgets] = useState<BudgetRow[] | null>(null);
  const [budgetsErr, setBudgetsErr] = useState<string | null>(null);
  // MASTER SPEC S2 (ТЗ 6.1): PROJECTED — отдельное измерение из последнего
  // Change Impact прогона; никогда не смешивается с ACTUAL (P1-4).
  const [projected, setProjected] = useState<{
    available: boolean; projected_cost?: number | null; projected_margin?: number | null;
    delta_cost?: number | null; delta_margin?: number | null; margin_pp?: number | null;
    schedule_days?: number | null; run_created_at?: string | null;
    semantics?: string;
  } | null>(null);

  // C-13 (GAP-037, кр.1): контуры ввода бюджета и ручных Cost/Revenue.
  const [costDialog, setCostDialog] = useState<{ mode: "create" | "edit"; row: CostRow | null } | null>(null);
  const [revenueDialog, setRevenueDialog] = useState<{ mode: "create" | "edit"; row: RevenueRow | null } | null>(null);
  const [budgetDialog, setBudgetDialog] = useState<{ mode: "create" | "edit"; row: BudgetRow | null } | null>(null);
  const [correction, setCorrection] = useState<{ kind: "cost" | "revenue"; row: CostRow | RevenueRow } | null>(null);
  const [deleting, setDeleting] = useState<{ kind: "costs" | "revenues"; row: CostRow | RevenueRow } | null>(null);

  const canCreateFin = me ? can(me.permissions, "finance.create") : false;
  const canUpdateFin = me ? can(me.permissions, "finance.update") : false;
  const canDeleteFin = me ? can(me.permissions, "finance.delete") : false;

  const load = useCallback(() => {
    api<typeof margin>(`/projects/${projectId}/margin`)
      .then((m) => { setMargin(m); setMarginErr(null); setNoAccess(false); })
      .catch((e) => {
        if (e instanceof ApiError && e.status === 403) { setNoAccess(true); setMarginErr(null); }
        else setMarginErr(e instanceof Error ? e.message : "Ошибка загрузки финансовой сводки");
      });
    api<typeof waterfall>(`/projects/${projectId}/margin-waterfall`)
      .then((w) => { setWaterfall(w); setWaterfallErr(null); })
      .catch((e) => setWaterfallErr(e instanceof Error ? e.message : "Ошибка загрузки waterfall"));
    api<typeof forecast>(`/projects/${projectId}/forecast`).then(setForecast).catch(() => setForecast(null));
    apiList<CostRow>(`/projects/${projectId}/costs`)
      .then((r) => { setCosts(r.rows); setCostsErr(null); })
      .catch((e) => { setCosts([]); setCostsErr(e instanceof Error ? e.message : "Ошибка загрузки затрат"); });
    apiList<RevenueRow>(`/projects/${projectId}/revenues`)
      .then((r) => { setRevenues(r.rows); setRevenuesErr(null); })
      .catch((e) => { setRevenues([]); setRevenuesErr(e instanceof Error ? e.message : "Ошибка загрузки поступлений"); });
    api<DealLink>(`/projects/${projectId}/deal-link`).then(setDeal).catch(() => setDeal(null));
    api<{ projected?: { available: boolean; projected_cost?: number | null; projected_margin?: number | null; delta_cost?: number | null; delta_margin?: number | null; margin_pp?: number | null; schedule_days?: number | null; run_created_at?: string | null; semantics?: string } }>(`/projects/${projectId}/finance-summary`)
      .then((r) => setProjected(r.projected ?? null))
      .catch(() => setProjected(null));
    apiList<BudgetRow>(`/projects/${projectId}/budget`)
      .then((r) => { setBudgets(r.rows); setBudgetsErr(null); })
      .catch((e) => { setBudgets([]); setBudgetsErr(e instanceof Error ? e.message : "Ошибка загрузки бюджета"); });
  }, [projectId]);
  useEffect(() => { load(); }, [load]);

  async function doDelete() {
    if (!deleting) return;
    const { kind, row } = deleting;
    setDeleting(null);
    try {
      await api(`/${kind}/${row.id}`, { method: "DELETE" });
      toast({ title: kind === "costs" ? "Затрата удалена" : "Поступление удалено", description: "Действие зафиксировано в аудите" });
      load();
    } catch (e) {
      toast({ title: "Удаление не выполнено", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    }
  }

  if (!margin && !marginErr && !noAccess) {
    return <Skeleton className="h-64" />;
  }
  const prepay = margin?.revenue_breakdown?.prepayments ?? 0;
  const otherInflows = margin?.revenue_breakdown?.other_inflows ?? 0;
  const finActionsVisible = canCreateFin || canUpdateFin || canDeleteFin;
  return (
    <div className="space-y-4">
      {noAccess && (
        <Alert>
          <AlertDescription>
            Детальная финансовая аналитика недоступна текущей роли (требуется право finance.read).
            Сводка по проекту доступна на вкладке «Обзор».
          </AlertDescription>
        </Alert>
      )}
      {marginErr && (
        <Alert variant="destructive">
          <AlertDescription className="flex flex-wrap items-center justify-between gap-2">
            <span>Финансовая сводка: {marginErr}</span>
            <Button size="sm" variant="outline" onClick={load}>Повторить</Button>
          </AlertDescription>
        </Alert>
      )}
      {margin && margin.warnings && margin.warnings.length > 0 && (
        <Alert>
          <AlertDescription>
            <div className="font-medium">Финансовые предупреждения канона</div>
            <ul className="mt-1 list-disc pl-5 text-sm">
              {margin.warnings.map((w, i) => (
                <li key={i}>
                  {w.type === "PO_TOTAL_MISMATCH"
                    ? `Заказ ${w.po_number ?? ""}: сумма заголовка отличается от суммы позиций на ${fmtMoney(w.difference ?? 0)}. Источник утверждён (D-10): расчёт — по позициям; сохранённые данные не изменяются, требуется контролируемое исправление заказа.`
                    : w.type === "PREPAYMENTS_EXCLUDED"
                      ? "Поступления по договору (авансы) не включены в признанную выручку — учтены отдельно."
                      : w.note ?? w.type}
                </li>
              ))}
            </ul>
          </AlertDescription>
        </Alert>
      )}
      {margin && (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
          <KpiCard label="Выручка (признанная)" value={fmtMoney(margin.revenue)}
                   hint="Акты в статусе APPROVED. Авансы и прочие поступления не признаются выручкой — отдельно справа."
                   accent="text-emerald-600" />
          <KpiCard label="Поступления (авансы/прочие)" value={fmtMoney(prepay + otherInflows)}
                   hint="Деньги, полученные по договору (авансы) и прочие непризнанные поступления; в факт-марже не участвуют."
                   accent="text-sky-600" />
          <KpiCard label="Затраты (факт + незакрытые заказы)" value={fmtMoney(margin.cost)}
                   hint={`Факт-затраты: ${fmtMoney(margin.actual_cost ?? 0)}; незакрытая часть заказов (нетто по поставкам): ${fmtMoney(margin.committed_open ?? 0)}.`} />
          <KpiCard label="Маржа (текущая оценка)" value={fmtMoney(margin.margin)}
                   hint={margin.semantics || marginKindTitle(margin.kind)}
                   accent={margin.margin >= 0 ? "text-emerald-600" : "text-red-600"} />
          <KpiCard label="Маржинальность" value={margin.margin_percent == null ? "—" : fmtPercent(margin.margin_percent)}
                   hint={margin.semantics || marginKindTitle(margin.kind)} />
        </div>
      )}
      {margin && (
        <div className="grid gap-2 text-sm text-zinc-600 sm:grid-cols-2">
          <div>
            Состав затрат: факт <span className="font-semibold">{fmtMoney(margin.actual_cost ?? 0)}</span>
            {" · "}обязательства (незакрытые заказы) <span className="font-semibold">{fmtMoney(margin.committed_open ?? 0)}</span>
            <span className="text-zinc-400"> · исполненная часть закупки и её остаток — разные составляющие</span>
          </div>
          {margin.forecast_margin && (
            <div>
              Прогноз до завершения (FORECAST ≠ FACT): <span className="font-semibold">{fmtMoney(margin.forecast_margin.amount)}</span>
              {margin.forecast_margin.percent != null && <> ({fmtPercent(margin.forecast_margin.percent)})</>}
              <span className="text-zinc-400"> · базис: {margin.forecast_margin.revenue_basis === "BASELINE" ? "бюджет (ACTIVE)" : "план сделки"}</span>
            </div>
          )}
        </div>
      )}
      {margin?.actual_margin && (
        <div className="text-sm text-zinc-600">
          Факт-маржа (только акты, без обязательств): <span className="font-semibold">{fmtMoney(margin.actual_margin.amount)}</span>
          {margin.actual_margin.percent != null && <> ({fmtPercent(margin.actual_margin.percent)})</>}
          <span className="text-zinc-400"> · {marginKindTitle(margin.actual_margin.kind)}</span>
        </div>
      )}
      {projected && (
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-base">Прогноз (PROJECTED)</CardTitle>
            {/* ACC-UI2: семантика показывается только при доступной проекции —
                иначе описание дублировало пустое состояние ниже */}
            {projected.available && (
              <CardDescription>
                {projected.semantics ?? "Проекция последнего анализа изменений; не смешивается с фактом (P1-4)."}
              </CardDescription>
            )}
          </CardHeader>
          <CardContent>
            {projected.available ? (
              <div className="grid gap-3 text-sm sm:grid-cols-2 lg:grid-cols-4">
                <div>
                  <div className="text-xs font-medium text-zinc-500">Прогнозная маржа</div>
                  <div className={cn("font-semibold", (projected.projected_margin ?? 0) >= 0 ? "text-emerald-600" : "text-red-600")}>
                    {projected.projected_margin == null ? "—" : fmtMoney(projected.projected_margin)}
                  </div>
                </div>
                <div>
                  <div className="text-xs font-medium text-zinc-500">Прогнозные затраты</div>
                  <div className="font-semibold">{projected.projected_cost == null ? "—" : fmtMoney(projected.projected_cost)}</div>
                </div>
                <div>
                  <div className="text-xs font-medium text-zinc-500">Δ последнего анализа</div>
                  <div className="font-semibold">{projected.delta_cost == null ? "—" : fmtMoney(projected.delta_cost)}</div>
                </div>
                <div>
                  <div className="text-xs font-medium text-zinc-500">Сроки / расчёт</div>
                  <div className="text-zinc-700">
                    {projected.schedule_days ? `${fmtNum(projected.schedule_days)} дн.` : "—"}
                    {projected.run_created_at && <span className="text-zinc-400"> · {fmtDateTime(projected.run_created_at)}</span>}
                  </div>
                </div>
              </div>
            ) : (
              <div className="text-sm text-zinc-500">
                Прогонов анализа изменений нет — проекция недоступна без фактов.
                Запустите анализ Change Request (вкладка «Изменения»).
              </div>
            )}
          </CardContent>
        </Card>
      )}

      {waterfallErr ? (
        <Alert variant="destructive">
          <AlertDescription className="flex flex-wrap items-center justify-between gap-2">
            <span>Waterfall: {waterfallErr}</span>
            <Button size="sm" variant="outline" onClick={load}>Повторить</Button>
          </AlertDescription>
        </Alert>
      ) : waterfall && (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">Margin Waterfall (плановая база)</CardTitle>
            <CardDescription>
              Базис — плановая выручка договора (planned_revenue): итог = плановая выручка − канонические затраты
              (факт + незакрытая часть заказов, нетто по поставкам). Это маржа при полном закрытии договора
              на плановой базе, а не фактическая маржа: принятая часть заказа учитывается один раз.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <div className="space-y-3">
              <div className="flex flex-wrap items-center gap-2">
                {waterfall.map((w, i) => (
                  <div key={i} className="flex items-center gap-2">
                    <div className={cn("rounded-lg border px-3 py-2 text-sm",
                      w.amount < 0 ? "border-red-200 bg-red-50 text-red-700" : "border-emerald-200 bg-emerald-50 text-emerald-700")}>
                      <div className="text-xs text-zinc-500">{w.label}</div>
                      <div className="font-semibold">{fmtMoney(w.amount)}</div>
                    </div>
                    {i < waterfall.length - 1 && <span className="text-zinc-300">→</span>}
                  </div>
                ))}
              </div>
              {/* C-8 (GAP-015): источники слагаемых — ТЗ 15 «Доказательства», 10.84 расчёт */}
              <div className="space-y-2">
                <div className="flex flex-wrap items-center gap-2 text-xs text-zinc-500">
                  <span>Источники слагаемых:</span>
                  <Badge variant="outline" className="bg-emerald-50 text-emerald-700">FACT — подтверждённый факт (ACTUAL)</Badge>
                  <Badge variant="outline" className="bg-zinc-50 text-zinc-600">COMMITTED — незакрытое обязательство заказа</Badge>
                </div>
                {waterfall.filter((w) => w.kind === "cost").map((w) => (
                  <div key={`src-${w.label}`} className="rounded-md border p-2.5">
                    <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
                      <span className="font-medium text-zinc-700">{w.label}</span>
                      {w.value_kind && (
                        <Badge variant="outline" className={cn("text-[10px]",
                          w.value_kind === "FACT" ? "bg-emerald-50 text-emerald-700"
                            : w.value_kind === "COMMITTED" ? "bg-zinc-100 text-zinc-600"
                              : "bg-amber-50 text-amber-700")}>
                          {w.value_kind === "FACT" ? "FACT" : w.value_kind === "COMMITTED" ? "COMMITTED" : "FACT + COMMITTED"}
                        </Badge>
                      )}
                    </div>
                    {w.sources && w.sources.length > 0 ? (
                      <ul className="mt-1.5 space-y-1">
                        {w.sources.map((s, j) => (
                          <li key={`${s.source_type}-${s.source_id ?? j}`} className="flex flex-wrap items-center gap-2 text-xs text-zinc-600">
                            <Badge variant="outline" className={cn("text-[10px]",
                              s.status === "ACTUAL" ? "bg-emerald-50 text-emerald-700" : "bg-zinc-100 text-zinc-600")}>
                              {s.status === "ACTUAL" ? "FACT" : "COMMITTED"}
                            </Badge>
                            <span className="font-medium">{s.label ?? SOURCE_TYPE_LABELS[s.source_type] ?? s.source_type}</span>
                            {s.committed_basis && <span className="text-[10px] text-zinc-400">базис: {s.committed_basis}</span>}
                            <span className="ml-auto font-semibold">{fmtMoney(s.amount)}</span>
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <div className="mt-1 text-xs text-zinc-400">Подтверждённых источников в этой категории нет.</div>
                    )}
                  </div>
                ))}
              </div>
              {(() => {
                const result = waterfall.find((w) => w.kind === "PROJECT_FORECAST_MARGIN" || w.basis);
                if (!result?.converges) {
                  return (
                    <Alert className={result?.converges === false ? "border-amber-300 bg-amber-50" : ""}>
                      <AlertDescription className="text-sm">
                        {result?.converges === false
                          ? (result.convergence_note ?? "Σ шагов не сходится с каноническими затратами.")
                          : "Контроль сходимости недоступен в ответе backend — отображены только шаги."}
                      </AlertDescription>
                    </Alert>
                  );
                }
                return (
                  <div className="text-xs text-zinc-500">
                    Сходимость: Σ шагов {fmtMoney(result.steps_sum ?? 0)} = канонические затраты {fmtMoney(result.current_cost ?? 0)} ✓
                  </div>
                );
              })()}
            </div>
          </CardContent>
        </Card>
      )}

      {forecast && (
        <Card className="border-dashed">
          <CardHeader>
            <CardTitle className="text-base">Прогноз <Badge variant="outline" className="ml-2 border-amber-300 text-amber-700">FORECAST ≠ FACT</Badge></CardTitle>
          </CardHeader>
          <CardContent className="space-y-2">
            <div className="text-2xl font-bold text-amber-700">{fmtPercent(forecast.forecast_margin_percent ?? 0)} <span className="text-sm font-normal text-zinc-500">прогнозная маржа</span></div>
            <ul className="text-sm text-zinc-600">
              {forecast.factors.map((f, i) => (
                <li key={i} className="flex items-center gap-2">
                  <span className="text-red-500">{f.delta_percent > 0 ? "+" : ""}{f.delta_percent}%</span> {f.label}
                </li>
              ))}
            </ul>
          </CardContent>
        </Card>
      )}

      {deal && (deal.quote || deal.contract) && (
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-base">Привязка к сделке</CardTitle>
            <CardDescription>Финансы этого проекта привязаны к цепочке КП → Договор</CardDescription>
          </CardHeader>
          <CardContent className="flex flex-wrap items-center gap-2 text-sm">
            {deal.quote && (
              <Badge variant="outline" className="max-w-full truncate">
                <span className="font-medium">КП {deal.quote.number}</span>
                <span className="ml-1 text-zinc-500">· {statusLabel(deal.quote.status)} · {fmtMoney(deal.quote.total)}</span>
              </Badge>
            )}
            {deal.quote && deal.contract && <span className="text-zinc-300">→</span>}
            {deal.contract && (
              <Badge variant="outline" className="max-w-full truncate">
                <span className="font-medium">Договор {deal.contract.number}</span>
                <span className="ml-1 text-zinc-500">· {statusLabel(deal.contract.status)} · {fmtMoney(deal.contract.value)}</span>
              </Badge>
            )}
          </CardContent>
        </Card>
      )}

      {/* C-13 (кр.1): бюджет — базлайн плановой выручки/затрат; ACTIVE = базис waterfall */}
      <BudgetSection projectId={projectId} me={me} budgets={budgets} err={budgetsErr}
                     onReload={load} onEdit={(row) => setBudgetDialog({ mode: "edit", row })}
                     onCreate={() => setBudgetDialog({ mode: "create", row: null })} />

      {/* min-w-0: широкие таблицы затрат/поступлений скроллятся внутри карточки,
          а не растягивают мобильный вьюпорт (grid min-width:auto) */}
      <div className="grid gap-4 lg:grid-cols-2 [&>*]:min-w-0">
        <Card className="min-w-0">
          <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
            <CardTitle className="text-base">Затраты</CardTitle>
            {canCreateFin && (
              <Button size="sm" variant="outline" onClick={() => setCostDialog({ mode: "create", row: null })}>
                <Plus className="mr-1 h-3.5 w-3.5" />Добавить затрату
              </Button>
            )}
          </CardHeader>
          <CardContent>
            {costsErr && (
              <Alert variant="destructive" className="mb-2">
                <AlertDescription className="flex flex-wrap items-center justify-between gap-2">
                  <span>{costsErr}</span>
                  <Button size="sm" variant="outline" onClick={load}>Повторить</Button>
                </AlertDescription>
              </Alert>
            )}
            <Table>
              <TableHeader><TableRow><TableHead>Категория</TableHead><TableHead>Описание</TableHead><TableHead>Источник</TableHead><TableHead>Статус</TableHead><TableHead className="text-right">Сумма</TableHead>{finActionsVisible && <TableHead className="w-10"><span className="sr-only">Действия</span></TableHead>}</TableRow></TableHeader>
              <TableBody>
                {costs?.map((c) => (
                  <TableRow key={c.id}>
                    <TableCell>{c.category}</TableCell>
                    <TableCell className="text-xs text-zinc-500">{c.description}</TableCell>
                    <TableCell className="text-xs text-zinc-600">{sourceCell(c)}</TableCell>
                    <TableCell><Badge variant="outline">{statusLabel(c.status)}</Badge></TableCell>
                    <TableCell className="text-right">{fmtMoney(c.amount)}</TableCell>
                    {finActionsVisible && (
                      <TableCell>
                        <FinRowActions kind="costs" row={c} me={me}
                                       onEdit={() => setCostDialog({ mode: "edit", row: c })}
                                       onCorrect={() => setCorrection({ kind: "cost", row: c })}
                                       onDelete={() => setDeleting({ kind: "costs", row: c })} />
                      </TableCell>
                    )}
                  </TableRow>
                ))}
                {costs && costs.length === 0 && (
                  <TableRow><TableCell colSpan={finActionsVisible ? 6 : 5} className="text-center text-sm text-zinc-400">Затраты не зарегистрированы</TableCell></TableRow>
                )}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
        <Card className="min-w-0">
          <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
            <CardTitle className="text-base">Поступления</CardTitle>
            {canCreateFin && (
              <Button size="sm" variant="outline" onClick={() => setRevenueDialog({ mode: "create", row: null })}>
                <Plus className="mr-1 h-3.5 w-3.5" />Добавить поступление
              </Button>
            )}
          </CardHeader>
          <CardContent>
            {revenuesErr && (
              <Alert variant="destructive" className="mb-2">
                <AlertDescription className="flex flex-wrap items-center justify-between gap-2">
                  <span>{revenuesErr}</span>
                  <Button size="sm" variant="outline" onClick={load}>Повторить</Button>
                </AlertDescription>
              </Alert>
            )}
            <Table>
              <TableHeader><TableRow><TableHead>Описание</TableHead><TableHead>Источник</TableHead><TableHead>Статус</TableHead><TableHead className="text-right">Сумма</TableHead>{finActionsVisible && <TableHead className="w-10"><span className="sr-only">Действия</span></TableHead>}</TableRow></TableHeader>
              <TableBody>
                {revenues?.map((r) => (
                  <TableRow key={r.id}>
                    <TableCell className="text-xs text-zinc-500">{r.description}</TableCell>
                    <TableCell className="text-xs text-zinc-600">{sourceCell(r)}</TableCell>
                    <TableCell><Badge variant="outline">{statusLabel(r.status)}</Badge></TableCell>
                    <TableCell className="text-right">{fmtMoney(r.amount)}</TableCell>
                    {finActionsVisible && (
                      <TableCell>
                        <FinRowActions kind="revenues" row={r} me={me}
                                       onEdit={() => setRevenueDialog({ mode: "edit", row: r })}
                                       onCorrect={() => setCorrection({ kind: "revenue", row: r })}
                                       onDelete={() => setDeleting({ kind: "revenues", row: r })} />
                      </TableCell>
                    )}
                  </TableRow>
                ))}
                {revenues && revenues.length === 0 && (
                  <TableRow><TableCell colSpan={finActionsVisible ? 5 : 4} className="text-center text-sm text-zinc-400">Поступления не зарегистрированы</TableCell></TableRow>
                )}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      </div>

      {costDialog && (
        <CostDialog projectId={projectId} row={costDialog.row}
                    onClose={() => setCostDialog(null)} onSaved={load} />
      )}
      {revenueDialog && (
        <RevenueDialog projectId={projectId} row={revenueDialog.row}
                       onClose={() => setRevenueDialog(null)} onSaved={load} />
      )}
      {budgetDialog && (
        <BudgetDialog projectId={projectId} row={budgetDialog.row}
                      onClose={() => setBudgetDialog(null)} onSaved={load} />
      )}
      {correction && (
        <CorrectionDialog kind={correction.kind} row={correction.row}
                          onClose={() => setCorrection(null)} onSaved={load} />
      )}
      <AlertDialog open={!!deleting} onOpenChange={(o) => { if (!o) setDeleting(null); }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Удалить {deleting?.kind === "revenues" ? "поступление" : "затрату"}?</AlertDialogTitle>
            <AlertDialogDescription>
              Запись {deleting?.row.description ? `«${deleting.row.description}»` : ""} на {fmtMoney(deleting?.row.amount ?? 0)} будет удалена.
              Действие фиксируется в аудите. Производные записи (заказ/поставка/акт) удалить нельзя — ими управляет первичный объект.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Отмена</AlertDialogCancel>
            <AlertDialogAction onClick={() => void doDelete()}>Удалить</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

/* ---------------- C-13: права и действия строки затрат/поступлений ---------------- */

const FIN_DERIVED_SOURCES: Record<string, string[]> = {
  costs: ["PURCHASE_ORDER", "DELIVERY"],
  revenues: ["ACT"],
};

function finIsDerived(kind: "costs" | "revenues", row: { source_type?: string | null }): boolean {
  return FIN_DERIVED_SOURCES[kind].includes(row.source_type ?? "");
}

/** Действия строки: производные записи (заказ/поставка/акт) — только честный хинт,
 *  управляет первичный объект (гард D-3/D-7, 409 через generic API). */
function FinRowActions({ kind, row, me, onEdit, onCorrect, onDelete }: {
  kind: "costs" | "revenues";
  row: CostRow | RevenueRow;
  me?: Me;
  onEdit: () => void;
  onCorrect: () => void;
  onDelete: () => void;
}) {
  const canUpdate = me ? can(me.permissions, "finance.update") : false;
  const canCreate = me ? can(me.permissions, "finance.create") : false;
  const canDelete = me ? can(me.permissions, "finance.delete") : false;
  if (finIsDerived(kind, row)) {
    return (
      <span className="flex items-center justify-end gap-1 text-zinc-400" title="Производная запись управляется первичным объектом (заказ/поставка/акт) — гард D-3/D-7">
        <Lock className="h-3.5 w-3.5" aria-label="Производная запись — изменение через первичный объект" />
      </span>
    );
  }
  return (
    <div className="flex items-center justify-end gap-1">
      {canUpdate && (
        <Button variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={onEdit}>Изменить</Button>
      )}
      {canCreate && row.status === "ACTUAL" && (
        <Button variant="ghost" size="sm" className="h-7 px-2 text-xs text-amber-700" onClick={onCorrect}>Сторнировать</Button>
      )}
      {canDelete && (
        <Button variant="ghost" size="sm" className="h-7 px-2 text-red-600" aria-label="Удалить запись" onClick={onDelete}>
          <Trash2 className="h-3.5 w-3.5" />
        </Button>
      )}
    </div>
  );
}

/* ---------------- C-13: бюджет проекта (GAP-037, кр.1) ---------------- */

type BudgetRow = {
  id: string; name: string | null; status: string;
  planned_revenue: number | null; planned_cost: number | null; planned_margin: number | null;
  currency: string;
};

function BudgetSection({ projectId, me, budgets, err, onReload, onCreate, onEdit }: {
  projectId: string;
  me?: Me;
  budgets: BudgetRow[] | null;
  err: string | null;
  onReload: () => void;
  onCreate: () => void;
  onEdit: (row: BudgetRow) => void;
}) {
  const canCreate = me ? can(me.permissions, "finance.create") : false;
  const canUpdate = me ? can(me.permissions, "finance.update") : false;
  const active = budgets?.find((b) => b.status === "ACTIVE") ?? null;
  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
        <div>
          <CardTitle className="text-base">Бюджет (план)</CardTitle>
          <CardDescription>
            ACTIVE-бюджет — базис плановой выручки/маржи (waterfall). Плановые значения проекта без бюджета — из сделки (КП/договор).
          </CardDescription>
        </div>
        {canCreate && (
          <Button size="sm" variant="outline" onClick={onCreate}>
            <Plus className="mr-1 h-3.5 w-3.5" />Добавить бюджет
          </Button>
        )}
      </CardHeader>
      <CardContent>
        {err && (
          <Alert variant="destructive" className="mb-2">
            <AlertDescription className="flex flex-wrap items-center justify-between gap-2">
              <span>{err}</span>
              <Button size="sm" variant="outline" onClick={onReload}>Повторить</Button>
            </AlertDescription>
          </Alert>
        )}
        {budgets && budgets.length === 0 && (
          <p className="text-sm text-zinc-400">Бюджет не заведён — базис плановой выручки берётся из сделки.</p>
        )}
        {budgets && budgets.length > 0 && (
          <div className="overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Название</TableHead><TableHead>Статус</TableHead>
                  <TableHead className="text-right">Плановая выручка</TableHead>
                  <TableHead className="text-right">Плановые затраты</TableHead>
                  <TableHead className="text-right">Плановая маржа</TableHead>
                  {canUpdate && <TableHead className="w-10"><span className="sr-only">Действия</span></TableHead>}
                </TableRow>
              </TableHeader>
              <TableBody>
                {budgets.map((b) => (
                  <TableRow key={b.id} className={b.status === "ACTIVE" ? "bg-emerald-50/50" : undefined}>
                    <TableCell className="text-sm">{b.name || <span className="text-zinc-400">—</span>}</TableCell>
                    <TableCell>
                      <Badge variant="outline" className={b.status === "ACTIVE" ? "border-emerald-300 text-emerald-700" : undefined}>
                        {statusLabel(b.status)}
                      </Badge>
                    </TableCell>
                    <TableCell className="text-right">{fmtMoney(b.planned_revenue ?? 0)}</TableCell>
                    <TableCell className="text-right">{fmtMoney(b.planned_cost ?? 0)}</TableCell>
                    <TableCell className="text-right">{fmtMoney(b.planned_margin ?? 0)}</TableCell>
                    {canUpdate && (
                      <TableCell>
                        <Button variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={() => onEdit(b)}>Изменить</Button>
                      </TableCell>
                    )}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        )}
        {active && (
          <p className="mt-2 text-xs text-zinc-400">
            Изменение ACTIVE-бюджета меняет базис расчёта waterfall и плановой маржи этого проекта.
          </p>
        )}
      </CardContent>
    </Card>
  );
}

function BudgetDialog({ projectId, row, onClose, onSaved }: {
  projectId: string;
  row: BudgetRow | null;          // null — создание, иначе редактирование
  onClose: () => void;
  onSaved: () => void;
}) {
  const { toast } = useToast();
  const editing = row !== null;
  const [draft, setDraft] = useState({
    name: row?.name ?? "",
    planned_revenue: row?.planned_revenue != null ? String(row.planned_revenue) : "",
    planned_cost: row?.planned_cost != null ? String(row.planned_cost) : "",
    planned_margin: row?.planned_margin != null ? String(row.planned_margin) : "",
    currency: row?.currency ?? "RUB",
    status: row?.status ?? "DRAFT",
  });
  const [marginTouched, setMarginTouched] = useState(editing);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  function setAmounts(patch: { planned_revenue?: string; planned_cost?: string }) {
    setDraft((d) => {
      const next = { ...d, ...patch };
      if (!marginTouched) {
        const rev = Number(next.planned_revenue);
        const cost = Number(next.planned_cost);
        if (Number.isFinite(rev) && Number.isFinite(cost)) next.planned_margin = String(rev - cost);
      }
      return next;
    });
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const rev = Number(draft.planned_revenue);
    const cost = Number(draft.planned_cost);
    const marg = Number(draft.planned_margin);
    if (!Number.isFinite(rev) || rev < 0) { setErr("Плановая выручка — неотрицательное число"); return; }
    if (!Number.isFinite(cost) || cost < 0) { setErr("Плановые затраты — неотрицательное число"); return; }
    if (!Number.isFinite(marg)) { setErr("Плановая маржа — число"); return; }
    setBusy(true); setErr(null);
    try {
      const body: Record<string, unknown> = {
        project_id: projectId,
        name: draft.name.trim() || null,
        planned_revenue: rev, planned_cost: cost, planned_margin: marg,
        currency: draft.currency.trim() || "RUB",
        status: draft.status,
      };
      if (editing) {
        await api(`/budgets/${row!.id}`, { method: "PATCH", body });
        toast({ title: "Бюджет обновлён", description: draft.status === "ACTIVE" ? "Он является базисом расчёта waterfall" : undefined });
      } else {
        await api("/budgets", { method: "POST", body });
        toast({ title: "Бюджет создан", description: draft.status === "ACTIVE" ? "Он является базисом расчёта waterfall" : undefined });
      }
      onSaved(); onClose();
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось сохранить бюджет");
    } finally { setBusy(false); }
  }

  const statusOptions = editing ? ["DRAFT", "ACTIVE", "SUPERSEDED"] : ["DRAFT", "ACTIVE"];
  return (
    <Dialog open onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{editing ? "Редактирование бюджета" : "Новый бюджет"}</DialogTitle>
          <DialogDescription>
            План проекта: выручка, затраты, маржа. Статус ACTIVE делает бюджет базисом расчёта waterfall.
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <div className="space-y-1.5">
            <Label className="text-sm">Название</Label>
            <Input autoFocus value={draft.name} aria-label="Название бюджета"
                   onChange={(e) => setDraft((d) => ({ ...d, name: e.target.value }))}
                   placeholder="Например: Базлайн v1 (тендер)" />
          </div>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label className="text-sm">Плановая выручка</Label>
              <Input value={draft.planned_revenue} aria-label="Плановая выручка" inputMode="decimal"
                     onChange={(e) => setAmounts({ planned_revenue: e.target.value })} />
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">Плановые затраты</Label>
              <Input value={draft.planned_cost} aria-label="Плановые затраты" inputMode="decimal"
                     onChange={(e) => setAmounts({ planned_cost: e.target.value })} />
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">Плановая маржа</Label>
              <Input value={draft.planned_margin} aria-label="Плановая маржа" inputMode="decimal"
                     onChange={(e) => { setMarginTouched(true); setDraft((d) => ({ ...d, planned_margin: e.target.value })); }} />
              <p className="text-xs text-zinc-400">Автоматически: выручка − затраты; можно скорректировать.</p>
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">Валюта</Label>
              <Input value={draft.currency} aria-label="Валюта" onChange={(e) => setDraft((d) => ({ ...d, currency: e.target.value }))} />
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">Статус</Label>
              <Select value={draft.status} onValueChange={(v) => setDraft((d) => ({ ...d, status: v }))}>
                <SelectTrigger aria-label="Статус бюджета"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {statusOptions.map((s) => <SelectItem key={s} value={s}>{statusLabel(s)}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
          </div>
          {draft.status === "ACTIVE" && (
            <Alert className="border-amber-300 bg-amber-50">
              <AlertDescription className="text-sm text-amber-800">
                ACTIVE-бюджет становится базисом плановой выручки и маржи (waterfall). Держите один ACTIVE-бюджет на проект — канон берёт первый найденный.
              </AlertDescription>
            </Alert>
          )}
          {err && <p className="text-sm font-medium text-red-600" role="alert">{err}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy}>{busy ? "Сохраняем…" : editing ? "Сохранить" : "Создать бюджет"}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/* ---------------- C-13: ручные затраты (D-3/D-7 через UI) ---------------- */

const COST_CATEGORIES = ["EQUIPMENT", "LOGISTICS", "LABOR", "PENALTY", "OTHER"] as const;

function CostDialog({ projectId, row, onClose, onSaved }: {
  projectId: string;
  row: CostRow | null;          // null — создание, иначе редактирование ручной записи
  onClose: () => void;
  onSaved: () => void;
}) {
  const { toast } = useToast();
  const editing = row !== null;
  const [draft, setDraft] = useState({
    category: row?.category ?? "EQUIPMENT",
    amount: row ? String(row.amount) : "",
    currency: (row as (CostRow & { currency?: string }) | null)?.currency ?? "RUB",
    date: row?.date ? String(row.date).slice(0, 10) : "",
    status: row?.status === "ACTUAL" ? "ACTUAL" : "PLANNED",
    description: row?.description ?? "",
  });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const amount = Number(draft.amount);
    if (!Number.isFinite(amount) || amount <= 0) {
      setErr("Сумма должна быть положительным числом. Отрицательные суммы — только сторнирование (действие «Сторнировать» в строке).");
      return;
    }
    if (draft.status === "ACTUAL" && !draft.description.trim()) {
      setErr("Для фактической затраты (ACTUAL) обязательно основание — заполните описание");
      return;
    }
    setBusy(true); setErr(null);
    try {
      const body: Record<string, unknown> = {
        category: draft.category,
        amount,
        currency: draft.currency.trim() || "RUB",
        date: draft.date || null,
        status: draft.status,
        description: draft.description.trim() || null,
      };
      if (editing) {
        await api(`/costs/${row!.id}`, { method: "PATCH", body });
        toast({ title: "Затрата обновлена" });
      } else {
        await api("/costs", { method: "POST", body: { ...body, project_id: projectId, source_type: "MANUAL" } });
        toast({ title: "Затрата создана", description: "Запись зафиксирована в аудите" });
      }
      onSaved(); onClose();
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось сохранить затрату");
    } finally { setBusy(false); }
  }

  return (
    <Dialog open onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{editing ? "Редактирование затраты" : "Новая затрата"}</DialogTitle>
          <DialogDescription>
            Ручная запись (source_type=MANUAL). Затраты заказов и поставок создаются синхронизацией и через эту форму не вводятся.
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label className="text-sm">Категория</Label>
              <Select value={draft.category} onValueChange={(v) => setDraft((d) => ({ ...d, category: v }))}>
                <SelectTrigger aria-label="Категория затрат"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {(Array.from(new Set<string>([...COST_CATEGORIES, draft.category]))).map((c) => (
                    <SelectItem key={c} value={c}>{c}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">Сумма <span className="text-red-500">*</span></Label>
              <Input value={draft.amount} aria-label="Сумма затраты" inputMode="decimal"
                     onChange={(e) => setDraft((d) => ({ ...d, amount: e.target.value }))} />
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">Статус</Label>
              <Select value={draft.status} onValueChange={(v) => setDraft((d) => ({ ...d, status: v }))}>
                <SelectTrigger aria-label="Статус затраты"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {/* ACTUAL нельзя «расконсервировать» обратно в PLANNED — гард D-3 (сервер 422) */}
                  {(draft.status === "ACTUAL" ? ["ACTUAL"] : ["PLANNED", "ACTUAL"]).map((s) => (
                    <SelectItem key={s} value={s}>{statusLabel(s)}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
              {draft.status === "ACTUAL" && !editing && (
                <p className="text-xs text-zinc-400">Для ACTUAL обязательно основание (описание).</p>
              )}
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">Дата</Label>
              <Input type="date" value={draft.date} aria-label="Дата затраты"
                     onChange={(e) => setDraft((d) => ({ ...d, date: e.target.value }))} />
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">Валюта</Label>
              <Input value={draft.currency} aria-label="Валюта" onChange={(e) => setDraft((d) => ({ ...d, currency: e.target.value }))} />
            </div>
          </div>
          <div className="space-y-1.5">
            <Label className="text-sm">Основание {draft.status === "ACTUAL" && <span className="text-red-500">*</span>}</Label>
            <Textarea rows={2} value={draft.description} aria-label="Основание затраты"
                      onChange={(e) => setDraft((d) => ({ ...d, description: e.target.value }))}
                      placeholder="За что: счёт, работа, услуга… (аудируемая запись)" />
          </div>
          {err && <p className="text-sm font-medium text-red-600" role="alert">{err}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy}>{busy ? "Сохраняем…" : editing ? "Сохранить" : "Создать затрату"}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/* ---------------- C-13: ручные поступления (D-3/D-7 через UI) ---------------- */

function RevenueDialog({ projectId, row, onClose, onSaved }: {
  projectId: string;
  row: RevenueRow | null;       // null — создание, иначе редактирование ручной записи
  onClose: () => void;
  onSaved: () => void;
}) {
  const { toast } = useToast();
  const editing = row !== null;
  const [draft, setDraft] = useState({
    source_type: (row?.source_type === "CONTRACT" ? "CONTRACT" : "MANUAL"),
    amount: row ? String(row.amount) : "",
    currency: (row as (RevenueRow & { currency?: string }) | null)?.currency ?? "RUB",
    date: row?.date ? String(row.date).slice(0, 10) : "",
    status: row?.status === "ACTUAL" ? "ACTUAL" : "PLANNED",
    description: row?.description ?? "",
  });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const amount = Number(draft.amount);
    if (!Number.isFinite(amount) || amount <= 0) {
      setErr("Сумма должна быть положительным числом. Отрицательные суммы — только сторнирование (действие «Сторнировать» в строке).");
      return;
    }
    if (draft.status === "ACTUAL" && !draft.description.trim()) {
      setErr("Для фактического поступления (ACTUAL) обязательно основание — заполните описание");
      return;
    }
    setBusy(true); setErr(null);
    try {
      const body: Record<string, unknown> = {
        amount,
        currency: draft.currency.trim() || "RUB",
        date: draft.date || null,
        status: draft.status,
        description: draft.description.trim() || null,
      };
      if (editing) {
        await api(`/revenues/${row!.id}`, { method: "PATCH", body });
        toast({ title: "Поступление обновлено" });
      } else {
        await api("/revenues", { method: "POST", body: { ...body, project_id: projectId, source_type: draft.source_type } });
        toast({ title: "Поступление создано", description: "Запись зафиксирована в аудите" });
      }
      onSaved(); onClose();
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось сохранить поступление");
    } finally { setBusy(false); }
  }

  return (
    <Dialog open onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{editing ? "Редактирование поступления" : "Новое поступление"}</DialogTitle>
          <DialogDescription>
            Поступление по договору (CONTRACT) или ручная запись (MANUAL). Выручка актов создаётся синхронизацией утверждённых актов.
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label className="text-sm">Источник</Label>
              <Select value={draft.source_type} onValueChange={(v) => setDraft((d) => ({ ...d, source_type: v }))} disabled={editing}>
                <SelectTrigger aria-label="Тип источника"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="MANUAL">Ручная запись</SelectItem>
                  <SelectItem value="CONTRACT">Поступление по договору / аванс</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">Сумма <span className="text-red-500">*</span></Label>
              <Input value={draft.amount} aria-label="Сумма поступления" inputMode="decimal"
                     onChange={(e) => setDraft((d) => ({ ...d, amount: e.target.value }))} />
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">Статус</Label>
              <Select value={draft.status} onValueChange={(v) => setDraft((d) => ({ ...d, status: v }))}>
                <SelectTrigger aria-label="Статус поступления"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {/* ACTUAL нельзя перевести обратно в план — гард D-7 (сервер 422) */}
                  {(draft.status === "ACTUAL" ? ["ACTUAL"] : ["PLANNED", "ACTUAL"]).map((s) => (
                    <SelectItem key={s} value={s}>{statusLabel(s)}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
              {draft.status === "ACTUAL" && !editing && (
                <p className="text-xs text-zinc-400">Для ACTUAL обязательно основание (описание). Авансы в признанную выручку не входят.</p>
              )}
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">Дата</Label>
              <Input type="date" value={draft.date} aria-label="Дата поступления"
                     onChange={(e) => setDraft((d) => ({ ...d, date: e.target.value }))} />
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">Валюта</Label>
              <Input value={draft.currency} aria-label="Валюта" onChange={(e) => setDraft((d) => ({ ...d, currency: e.target.value }))} />
            </div>
          </div>
          <div className="space-y-1.5">
            <Label className="text-sm">Основание {draft.status === "ACTUAL" && <span className="text-red-500">*</span>}</Label>
            <Textarea rows={2} value={draft.description} aria-label="Основание поступления"
                      onChange={(e) => setDraft((d) => ({ ...d, description: e.target.value }))}
                      placeholder="За что: платёж по договору, аванс… (аудируемая запись)" />
          </div>
          {err && <p className="text-sm font-medium text-red-600" role="alert">{err}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy}>{busy ? "Сохраняем…" : editing ? "Сохранить" : "Создать поступление"}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/* ---------------- C-13: сторнирование (CORRECTION, D-7) ---------------- */

function CorrectionDialog({ kind, row, onClose, onSaved }: {
  kind: "cost" | "revenue";
  row: CostRow | RevenueRow;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { toast } = useToast();
  const [amount, setAmount] = useState("");
  const [description, setDescription] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const value = Math.abs(Number(amount));
    if (!Number.isFinite(value) || value <= 0) {
      setErr("Сумма сторнирования — положительное число (запись создаётся с отрицательной суммой автоматически)");
      return;
    }
    if (!description.trim()) {
      setErr("Для сторнирования обязательно основание — заполните описание (причину)");
      return;
    }
    setBusy(true); setErr(null);
    try {
      const endpoint = kind === "cost" ? "/costs" : "/revenues";
      const body: Record<string, unknown> = {
        source_type: "CORRECTION",
        source_id: row.id,
        amount: -value,
        description: description.trim(),
      };
      if (kind === "cost") body.category = (row as CostRow).category;
      await api(endpoint, { method: "POST", body });
      toast({ title: "Сторнирование создано", description: "Исходная запись осталась; сумма скорректирована записью CORRECTION" });
      onSaved(); onClose();
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось создать сторнирование");
    } finally { setBusy(false); }
  }

  return (
    <Dialog open onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Сторнирование {kind === "cost" ? "затраты" : "поступления"}</DialogTitle>
          <DialogDescription>
            Создаётся запись CORRECTION со ссылкой на исходную строку. Исходная запись не изменяется и не удаляется.
            Факт нельзя сторнировать больше его суммы.
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <div className="rounded-md border bg-zinc-50 p-2.5 text-sm text-zinc-600">
            Исходная запись: <span className="font-medium">{row.description || "—"}</span> · {fmtMoney(row.amount)} · {statusLabel(row.status)}
          </div>
          <div className="space-y-1.5">
            <Label className="text-sm">Сумма сторнирования <span className="text-red-500">*</span></Label>
            <Input value={amount} aria-label="Сумма сторнирования" inputMode="decimal" autoFocus
                   onChange={(e) => setAmount(e.target.value)} />
            <p className="text-xs text-zinc-400">Положительное число — запись будет создана с суммой −N.</p>
          </div>
          <div className="space-y-1.5">
            <Label className="text-sm">Причина <span className="text-red-500">*</span></Label>
            <Textarea rows={2} value={description} aria-label="Причина сторнирования"
                      onChange={(e) => setDescription(e.target.value)}
                      placeholder="Например: двойной ввод, ошибочная проводка" />
          </div>
          {err && <p className="text-sm font-medium text-red-600" role="alert">{err}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy}>{busy ? "Создаём…" : "Сторнировать"}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/* ---------------- Изменения: CR + базлайны ---------------- */
interface ChangeRequestRow {
  id: string; number: string; type: string; title: string; description: string | null;
  reason: string | null; status: string; financial_impact: number | null;
  schedule_impact_days: number | null; technical_impact: string | null; created_at: string;
}

interface BaselineRow {
  id: string; version_number: number; status: string; approved_at: string | null; created_at: string;
}

interface HandoverResult {
  id: string; readiness: string; overall: number | null;
  scores: Record<string, number | null>; reasons: string[]; blockers: string[];
}

const CR_TYPE_LABELS: Record<string, string> = {
  SCOPE: "Объём работ", SUBSTITUTION: "Замена", QUANTITY: "Количество",
  DEADLINE: "Срок", PRICE: "Цена", DOCUMENTATION: "Документация",
};

const HANDOVER_SCORE_LABELS: Record<string, string> = {
  DOCUMENTATION: "Документы", EQUIPMENT: "Оборудование", EXECUTION: "Работы",
  APPROVALS: "Согласования изменений", ISSUES: "Критические проблемы", FINANCE: "Финансы",
};

/** Статусы CR, из которых доступно согласование/отклонение (projects.py: approve/reject допускают SUBMITTED/ANALYSIS/APPROVAL_REQUIRED). */
const CR_APPROVABLE = ["SUBMITTED", "ANALYSIS", "APPROVAL_REQUIRED"];

/** MASTER SPEC S3 (ТЗ 8.2): сравнение утверждённого baseline с текущим состоянием
 * (GET /projects/{id}/baseline-vs-current) — строки по equipment_id, сделка,
 * открытые CR и честные ограничения (сроки/маржа не фиксировались в снимке). */
interface BaselineDiffData {
  baseline: { id: string; version_number: number; approved_at: string | null; notes: string | null };
  lines: { equipment_id: string | null; name: string | null; baseline_qty: number | null;
           current_qty: number | null; qty_delta: number | null; status: string }[];
  lines_summary: { total: number; changed: number };
  deal: { baseline_value: number | null; current_value: number | null; delta: number | null };
  open_changes: { id: string; number: string; title: string; type: string; status: string;
                  financial_impact: number | null; schedule_impact_days: number | null }[];
  limitations: string[];
}

const BASELINE_DIFF_STATUS_LABELS: Record<string, { label: string; cls: string }> = {
  UNCHANGED: { label: "без изменений", cls: "border-zinc-200 text-zinc-500" },
  INCREASED: { label: "увеличено", cls: "border-emerald-200 text-emerald-700" },
  DECREASED: { label: "уменьшено", cls: "border-amber-200 text-amber-700" },
  ADDED: { label: "добавлено", cls: "border-sky-200 text-sky-700" },
  REMOVED: { label: "убрано", cls: "border-red-200 text-red-700" },
};

function BaselineDiffDialog({ projectId, open, onOpenChange }: {
  projectId: string; open: boolean; onOpenChange: (o: boolean) => void;
}) {
  const [data, setData] = useState<BaselineDiffData | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    setErr(null);
    setData(null);
    api<BaselineDiffData>(`/projects/${projectId}/baseline-vs-current`)
      .then((r) => { if (alive) setData(r); })
      .catch((e) => { if (alive) setErr(e instanceof Error ? e.message : "Не удалось загрузить сравнение"); });
    return () => { alive = false; };
  }, [projectId, open]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>Базлайн vs текущее состояние</DialogTitle>
          <DialogDescription>
            {data
              ? `Базлайн v${data.baseline.version_number} (утверждён ${data.baseline.approved_at ? fmtDateTime(data.baseline.approved_at) : "—"}) · изменённых строк: ${data.lines_summary.changed} из ${data.lines_summary.total}`
              : "Чтение расчёта…"}
          </DialogDescription>
        </DialogHeader>
        {err && <div className="text-sm text-red-600" role="alert">{err}</div>}
        {!err && !data && <Skeleton className="h-48" />}
        {data && (
          <div className="space-y-4">
            <div className="grid gap-2 text-sm sm:grid-cols-3">
              <div className="rounded-lg border p-3">
                <div className="text-xs font-medium text-zinc-500">Стоимость сделки (baseline)</div>
                <div className="font-semibold">{data.deal.baseline_value == null ? "—" : fmtMoney(data.deal.baseline_value)}</div>
              </div>
              <div className="rounded-lg border p-3">
                <div className="text-xs font-medium text-zinc-500">Стоимость сделки (текущая)</div>
                <div className="font-semibold">{fmtMoney(data.deal.current_value ?? 0)}</div>
              </div>
              <div className="rounded-lg border p-3">
                <div className="text-xs font-medium text-zinc-500">Δ сделки</div>
                <div className={cn("font-semibold", (data.deal.delta ?? 0) === 0 ? "" : (data.deal.delta ?? 0) > 0 ? "text-emerald-600" : "text-red-600")}>
                  {data.deal.delta == null ? "—" : fmtMoney(data.deal.delta)}
                </div>
              </div>
            </div>
            <div className="max-h-72 overflow-y-auto rounded-lg border">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Позиция</TableHead>
                    <TableHead className="text-right">Baseline</TableHead>
                    <TableHead className="text-right">Текущая</TableHead>
                    <TableHead className="text-right">Δ</TableHead>
                    <TableHead>Статус</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {data.lines.map((l) => {
                    const st = BASELINE_DIFF_STATUS_LABELS[l.status] ?? { label: l.status, cls: "" };
                    return (
                      <TableRow key={l.equipment_id ?? l.name ?? Math.random()}>
                        <TableCell className="max-w-[240px] truncate">{l.name ?? "—"}</TableCell>
                        <TableCell className="text-right">{l.baseline_qty == null ? "—" : fmtNum(l.baseline_qty)}</TableCell>
                        <TableCell className="text-right">{l.current_qty == null ? "—" : fmtNum(l.current_qty)}</TableCell>
                        <TableCell className={cn("text-right font-medium",
                          l.qty_delta == null ? "" : l.qty_delta > 0 ? "text-emerald-600" : l.qty_delta < 0 ? "text-red-600" : "")}>
                          {l.qty_delta == null ? "—" : (l.qty_delta > 0 ? `+${fmtNum(l.qty_delta)}` : fmtNum(l.qty_delta))}
                        </TableCell>
                        <TableCell><Badge variant="outline" className={st.cls}>{st.label}</Badge></TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </div>
            {data.open_changes.length > 0 && (
              <div>
                <div className="text-xs font-semibold text-zinc-500">Открытые запросы на изменение</div>
                <ul className="mt-1 space-y-1 text-sm">
                  {data.open_changes.map((c) => (
                    <li key={c.id} className="flex flex-wrap items-center gap-2">
                      <Badge variant="outline">{c.number}</Badge>
                      <span>{c.title}</span>
                      <Badge variant="outline" className={toneBadge(c.status)}>{statusLabel(c.status)}</Badge>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {data.limitations.length > 0 && (
              <Alert>
                <AlertDescription>
                  <ul className="list-disc pl-4 text-xs text-zinc-500">
                    {data.limitations.map((l, i) => <li key={i}>{l}</li>)}
                  </ul>
                </AlertDescription>
              </Alert>
            )}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

function ChangesTab({ projectId, me }: { projectId: string; me?: Me }) {
  const { toast } = useToast();
  const [crs, setCrs] = useState<ChangeRequestRow[] | null>(null);
  const [crErr, setCrErr] = useState<string | null>(null);
  const [baselines, setBaselines] = useState<BaselineRow[] | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [baselineNotesOpen, setBaselineNotesOpen] = useState(false);
  // MASTER SPEC S3 (ТЗ 8.2): сравнение утверждённого baseline с текущим состоянием
  const [diffOpen, setDiffOpen] = useState(false);
  const [baselineNotes, setBaselineNotes] = useState("");
  const [approveBaselineId, setApproveBaselineId] = useState<string | null>(null);
  const [rejectFor, setRejectFor] = useState<ChangeRequestRow | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const canCreate = me ? can(me.permissions, "change.create") : false;
  const canApprove = me ? can(me.permissions, "change.approve") : false;
  const canBaseline = me ? can(me.permissions, "project.update") : false;

  const load = useCallback(() => {
    apiList<ChangeRequestRow>(`/change-requests?project_id=${projectId}&page_size=100`)
      .then((r) => { setCrs(r.rows); setCrErr(null); })
      .catch((e) => { setCrErr(e instanceof Error ? e.message : "Ошибка загрузки изменений"); setCrs([]); });
    api<BaselineRow[]>(`/projects/${projectId}/baselines`)
      .then(setBaselines)
      .catch(() => setBaselines([]));
  }, [projectId]);
  useEffect(() => { load(); }, [load]);

  /** Workflow-действие над CR; возвращает успех — диалог отклонения закрывается только при удаче. */
  async function crAction(cr: ChangeRequestRow, action: "submit" | "approve" | "reject", body?: Record<string, unknown>): Promise<boolean> {
    setBusyId(cr.id);
    try {
      await api(`/changes/${cr.id}/${action}`, { method: "POST", body: body ?? {} });
      toast({
        title: `${cr.number}: ${action === "submit" ? "отправлен на анализ" : action === "approve" ? "согласован" : "отклонён"}`,
      });
      load();
      return true;
    } catch (e) {
      toast({ title: "Действие не выполнено", description: e instanceof Error ? e.message : "—", variant: "destructive" });
      return false;
    } finally {
      setBusyId(null);
    }
  }

  async function createBaseline() {
    setBusyId("__baseline");
    try {
      const res = await api<{ id: string; version_number: number; status: string }>(
        `/projects/${projectId}/baselines`,
        { method: "POST", body: baselineNotes.trim() ? { notes: baselineNotes.trim() } : {} },
      );
      toast({ title: `Базлайн v${res.version_number} создан`, description: "Утвердите его, чтобы зафиксировать план проекта" });
      setBaselineNotesOpen(false);
      setBaselineNotes("");
      load();
    } catch (e) {
      toast({ title: "Не удалось создать базлайн", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally {
      setBusyId(null);
    }
  }

  async function doApproveBaseline(b: BaselineRow) {
    setBusyId(b.id);
    try {
      await api(`/baselines/${b.id}/approve`, { method: "POST", body: {} });
      toast({ title: `Базлайн v${b.version_number} утверждён`, description: "Теперь он неизменяем — изменения только через CR" });
      load();
    } catch (e) {
      toast({ title: "Не удалось утвердить базлайн", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally {
      setBusyId(null);
    }
  }

  const approveBaseline = baselines?.find((b) => b.id === approveBaselineId) ?? null;
  const hasApprovedBaseline = baselines?.some((b) => b.status === "APPROVED") ?? false;

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <CardTitle className="text-base">Запросы на изменение (Change Requests)</CardTitle>
              <CardDescription>
                Любое существенное изменение фиксируется CR: Черновик → Отправлено → Анализ → Требует согласования → Согласовано/Отклонено
              </CardDescription>
            </div>
            {canCreate && (
              <Button size="sm" onClick={() => setCreateOpen(true)} aria-label="Создать запрос на изменение">
                <Plus className="mr-1 h-4 w-4" /> Создать CR
              </Button>
            )}
          </div>
        </CardHeader>
        <CardContent className="space-y-3">
          {crErr && <Alert variant="destructive"><AlertDescription>{crErr}</AlertDescription></Alert>}
          {crs === null && !crErr && <Skeleton className="h-24" />}
          {crs !== null && crs.length === 0 && !crErr && (
            <div className="py-6 text-center text-sm text-zinc-400">
              Изменений нет — проект исполняется по зафиксированному базлайну
            </div>
          )}
          {crs !== null && crs.length > 0 && (
            <div className="max-h-96 space-y-3 overflow-y-auto pr-1">
              {crs.map((cr) => (
                <div key={cr.id} className="rounded-lg border p-4">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="font-medium">{cr.title}</div>
                      <div className="text-xs text-zinc-500">
                        {cr.number} · {CR_TYPE_LABELS[cr.type] ?? cr.type} · создан {fmtDateTime(cr.created_at)}
                      </div>
                    </div>
                    <Badge variant="outline" className={cn("shrink-0", toneBadge(cr.status))}>{statusLabel(cr.status)}</Badge>
                  </div>
                  {cr.description && <p className="mt-2 text-sm text-zinc-600">{cr.description}</p>}
                  {cr.reason && <p className="mt-1 text-xs text-zinc-500">Причина: {cr.reason}</p>}
                  {(cr.financial_impact != null || cr.schedule_impact_days != null || cr.technical_impact) && (
                    <div className="mt-2 flex flex-wrap gap-2 text-xs">
                      {cr.financial_impact != null && (
                        <Badge variant="outline">Ручная оценка: {fmtMoney(cr.financial_impact)}</Badge>
                      )}
                      {cr.schedule_impact_days != null && (
                        <Badge variant="outline">Срок: +{fmtNum(cr.schedule_impact_days)} дн.</Badge>
                      )}
                      {cr.technical_impact && (
                        <Badge variant="outline" className="max-w-full truncate" title={cr.technical_impact}>
                          Техническое: {cr.technical_impact}
                        </Badge>
                      )}
                    </div>
                  )}
                  <CrImpactSection cr={cr} me={me} onApplied={load} />
                  {((cr.status === "DRAFT" && canCreate) || (CR_APPROVABLE.includes(cr.status) && canApprove)) && (
                    <div className="mt-3 flex flex-wrap gap-2">
                      {cr.status === "DRAFT" && canCreate && (
                        <Button size="sm" variant="outline" disabled={busyId === cr.id}
                                onClick={() => void crAction(cr, "submit")}>
                          {busyId === cr.id ? <Loader2 className="mr-1 h-3 w-3 animate-spin" /> : <Play className="mr-1 h-3 w-3" />}
                          Отправить на анализ
                        </Button>
                      )}
                      {CR_APPROVABLE.includes(cr.status) && canApprove && (
                        <>
                          <Button size="sm" disabled={busyId === cr.id} onClick={() => void crAction(cr, "approve")}>
                            {busyId === cr.id ? <Loader2 className="mr-1 h-3 w-3 animate-spin" /> : <Check className="mr-1 h-3 w-3" />}
                            Согласовать
                          </Button>
                          <Button size="sm" variant="destructive" disabled={busyId === cr.id}
                                  onClick={() => setRejectFor(cr)}>
                            <X className="mr-1 h-3 w-3" /> Отклонить
                          </Button>
                        </>
                      )}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <CardTitle className="text-base">Базлайны проекта</CardTitle>
              <CardDescription>
                Контрольная версия плана; после утверждения — immutable, изменения только через CR
              </CardDescription>
            </div>
            {canBaseline && (
              <div className="flex flex-wrap gap-2">
                {hasApprovedBaseline && (
                  <Button size="sm" variant="outline" onClick={() => setDiffOpen(true)}
                          aria-label="Сравнить базлайн с текущим состоянием">
                    <GitCompare className="mr-1 h-4 w-4" /> Сравнить с текущим
                  </Button>
                )}
                <Button size="sm" variant="outline" disabled={hasApprovedBaseline}
                        onClick={() => setBaselineNotesOpen(true)}
                        aria-label="Зафиксировать новый базлайн">
                  <Plus className="mr-1 h-4 w-4" /> Зафиксировать базлайн
                </Button>
              </div>
            )}
          </div>
        </CardHeader>
        <CardContent className="space-y-2">
          {baselines === null && <Skeleton className="h-20" />}
          {baselines !== null && baselines.length === 0 && (
            <div className="py-4 text-center text-sm text-zinc-400">
              Базлайнов нет — зафиксируйте текущее состояние проекта, чтобы отслеживать отклонения
            </div>
          )}
          {baselines?.map((b) => (
            <div key={b.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border p-3">
              <div className="text-sm font-medium">Базлайн v{b.version_number}</div>
              <div className="flex flex-wrap items-center gap-2 text-xs text-zinc-500">
                <span>создан {fmtDateTime(b.created_at)}</span>
                {b.approved_at && <span>· утверждён {fmtDateTime(b.approved_at)}</span>}
                <Badge variant="outline" className={toneBadge(b.status)}>{statusLabel(b.status)}</Badge>
                {b.status === "DRAFT" && canBaseline && (
                  <Button size="sm" variant="outline" className="h-7 px-2 text-xs" disabled={busyId === b.id}
                          onClick={() => setApproveBaselineId(b.id)}>
                    <Check className="mr-1 h-3 w-3" /> Утвердить
                  </Button>
                )}
              </div>
            </div>
          ))}
          {hasApprovedBaseline && (
            <p className="text-xs text-zinc-400">
              Утверждённый базлайн существует — создание нового заблокировано. Дальнейшие изменения фиксируются запросами на изменение (CR).
            </p>
          )}
        </CardContent>
      </Card>

      <CreateCrDialog projectId={projectId} me={me} open={createOpen}
                      onOpenChange={setCreateOpen} onCreated={load} />

      {diffOpen && <BaselineDiffDialog projectId={projectId} open={diffOpen} onOpenChange={setDiffOpen} />}

      {rejectFor && (
        <RejectCrDialog
          cr={rejectFor}
          busy={busyId === rejectFor.id}
          onClose={() => setRejectFor(null)}
          onConfirm={async (comment) => {
            const success = await crAction(rejectFor, "reject", { comment });
            if (success) setRejectFor(null);
          }}
        />
      )}

      <Dialog open={baselineNotesOpen} onOpenChange={setBaselineNotesOpen}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Новый базлайн</DialogTitle>
            <DialogDescription>
              Зафиксирует текущее подтверждённое состояние проекта (позиции и стоимость договора) как базлайн.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-1">
            <Label htmlFor="baseline-notes">Заметка (необязательно)</Label>
            <Textarea id="baseline-notes" rows={3} value={baselineNotes}
                      onChange={(e) => setBaselineNotes(e.target.value)}
                      placeholder="Например: фиксация плана до старта второй фазы" aria-label="Заметка к базлайну" />
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setBaselineNotesOpen(false)} disabled={busyId === "__baseline"}>Отмена</Button>
            <Button onClick={() => void createBaseline()} disabled={busyId === "__baseline"}>
              {busyId === "__baseline" && <Loader2 className="mr-1 h-4 w-4 animate-spin" />} Создать
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <AlertDialog open={approveBaselineId !== null} onOpenChange={(o) => { if (!o) setApproveBaselineId(null); }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Утвердить базлайн{approveBaseline ? ` v${approveBaseline.version_number}` : ""}?</AlertDialogTitle>
            <AlertDialogDescription>
              После утверждения базлайн становится неизменяемым (immutable). Дальнейшие изменения проекта фиксируются только через запросы на изменение (CR).
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Отмена</AlertDialogCancel>
            <AlertDialogAction onClick={() => {
              const b = approveBaseline;
              setApproveBaselineId(null);
              if (b) void doApproveBaseline(b);
            }}>
              Утвердить
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

/** Диалог создания CR: поля write_fields спека change-requests (resources.py). Номер генерируется на бэкенде.
 *  P0-7: редактор позиций изменения (БЫЛО → СТАЛО по позициям текущей версии спецификации). */
interface SpecItemOption {
  id: string; name: string; quantity: number; unit: string | null;
  unit_price: number | null; part_number: string | null;
}

interface CrDraftItem {
  spec_item_id: string;
  new_qty: string;
  new_price: string;
}

function CreateCrDialog({ projectId, me, open, onOpenChange, onCreated }: {
  projectId: string;
  me?: Me;
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onCreated: () => void;
}) {
  const { toast } = useToast();
  const [type, setType] = useState("SCOPE");
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [reason, setReason] = useState("");
  const [financialImpact, setFinancialImpact] = useState("");
  const [scheduleImpact, setScheduleImpact] = useState("");
  const [technicalImpact, setTechnicalImpact] = useState("");
  const [specItems, setSpecItems] = useState<SpecItemOption[] | null>(null);
  const [draftItems, setDraftItems] = useState<CrDraftItem[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  // Текущая версия спецификации проекта — для выбора позиций изменения (P0-7).
  useEffect(() => {
    if (!open || specItems !== null) return;
    api<{ versions: { id: string }[]; current_version_id?: string | null }[]>(
      `/projects/${projectId}/specifications`)
      .then(async (specs) => {
        const spec = specs.find((s) => s.current_version_id) ?? specs[0];
        const verId = spec?.current_version_id ?? spec?.versions?.at(-1)?.id;
        if (!verId) { setSpecItems([]); return; }
        const items = await api<SpecItemOption[]>(`/specifications/${verId}/items`);
        setSpecItems(items);
      })
      .catch(() => setSpecItems([]));
  }, [open, projectId, specItems]);

  function reset() {
    setType("SCOPE"); setTitle(""); setDescription(""); setReason("");
    setFinancialImpact(""); setScheduleImpact(""); setTechnicalImpact(""); setErr(null);
    setDraftItems([]);
  }

  function addDraftItem() {
    const first = specItems?.[0];
    if (!first) return;
    setDraftItems((rows) => [...rows, { spec_item_id: first.id, new_qty: "", new_price: "" }]);
  }

  async function submit() {
    if (!title.trim()) { setErr("Укажите название изменения"); return; }
    setBusy(true); setErr(null);
    const body: Record<string, unknown> = { project_id: projectId, type, title: title.trim() };
    if (description.trim()) body.description = description.trim();
    if (reason.trim()) body.reason = reason.trim();
    if (technicalImpact.trim()) body.technical_impact = technicalImpact.trim();
    if (financialImpact.trim() && !Number.isNaN(Number(financialImpact))) body.financial_impact = Number(financialImpact);
    if (scheduleImpact.trim() && !Number.isNaN(Number(scheduleImpact))) body.schedule_impact_days = Number(scheduleImpact);
    if (me) body.requested_by = me.user.id;
    try {
      const created = await api<ChangeRequestRow>("/change-requests", { method: "POST", body });
      // Позиции изменения — только в черновике; ошибка добавления не теряет CR.
      let itemsFailed = 0;
      for (const d of draftItems) {
        const si = specItems?.find((s) => s.id === d.spec_item_id);
        if (!si) continue;
        const new_value: Record<string, unknown> = {};
        if (d.new_qty.trim() && !Number.isNaN(Number(d.new_qty))) new_value.quantity = Number(d.new_qty);
        if (d.new_price.trim() && !Number.isNaN(Number(d.new_price))) new_value.unit_price = Number(d.new_price);
        if (Object.keys(new_value).length === 0) continue;
        const old_value: Record<string, unknown> = { quantity: Number(si.quantity) };
        if (si.unit_price != null) old_value.unit_price = Number(si.unit_price);
        try {
          await api(`/changes/${created.id}/items`, {
            method: "POST",
            body: { entity_id: si.id, field_name: new_value.unit_price !== undefined ? "unit_price" : "quantity",
                    old_value, new_value },
          });
        } catch { itemsFailed += 1; }
      }
      toast({
        title: `Запрос на изменение ${created.number} создан`,
        description: itemsFailed
          ? `Статус «Черновик»; ${itemsFailed} позиц. не добавлено — проверьте вручную`
          : `Статус «Черновик»${draftItems.length ? ", позиции изменения добавлены" : ""} — отправьте его на анализ`,
      });
      reset();
      onOpenChange(false);
      onCreated();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Не удалось создать запрос на изменение");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Запрос на изменение</DialogTitle>
          <DialogDescription>Опишите изменение — номер CR присваивается автоматически. Позиции (БЫЛО → СТАЛО) дают системе возможность рассчитать последствия</DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="space-y-1">
            <Label>Тип изменения</Label>
            <Select value={type} onValueChange={setType}>
              <SelectTrigger aria-label="Тип изменения"><SelectValue /></SelectTrigger>
              <SelectContent>
                {Object.entries(CR_TYPE_LABELS).map(([value, label]) => (
                  <SelectItem key={value} value={value}>{label}</SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1">
            <Label htmlFor="cr-title">Название *</Label>
            <Input id="cr-title" value={title} onChange={(e) => { setTitle(e.target.value); setErr(null); }}
                   placeholder="Например: замена щита ЩРН-12 на 24 модуля" aria-label="Название изменения" />
          </div>
          <div className="space-y-1">
            <Label htmlFor="cr-description">Описание</Label>
            <Textarea id="cr-description" rows={2} value={description}
                      onChange={(e) => setDescription(e.target.value)}
                      placeholder="Что именно меняется" aria-label="Описание изменения" />
          </div>
          <div className="space-y-1">
            <Label htmlFor="cr-reason">Причина</Label>
            <Textarea id="cr-reason" rows={2} value={reason}
                      onChange={(e) => setReason(e.target.value)}
                      placeholder="Почему возникла необходимость" aria-label="Причина изменения" />
          </div>

          <div className="space-y-2 rounded-lg border p-3">
            <div className="flex items-center justify-between gap-2">
              <Label className="text-sm">Позиции изменения (БЫЛО → СТАЛО)</Label>
              <Button type="button" size="sm" variant="outline" className="h-7 px-2 text-xs"
                      disabled={!specItems || specItems.length === 0}
                      onClick={addDraftItem} aria-label="Добавить позицию изменения">
                <Plus className="mr-1 h-3 w-3" /> Добавить позицию
              </Button>
            </div>
            {specItems === null && <Skeleton className="h-10" />}
            {specItems !== null && specItems.length === 0 && (
              <p className="text-xs text-zinc-500">У проекта нет позиций спецификации — изменение задаётся без позиций.</p>
            )}
            {specItems !== null && specItems.length > 0 && draftItems.length === 0 && (
              <p className="text-xs text-zinc-500">Позиции не заданы — анализ последствий будет неполным.</p>
            )}
            {draftItems.map((d, idx) => {
              const si = specItems?.find((s) => s.id === d.spec_item_id);
              return (
                <div key={idx} className="space-y-1.5 rounded-md border bg-zinc-50/60 p-2">
                  <div className="flex items-center gap-2">
                    <Select value={d.spec_item_id}
                            onValueChange={(v) => setDraftItems((rows) => rows.map((r, i) => i === idx ? { ...r, spec_item_id: v } : r))}>
                      <SelectTrigger className="h-8 flex-1 text-xs" aria-label={`Позиция ${idx + 1}`}>
                        <SelectValue placeholder="Позиция спецификации" />
                      </SelectTrigger>
                      <SelectContent>
                        {specItems?.map((s) => (
                          <SelectItem key={s.id} value={s.id}>
                            {s.name} ({fmtNum(s.quantity)} {s.unit ?? "шт"})
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                    <Button type="button" size="sm" variant="ghost" className="h-8 w-8 px-0 text-zinc-500"
                            onClick={() => setDraftItems((rows) => rows.filter((_, i) => i !== idx))}
                            aria-label={`Удалить позицию ${idx + 1}`}>
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                  <div className="text-[11px] text-zinc-500">
                    БЫЛО: {fmtNum(si?.quantity ?? 0)} {si?.unit ?? "шт"}
                    {si?.unit_price != null && ` · ${fmtMoney(si.unit_price)}`}
                  </div>
                  <div className="grid grid-cols-2 gap-2">
                    <Input className="h-8 text-xs" type="number" inputMode="decimal"
                           placeholder="СТАЛО: количество"
                           aria-label="Новое количество"
                           value={d.new_qty}
                           onChange={(e) => setDraftItems((rows) => rows.map((r, i) => i === idx ? { ...r, new_qty: e.target.value } : r))} />
                    <Input className="h-8 text-xs" type="number" inputMode="decimal"
                           placeholder="СТАЛО: цена, ₽"
                           aria-label="Новая цена"
                           value={d.new_price}
                           onChange={(e) => setDraftItems((rows) => rows.map((r, i) => i === idx ? { ...r, new_price: e.target.value } : r))} />
                  </div>
                </div>
              );
            })}
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <Label htmlFor="cr-financial">Ручная оценка финансов, ₽</Label>
              <Input id="cr-financial" type="number" inputMode="decimal" value={financialImpact}
                     onChange={(e) => setFinancialImpact(e.target.value)} placeholder="необязательно" aria-label="Ручная оценка финансов, ₽" />
            </div>
            <div className="space-y-1">
              <Label htmlFor="cr-schedule">Влияние на срок, дней</Label>
              <Input id="cr-schedule" type="number" inputMode="numeric" value={scheduleImpact}
                     onChange={(e) => setScheduleImpact(e.target.value)} placeholder="0" aria-label="Влияние на срок, дней" />
            </div>
          </div>
          <div className="space-y-1">
            <Label htmlFor="cr-technical">Техническое влияние</Label>
            <Textarea id="cr-technical" rows={2} value={technicalImpact}
                      onChange={(e) => setTechnicalImpact(e.target.value)}
                      placeholder="Влияние на проектные решения" aria-label="Техническое влияние" />
          </div>
          {err && <p className="text-xs text-red-600">{err}</p>}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>Отмена</Button>
          <Button onClick={() => void submit()} disabled={busy}>
            {busy && <Loader2 className="mr-1 h-4 w-4 animate-spin" />} Создать CR
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** Диалог отклонения CR: причина обязательна (попадает в аудит, ChangeActionIn.comment). */
function RejectCrDialog({ cr, busy, onClose, onConfirm }: {
  cr: ChangeRequestRow;
  busy: boolean;
  onClose: () => void;
  onConfirm: (comment: string) => void;
}) {
  const [comment, setComment] = useState("");
  const [err, setErr] = useState<string | null>(null);
  return (
    <Dialog open onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Отклонить {cr.number}</DialogTitle>
          <DialogDescription>Укажите причину отклонения — она сохранится в истории изменения</DialogDescription>
        </DialogHeader>
        <div className="space-y-1">
          <Label htmlFor="cr-reject-comment">Причина отклонения *</Label>
          <Textarea id="cr-reject-comment" rows={3} value={comment}
                    onChange={(e) => { setComment(e.target.value); setErr(null); }}
                    placeholder="Например: влияние на срок не согласовано с заказчиком" aria-label="Причина отклонения" />
          {err && <p className="text-xs text-red-600">{err}</p>}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={busy}>Отмена</Button>
          <Button variant="destructive" disabled={busy}
                  onClick={() => {
                    if (!comment.trim()) { setErr("Укажите причину отклонения"); return; }
                    onConfirm(comment.trim());
                  }}>
            {busy && <Loader2 className="mr-1 h-4 w-4 animate-spin" />} Отклонить
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/* ---------------- P0-7: Change Impact Propagation (БЫЛО → СТАЛО → ПОСЛЕДСТВИЯ) ---------------- */
interface CrItemRow {
  id: string; entity_type: string; entity_id: string; field_name: string | null;
  old_value: Record<string, unknown> | null; new_value: Record<string, unknown> | null; reason: string | null;
}

interface ImpactEvidence { source_type?: string | null; source_id?: string | null; ref?: string | null; note?: string | null }

interface ImpactFinding {
  id: string | null; category: string; kind: string; severity: string; title: string;
  description: string | null;
  before: Record<string, unknown> | null; after: Record<string, unknown> | null;
  delta: Record<string, unknown> | null;
  evidence: ImpactEvidence[]; action: string | null; issue_id: string | null;
}

interface ImpactPayload {
  run: { id: string; status: string; created_at: string; totals: Record<string, unknown> } | null;
  findings: ImpactFinding[]; totals: Record<string, unknown>; hint?: string;
}

/** Порядок и подписи категорий последствий (серверная семантика P0-7). */
const IMPACT_CATEGORIES: readonly { key: string; label: string }[] = [
  { key: "TECHNICAL", label: "Техническое влияние" },
  { key: "PROCUREMENT", label: "Закупки" },
  { key: "SUPPLY", label: "Поставки" },
  { key: "COST", label: "Себестоимость" },
  { key: "REVENUE", label: "Доход" },
  { key: "MARGIN", label: "Маржа" },
  { key: "SCHEDULE", label: "Срок" },
  { key: "RISK", label: "Риски" },
  { key: "WORK", label: "Работы" },
];

const IMPACT_KIND_LABELS: Record<string, string> = {
  QUANTITY_CHANGE: "Количество", PRICE_CHANGE: "Цена", ADDITIONAL_ORDER: "Дозаказ",
  CANCELLATION: "Излишек заказа", PARTIAL_RECEIVED: "Частичная приёмка",
  INSTALLED_CONFLICT: "Уже смонтировано", DATE_SHIFT: "Сдвиг срока",
  NO_DATA: "Нет данных", INFO: "Информация",
};

const IMPACT_DELTA_LABELS: Record<string, string> = {
  quantity: "Кол-во", unit_price: "Цена", cost: "Себестоимость", margin: "Маржа",
  margin_pp: "Маржа, п.п.", days: "Сдвиг", additional_need: "Доп. потребность",
  cancelable_unreceived: "Можно отменить (не получено)", planned_cost: "Стоимость дозаказа",
  refund_potential: "Потенциал возврата", revenue: "Доход",
};

/** Компактное форматирование значения дельты (деньги/дни/п.п./штуки). */
function fmtDeltaValue(key: string, value: unknown): string {
  if (value === null || value === undefined) return "UNKNOWN";
  const raw = Number(value);
  const n = Math.abs(raw) < 0.005 ? 0 : raw; // -0 → 0 (косметика нулевых дельт)
  const sign = n > 0 ? "+" : "";
  if (["cost", "margin", "planned_cost", "refund_potential"].includes(key)) return `${sign}${fmtMoney(n)}`;
  if (key === "margin_pp") return `${sign}${fmtNum(n)} п.п.`;
  if (key === "days") return `${sign}${fmtNum(n)} дн.`;
  if (Number.isFinite(n)) return `${sign}${fmtNum(n)}`;
  return String(value);
}

/** Позиции CR: структурированное БЫЛО → СТАЛО (одной строкой на позицию). */
function CrItemsSummary({ crId }: { crId: string }) {
  const [items, setItems] = useState<CrItemRow[] | null>(null);
  useEffect(() => {
    api<CrItemRow[]>(`/changes/${crId}/items`).then(setItems).catch(() => setItems([]));
  }, [crId]);
  if (items === null) return <Skeleton className="h-12" />;
  if (items.length === 0) return (
    <p className="text-xs text-zinc-500">Позиции изменения не заданы — анализ невозможен.</p>
  );
  return (
    <ul className="space-y-1">
      {items.map((it) => {
        const oldQty = it.old_value?.quantity;
        const newQty = it.new_value?.quantity;
        const oldPrice = it.old_value?.unit_price;
        const newPrice = it.new_value?.unit_price;
        return (
          <li key={it.id} className="rounded-md border bg-zinc-50/60 px-2.5 py-1.5 text-xs">
            <span className="font-medium">{it.entity_type === "specification_item" ? "Позиция спецификации" : it.entity_type}</span>
            {" · "}
            {oldQty !== undefined && newQty !== undefined && <span>{fmtNum(oldQty as number)} → {fmtNum(newQty as number)} шт. </span>}
            {oldPrice !== undefined && newPrice !== undefined && <span>{fmtMoney(oldPrice as number)} → {fmtMoney(newPrice as number)}</span>}
            {it.reason && <span className="text-zinc-500"> — {it.reason}</span>}
          </li>
        );
      })}
    </ul>
  );
}

/**
 * P0-7: панель «Анализ влияния» на карточке CR.
 * Раскрытие подгружает позиции и последний прогон; «Анализировать» выполняет
 * пересчёт (auto_issues=true — значимые последствия HIGH/CRITICAL создают
 * Issues с дедупом). Анализ не меняет проект; «Применить» — только для
 * APPROVED и правом change.approve.
 */
function CrImpactSection({ cr, me, onApplied }: { cr: ChangeRequestRow; me?: Me; onApplied: () => void }) {
  const { toast } = useToast();
  const [open, setOpen] = useState(false);
  const [loadedOnce, setLoadedOnce] = useState(false);
  const [impact, setImpact] = useState<ImpactPayload | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmApply, setConfirmApply] = useState(false);

  const canAnalyze = me ? can(me.permissions, "change.read") : false;
  const canApply = me ? can(me.permissions, "change.approve") && cr.status === "APPROVED" : false;

  useEffect(() => {
    if (!open || loadedOnce) return;
    setLoadedOnce(true);
    api<ImpactPayload>(`/changes/${cr.id}/impact`).then(setImpact).catch(() => setImpact(null));
  }, [open, loadedOnce, cr.id]);

  async function runAnalyze() {
    setBusy(true);
    try {
      const res = await api<ImpactPayload>(`/changes/${cr.id}/analyze`, { method: "POST", body: { auto_issues: true } });
      setImpact(res);
      const maxSev = res.totals?.max_severity;
      toast({
        title: `Анализ ${cr.number} выполнен`,
        description: `Находок: ${res.findings.length}${maxSev ? ` · максимум: ${statusLabel(maxSev)}` : ""}`,
      });
    } catch (e) {
      toast({ title: "Анализ не выполнен", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally {
      setBusy(false);
    }
  }

  async function applyChange() {
    setBusy(true);
    try {
      const res = await api<{ applied: boolean; version_number: number; items_changed: number }>(
        `/changes/${cr.id}/apply`, { method: "POST" });
      toast({
        title: `${cr.number} применено`,
        description: `Спецификация обновлена (версия v${res.version_number}, позиций изменено: ${res.items_changed})`,
      });
      setConfirmApply(false);
      setOpen(false);
      onApplied();
    } catch (e) {
      toast({ title: "Применение не выполнено", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally {
      setBusy(false);
    }
  }

  const totals = impact?.totals ?? null;
  const findings = impact?.findings ?? [];
  const grouped = IMPACT_CATEGORIES
    .map(({ key, label }) => ({ key, label, rows: findings.filter((f) => f.category === key) }))
    .filter((g) => g.rows.length > 0);

  return (
    <div className="mt-3 border-t pt-3">
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="outline" className="h-7 px-2 text-xs"
                onClick={() => setOpen((o) => !o)} aria-expanded={open}
                aria-label={`Анализ влияния ${cr.number}`}>
          {open ? <ChevronUp className="mr-1 h-3 w-3" /> : <GitCompare className="mr-1 h-3 w-3" />}
          Анализ влияния
        </Button>
        {canAnalyze && (
          <Button size="sm" variant="ghost" className="h-7 px-2 text-xs" disabled={busy}
                  onClick={() => void runAnalyze()}
                  aria-label={`Пересчитать влияние ${cr.number}`}>
            {busy ? <Loader2 className="mr-1 h-3 w-3 animate-spin" /> : <Play className="mr-1 h-3 w-3" />}
            Анализировать
          </Button>
        )}
        {canApply && (
          <Button size="sm" variant="default" className="h-7 px-2 text-xs" disabled={busy}
                  onClick={() => setConfirmApply(true)}
                  aria-label={`Применить изменение ${cr.number}`}>
            <CheckCircle2 className="mr-1 h-3 w-3" /> Применить изменение
          </Button>
        )}
        {totals && typeof totals.max_severity === "string" && (
          <Badge variant="outline" className={cn("text-[10px]", severityBadge(totals.max_severity))}>
            Максимум: {statusLabel(totals.max_severity)}
          </Badge>
        )}
      </div>

      {open && (
        <div className="mt-3 space-y-3">
          <div>
            <div className="mb-1.5 text-xs font-semibold text-zinc-500">Позиции изменения (БЫЛО → СТАЛО)</div>
            <CrItemsSummary crId={cr.id} />
          </div>

          {impact && !impact.run && (
            <p className="rounded-md border border-dashed px-3 py-2 text-xs text-zinc-500">
              {impact.hint ?? "Анализ ещё не выполнялся — нажмите «Анализировать»"}
            </p>
          )}

          {totals && (
            <div className="flex flex-wrap gap-2 text-xs">
              <Badge variant="outline">Δ себестоимости: {totals.delta_cost == null ? "UNKNOWN" : fmtDeltaValue("cost", totals.delta_cost)}</Badge>
              <Badge variant="outline">Δ маржи: {totals.delta_margin == null ? "UNKNOWN" : fmtDeltaValue("margin", totals.delta_margin)}</Badge>
              <Badge variant="outline">Маржа, п.п.: {totals.margin_pp == null ? "UNKNOWN" : fmtDeltaValue("margin_pp", totals.margin_pp)}</Badge>
              <Badge variant="outline">Доп. потребность: {totals.additional_quantity == null ? "—" : `${fmtNum(totals.additional_quantity as number)} шт.`}</Badge>
              <Badge variant="outline">Δ дохода: {totals.revenue_delta == null ? "UNKNOWN" : fmtDeltaValue("revenue", totals.revenue_delta)}</Badge>
              {typeof totals.baseline === "object" && totals.baseline !== null
                && (totals.baseline as Record<string, unknown>).available === true && (
                <Badge variant="outline">Базлайн v{String((totals.baseline as Record<string, unknown>).version_number ?? "—")}</Badge>
              )}
            </div>
          )}

          <div className="max-h-96 space-y-3 overflow-y-auto pr-1">
            {grouped.map(({ key, label, rows }) => (
              <div key={key} className="rounded-lg border p-3">
                <div className="mb-2 text-xs font-semibold uppercase tracking-wide text-zinc-500">{label}</div>
                <ul className="space-y-2">
                  {rows.map((f) => (
                    <li key={f.id ?? `${f.category}-${f.title}`} className="rounded-md border bg-white px-3 py-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge variant="outline" className={cn("text-[10px]", severityBadge(f.severity))}>
                          {statusLabel(f.severity)}
                        </Badge>
                        <Badge variant="outline" className="text-[10px]">{IMPACT_KIND_LABELS[f.kind] ?? f.kind}</Badge>
                        <span className="text-sm font-medium">{f.title}</span>
                      </div>
                      {f.description && <p className="mt-1 text-xs text-zinc-600">{f.description}</p>}
                      {(f.before || f.after || f.delta) && (
                        <div className="mt-1.5 flex flex-wrap gap-1.5">
                          {f.delta && Object.entries(f.delta).filter(([, v]) => v !== undefined).map(([k, v]) => (
                            <Badge key={k} variant="outline" className="text-[10px]">
                              {IMPACT_DELTA_LABELS[k] ?? k}: {fmtDeltaValue(k, v)}
                            </Badge>
                          ))}
                        </div>
                      )}
                      {f.evidence?.length > 0 && (
                        <p className="mt-1.5 text-[11px] text-zinc-500">
                          Источники: {f.evidence.map((e) => [e.ref, e.note].filter(Boolean).join(" — ") || e.source_type).join("; ")}
                        </p>
                      )}
                      {f.action && (
                        <p className="mt-1 flex items-start gap-1 text-xs text-amber-700">
                          <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" aria-hidden /> {f.action}
                        </p>
                      )}
                      {f.issue_id && (
                        <p className="mt-1 text-[11px] text-zinc-500">Создана проблема по этому последствию (Issue привязан к CR).</p>
                      )}
                    </li>
                  ))}
                </ul>
              </div>
            ))}
            {findings.length === 0 && impact?.run && (
              <p className="text-xs text-zinc-500">Существенных последствий не найдено.</p>
            )}
          </div>
        </div>
      )}

      <AlertDialog open={confirmApply} onOpenChange={setConfirmApply}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Применить {cr.number}?</AlertDialogTitle>
            <AlertDialogDescription>
              Изменение будет применено к спецификации новой версией (прежние версии сохраняются).
              Заказы, стоимость и базлайн не изменяются — отмена/перезаказ выполняются отдельно в закупочном контуре.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={busy}>Отмена</AlertDialogCancel>
            <AlertDialogAction disabled={busy} onClick={() => void applyChange()}>
              {busy && <Loader2 className="mr-1 h-4 w-4 animate-spin" />} Применить
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

/* ---------------- Handover: проверка готовности к сдаче ---------------- */
/** Кнопка в шапке карточки проекта (право project.update); результат — диалог с разбивкой по категориям. */
function HandoverCheckButton({ projectId, me }: { projectId: string; me?: Me }) {
  const { toast } = useToast();
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<HandoverResult | null>(null);
  const canRun = me ? can(me.permissions, "project.update") : false;
  if (!canRun) return null;

  async function run() {
    setBusy(true);
    try {
      const r = await api<HandoverResult>(`/projects/${projectId}/handover-check`, { method: "POST" });
      setResult(r);
    } catch (e) {
      toast({ title: "Проверка не выполнена", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <Button variant="outline" size="sm" onClick={() => void run()} disabled={busy}
              aria-label="Проверка готовности к сдаче проекта">
        {busy ? <Loader2 className="mr-1 h-4 w-4 animate-spin" /> : <ClipboardCheck className="mr-1 h-4 w-4" />}
        Проверка готовности к сдаче
      </Button>
      <HandoverResultDialog result={result} onClose={() => setResult(null)} />
    </>
  );
}

/** Диалог результата handover-check: общий %, scores по категориям (пороги PASS ≥80 / WARNING ≥60 / FAIL <60 из truth_service) и блокеры. */
function HandoverResultDialog({ result, onClose }: { result: HandoverResult | null; onClose: () => void }) {
  if (!result) return null;

  function scoreTone(v: number | null): { badge: string; label: string } {
    if (v == null) return { badge: "", label: "Нет данных" };
    if (v >= 80) return { badge: "border-emerald-300 text-emerald-700", label: "Готово" };
    if (v >= 60) return { badge: "border-amber-300 text-amber-700", label: "Замечания" };
    return { badge: "border-red-300 text-red-700", label: "Критично" };
  }

  const blockers = result.blockers ?? [];

  return (
    <Dialog open onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Готовность к сдаче проекта</DialogTitle>
          <DialogDescription>
            Проверка по категориям: оборудование, документы, работы, согласования, проблемы, финансы
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-4">
          <div className="flex items-center justify-between gap-3 rounded-lg border p-4">
            <div>
              <div className="text-3xl font-bold">{result.overall != null ? `${fmtNum(result.overall)}%` : "—"}</div>
              <div className="text-xs text-zinc-500">общая готовность</div>
            </div>
            <Badge className={cn("border px-3 py-1", toneBadge(result.readiness))}>{statusLabel(result.readiness)}</Badge>
          </div>
          <Progress value={result.overall ?? 0} className="h-2" aria-label="Общая готовность" />
          <div className="space-y-2">
            {Object.entries(result.scores ?? {}).map(([key, value]) => {
              const tone = scoreTone(value);
              return (
                <div key={key} className="rounded-lg border p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
                    <span className="font-medium">{HANDOVER_SCORE_LABELS[key] ?? key.replaceAll("_", " ")}</span>
                    <div className="flex items-center gap-2">
                      <span className="text-xs text-zinc-500">{value != null ? `${fmtNum(value)}%` : "нет данных"}</span>
                      <Badge variant="outline" className={cn("text-[10px]", tone.badge)}>{tone.label}</Badge>
                    </div>
                  </div>
                  <Progress value={value ?? 0} className="mt-2 h-1.5" aria-label={HANDOVER_SCORE_LABELS[key] ?? key} />
                </div>
              );
            })}
          </div>
          <div>
            <div className="mb-2 text-sm font-semibold">Блокеры сдачи</div>
            {blockers.length > 0 ? (
              <ul className="space-y-1.5">
                {blockers.map((b, i) => (
                  <li key={i} className="flex items-start gap-2 rounded-md border border-amber-200 bg-amber-50/60 px-3 py-2 text-sm text-amber-900">
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" aria-hidden />
                    <span>{b}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <div className="flex items-center gap-2 rounded-md border border-emerald-200 bg-emerald-50/60 px-3 py-2 text-sm text-emerald-800">
                <ShieldCheck className="h-4 w-4 shrink-0" aria-hidden /> Блокеров нет — проект готов к сдаче
              </div>
            )}
          </div>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>Закрыть</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/* ---------------- Issues ---------------- */
function IssuesTab({ projectId }: { projectId: string }) {
  const [issues, setIssues] = useState<IssueRow[] | null>(null);
  useEffect(() => {
    apiList<IssueRow>(`/issues?project_id=${projectId}&page_size=50`).then((r) => setIssues(r.rows)).catch(() => setIssues([]));
  }, [projectId]);
  if (!issues) return <Skeleton className="h-64" />;
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Расхождения по проекту</CardTitle>
        <CardDescription>12 типовIssue из ТЗ; дедупликация по fingerprint; решение через workflow</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {issues.length === 0 && <div className="py-6 text-center text-sm text-zinc-400">Проблем нет 🎉</div>}
        {issues.map((i) => (
          <div key={i.id} className="rounded-lg border p-4">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <div className="font-medium">{i.title}</div>
                <div className="text-xs text-zinc-500">{i.number} · {i.type.replaceAll("_", " ")} · создано {fmtDateTime(i.created_at)}</div>
              </div>
              <div className="flex gap-2">
                <Badge variant="outline" className={severityBadge(i.severity)}>{statusLabel(i.severity)}</Badge>
                <Badge variant="outline" className={toneBadge(i.status)}>{statusLabel(i.status)}</Badge>
              </div>
            </div>
            {i.financial_impact ? (
              <div className="mt-2 text-sm text-zinc-600">Финансовое влияние: <b>{fmtMoney(i.financial_impact)}</b></div>
            ) : null}
          </div>
        ))}
      </CardContent>
    </Card>
  );
}

/* ---------------- Риски ---------------- */
function RisksTab({ projectId }: { projectId: string }) {
  const [risks, setRisks] = useState<RiskRow[] | null>(null);
  useEffect(() => {
    apiList<RiskRow>(`/risks?project_id=${projectId}&page_size=50`).then((r) => setRisks(r.rows)).catch(() => setRisks([]));
  }, [projectId]);
  if (!risks) return <Skeleton className="h-64" />;
  const cellTone = (score: number) => score >= 15 ? "bg-red-500 text-white" : score >= 9 ? "bg-amber-400" : score >= 5 ? "bg-yellow-300" : "bg-emerald-400";
  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
      <Card>
        <CardHeader><CardTitle className="text-base">Реестр рисков</CardTitle></CardHeader>
        <CardContent className="space-y-3">
          {risks.map((r) => (
            <div key={r.id} className="rounded-lg border p-4">
              <div className="flex items-start justify-between gap-2">
                <div className="text-sm font-medium">{r.title}</div>
                <Badge variant="outline" className={severityBadge(r.risk_level)}>{statusLabel(r.risk_level)}</Badge>
              </div>
              <div className="mt-1 text-xs text-zinc-500">
                Вероятность {r.probability} × влияние {r.impact} = <b>{fmtNum(r.risk_score)}</b> · {statusLabel(r.status)}
              </div>
              {r.mitigation && <div className="mt-2 rounded bg-zinc-50 px-3 py-2 text-xs text-zinc-600">Митигация: {r.mitigation}</div>}
            </div>
          ))}
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Матрица рисков 3×3</CardTitle>
          <CardDescription>RISK SCORE = PROBABILITY × IMPACT</CardDescription>
        </CardHeader>
        <CardContent>
          <div className="grid grid-cols-4 gap-1.5 text-center text-xs">
            <div />
            <div className="font-medium text-zinc-500">Влияние 1–2</div>
            <div className="font-medium text-zinc-500">Влияние 3</div>
            <div className="font-medium text-zinc-500">Влияние 4–5</div>
            {[5, 4, 3, 2, 1].map((p) => (
              <div key={p} className="contents">
                <div className="flex items-center justify-end pr-2 font-medium text-zinc-500">P={p}</div>
                {[2, 3, 5].map((imp) => {
                  const score = p * imp;
                  const has = risks.some((r) => Math.round(r.probability) === p && Math.round(r.impact) === imp);
                  return (
                    <div key={imp} className={cn("flex h-14 items-center justify-center rounded font-semibold", cellTone(score), has && "ring-2 ring-zinc-900 ring-offset-2")}>
                      {has ? risks.filter((r) => Math.round(r.probability) === p && Math.round(r.impact) === imp).map((r) => r.risk_score).join(", ") : ""}
                    </div>
                  );
                })}
              </div>
            ))}
          </div>
        </CardContent>
      </Card>
    </div>
  );
}

/* ---------------- Timeline ---------------- */
function TimelineTab({ projectId }: { projectId: string }) {
  const [timeline, setTimeline] = useState<{ at: string; type: string; actor: string; payload: Record<string, unknown> }[] | null>(null);
  useEffect(() => {
    api<typeof timeline>(`/projects/${projectId}/timeline`).then(setTimeline).catch(() => setTimeline([]));
  }, [projectId]);
  if (!timeline) return <Skeleton className="h-64" />;
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Activity Timeline</CardTitle>
        <CardDescription>Единая лента: события, действия пользователей и AI</CardDescription>
      </CardHeader>
      <CardContent>
        <div className="relative space-y-4 border-l pl-6">
          {timeline.map((t, i) => (
            <div key={i} className="relative">
              <span className="absolute -left-[1.72rem] top-1 h-3 w-3 rounded-full border-2 border-white bg-zinc-900" />
              <div className="flex flex-wrap items-center gap-2 text-sm">
                <span className="font-semibold">{t.type.replaceAll("_", " ")}</span>
                <Badge variant="outline" className="text-[10px]">{t.actor}</Badge>
                <span className="text-xs text-zinc-400">{fmtDateTime(t.at)}</span>
              </div>
              {t.payload && Object.keys(t.payload).length > 0 && (
                <div className="mt-1 text-xs text-zinc-500">
                  {Object.entries(t.payload).filter(([, v]) => v != null).slice(0, 4).map(([k, v]) => (
                    <span key={k} className="mr-3">{k}: <b>{String(v).slice(0, 60)}</b></span>
                  ))}
                </div>
              )}
            </div>
          ))}
        </div>
      </CardContent>
    </Card>
  );
}

/* ---------------- Документы проекта ---------------- */
interface DocumentRow {
  id: string;
  name: string;
  document_type: string;
  status: string;
  entity_type: string | null;
  entity_id: string | null;
  current_version_id: string | null;
  created_at: string | null;
}

function DocumentsTab({ projectId, me }: { projectId: string; me?: Me }) {
  const { toast } = useToast();
  const [docs, setDocs] = useState<DocumentRow[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [viewerDoc, setViewerDoc] = useState<DocumentRow | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  // W13-7 D-DOC-UI: upload-UI (POST /documents/upload существовал, а вкладка
  // отправляла «через API» — при этом обязательные для закрытия документы
  // (CONTRACT/SPECIFICATION/ACT/AS_BUILT) нельзя было завести из интерфейса,
  // и ворота закрытия были непроходимы честным UI-путём).
  const canUpload = !!me && can(me.permissions, "document.upload");
  const [uploadOpen, setUploadOpen] = useState(false);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        // seed/upload пишут entity_type в разных регистрах — пробуем PROJECT, затем project
        let rows = (await apiList<DocumentRow>(`/documents?entity_type=PROJECT&entity_id=${projectId}&page_size=100`)).rows;
        if (rows.length === 0) {
          rows = (await apiList<DocumentRow>(`/documents?entity_type=project&entity_id=${projectId}&page_size=100`)).rows;
        }
        if (!alive) return;
        setDocs(rows);
        setErr(null);
      } catch (e) {
        if (!alive) return;
        setErr(e instanceof Error ? e.message : "Ошибка загрузки документов");
        setDocs([]);
      }
    })();
    return () => { alive = false; };
  }, [projectId, reloadKey]);

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader className="flex flex-row items-center justify-between space-y-0">
          <div>
            <CardTitle className="text-base">Документы проекта</CardTitle>
            <CardDescription>Договор, спецификация, акты и as-built — с версиями и evidence</CardDescription>
          </div>
          {canUpload && (
            <Button size="sm" onClick={() => setUploadOpen(true)} aria-label="Загрузить документ проекта">
              <Upload className="mr-1.5 h-4 w-4" /> Загрузить документ
            </Button>
          )}
        </CardHeader>
        <CardContent className="p-0">
          {err && <div className="px-6 py-4"><Alert variant="destructive"><AlertDescription>{err}</AlertDescription></Alert></div>}
          {docs === null && !err && (
            <div className="flex items-center gap-2 px-6 py-8 text-sm text-zinc-400">
              <Loader2 className="h-4 w-4 animate-spin" /> Загрузка документов…
            </div>
          )}
          {docs !== null && docs.length === 0 && !err && (
            <div className="flex flex-col items-center gap-2 px-6 py-10 text-center">
              <FileText className="h-8 w-8 text-zinc-300" />
              <p className="text-sm font-medium text-zinc-500">Документы не загружены</p>
              <p className="text-xs text-zinc-400">Загрузите договор, спецификацию, акт или as-built — они входят в обязательный пакет приёмки-передачи</p>
            </div>
          )}
          {docs !== null && docs.length > 0 && (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Название</TableHead>
                  <TableHead>Тип</TableHead>
                  <TableHead>Статус</TableHead>
                  <TableHead>Создан</TableHead>
                  <TableHead className="text-right">Действия</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {docs.map((d) => (
                  <TableRow key={d.id}>
                    <TableCell className="max-w-[280px] truncate font-medium" title={d.name}>{d.name}</TableCell>
                    <TableCell><Badge variant="outline" className="text-[10px]">{d.document_type}</Badge></TableCell>
                    <TableCell>
                      <Badge variant="outline" className={cn("text-[10px]", toneBadge(d.status))}>
                        {["UPLOADED", "PROCESSING", "OCR", "EXTRACTING", "VALIDATING", "MATCHING", "INDEXING"].includes(d.status) && (
                          <Loader2 className="mr-1 h-3 w-3 animate-spin" />
                        )}
                        {statusLabel(d.status)}
                      </Badge>
                    </TableCell>
                    <TableCell className="text-zinc-500">{fmtDateTime(d.created_at)}</TableCell>
                    <TableCell className="text-right">
                      <Button variant="ghost" size="sm" onClick={() => setViewerDoc(d)} aria-label={`Открыть ${d.name}`}>
                        <Eye className="mr-1 h-4 w-4" /> Открыть
                      </Button>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
      <DocumentViewer
        document={viewerDoc}
        onClose={() => { setViewerDoc(null); setReloadKey((k) => k + 1); }}
      />
      {uploadOpen && (
        <UploadProjectDocumentDialog
          projectId={projectId}
          onClose={() => setUploadOpen(false)}
          onUploaded={() => { setUploadOpen(false); setReloadKey((k) => k + 1); }}
        />
      )}
    </div>
  );
}

/** Загрузка документа проекта (W13-7 D-DOC-UI): multipart POST /documents/upload
 *  с entity_type=PROJECT/entity_id. Обязательные для ворот закрытия типы —
 *  CONTRACT / SPECIFICATION / ACT / AS_BUILT (closure_service._missing_documents). */
const PROJECT_DOC_TYPES = ["CONTRACT", "SPECIFICATION", "ACT", "AS_BUILT", "OTHER"] as const;
const DOC_TYPE_LABELS: Record<string, string> = {
  CONTRACT: "Договор", SPECIFICATION: "Спецификация", ACT: "Акт",
  AS_BUILT: "Исполнительная (as-built)", OTHER: "Прочее",
};

function UploadProjectDocumentDialog({ projectId, onClose, onUploaded }: {
  projectId: string;
  onClose: () => void;
  onUploaded: () => void;
}) {
  const { toast } = useToast();
  const [docType, setDocType] = useState<string>("CONTRACT");
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!file) { setErr("Выберите файл документа (PDF, DOCX, скан)"); return; }
    setBusy(true); setErr(null);
    try {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("document_type", docType);
      fd.append("entity_type", "PROJECT");
      fd.append("entity_id", projectId);
      await apiUpload<{ id: string }>("/documents/upload", fd, { retries: 0 });
      toast({ title: "Документ загружен", description: `${DOC_TYPE_LABELS[docType] ?? docType} — «${file.name}» прикреплён к проекту` });
      onUploaded();
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось загрузить документ");
    } finally { setBusy(false); }
  }

  return (
    <Dialog open onOpenChange={(o) => { if (!busy && o === false) onClose(); }}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Загрузить документ проекта</DialogTitle>
          <DialogDescription>
            Файл прикрепляется к проекту с типом и версией v1; происхождение фиксируется в Provenance.
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <div className="space-y-1.5">
            <Label htmlFor="doc-type">Тип документа <span className="text-red-500">*</span></Label>
            <Select value={docType} onValueChange={setDocType}>
              <SelectTrigger id="doc-type" aria-label="Тип документа">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {PROJECT_DOC_TYPES.map((t) => (
                  <SelectItem key={t} value={t}>{DOC_TYPE_LABELS[t]}</SelectItem>
                ))}
              </SelectContent>
            </Select>
            <p className="text-xs text-zinc-500">
              CONTRACT, SPECIFICATION, ACT и AS_BUILT — обязательный пакет приёмки-передачи (ворота закрытия).
            </p>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="doc-file">Файл <span className="text-red-500">*</span></Label>
            <Input id="doc-file" type="file" onChange={(e) => setFile(e.target.files?.[0] ?? null)}
                   aria-label="Файл документа" accept=".pdf,.doc,.docx,.txt,.rtf,.jpg,.jpeg,.png" />
          </div>
          {err && <p className="text-sm text-red-600">{err}</p>}
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy || !file}>{busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Загрузить</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
