"use client";

import { Fragment, useEffect, useState, type ReactNode } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { api, apiList, can, type Me } from "@/lib/mc-api";
import { fmtDateTime, fmtMoney, fmtNum, ISSUE_TYPE_LABELS, statusLabel } from "@/lib/mc-format";
import { cn } from "@/lib/utils";
import {
  Brain, CheckCheck, CircleCheck, Eye, Gauge, GitMerge, Loader2, PencilLine, Plus, ShieldAlert, Sparkles,
} from "lucide-react";
import { useToast } from "@/hooks/use-toast";
import { severityBadge, toneBadge } from "./dashboard";
import { ColumnPicker, ExportCsvButton, PaginationBar, SortHead, nextSortDir, sortRows, useVisibleColumns, type SortDir } from "@/components/mc/data-table";
import { IssueDrawer } from "@/components/mc/issue-drawer";

interface IssueRow {
  id: string; number: string; project_id: string | null; type: string; severity: string;
  status: string; title: string; financial_impact: number | null; schedule_impact_days: number | null;
  owner_user_id?: string | null; created_at: string;
  // MASTER SPEC S5: merge дублей + счётчик переобнаружений + дедлайн (эскалации)
  merged_into_id?: string | null; occurrence_count?: number; due_date?: string | null;
}
interface IssueActionRow {
  id: string; issue_id: string; title: string; description: string | null;
  assignee_id: string | null; due_date: string | null; priority: string;
  status: string; source_type: string | null; created_at: string;
}
interface RiskRow {
  id: string; project_id: string | null; title: string; description: string | null;
  category: string | null; probability: number; impact: number; impact_kind: string | null;
  financial_impact: number | null; risk_score: number | null; risk_level: string;
  status: string; mitigation: string | null;
}
interface FindingRow {
  id: string; finding_type: string; severity: string; status: string; title: string;
  description: string | null; confidence: number | null; confidence_level: string | null;
  evidence_count: number; entity_type: string; entity_id: string;
}
interface ProjectLite { id: string; number?: string | null; name: string }
interface UserLite {
  id: string; first_name?: string | null; last_name?: string | null;
  username?: string | null; email?: string | null;
}

const NONE = "__none";

/** Чип-фильтр (как в commercial.tsx — единый стиль списков). */
const FILTER_CHIP = "inline-flex cursor-pointer items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs font-semibold transition-shadow hover:shadow-sm";
const FILTER_CHIP_ON = "ring-2 ring-zinc-400 ring-offset-1";

/* ---------- Справочники (сверено с app/api/v1/issues.py, app/models/finance.py) ---------- */

/** Категории рисков (Risk.category) + EXECUTION, которую использует AI RISK_ANALYST. */
const RISK_CATEGORY_LABELS: Record<string, string> = {
  SUPPLY: "Поставки", FINANCIAL: "Финансы", SCHEDULE: "Сроки", TECHNICAL: "Техника",
  CONTRACTUAL: "Договор", REPUTATIONAL: "Репутация", EXECUTION: "Исполнение",
};
/** Вид влияния (ТЗ 14 ч.1 — методология POST /risks/{id}/assess). */
const IMPACT_KIND_OPTIONS = ["деньги", "сроки", "безопасность", "договор", "репутация", "остановка"];
const SEVERITY_OPTIONS = [
  { value: "LOW", label: "Низкая" }, { value: "MEDIUM", label: "Средняя" },
  { value: "HIGH", label: "Высокая" }, { value: "CRITICAL", label: "Критичная" },
];
/** Статусы, принимаемые PATCH /issues/{id} (MASTER SPEC S4: машина ISSUE).
 * RESOLVED удалён — только POST /issues/{id}/resolve (обязательное обоснование);
 * CLOSED — только через merge дубля; ACCEPTED_RISK — только через resolve. */
const ISSUE_PATCH_STATUSES = [
  { value: "NEW", label: "Новый" }, { value: "UNDER_REVIEW", label: "На рассмотрении" },
  { value: "CONFIRMED", label: "Подтверждено" }, { value: "IN_PROGRESS", label: "В работе" },
  { value: "REJECTED", label: "Отклонено" },
];
/** Допустимые переходы машины ISSUE (app/domain/workflows.py) — UI отражает,
 * сервер проверяет. RESOLVED/CLOSED/ACCEPTED_RISK — серверные эндпоинты. */
const ISSUE_ALLOWED_TARGETS: Record<string, string[]> = {
  NEW: ["NEW", "UNDER_REVIEW", "CONFIRMED"],
  UNDER_REVIEW: ["UNDER_REVIEW", "CONFIRMED", "REJECTED"],
  CONFIRMED: ["CONFIRMED", "IN_PROGRESS"],
  IN_PROGRESS: ["IN_PROGRESS"],
  REJECTED: ["REJECTED"],
};
/** Пороги эскалации по возрасту (app/workers/scheduler.py ISSUE_AGE_ESCALATION_DAYS). */
const ISSUE_AGE_DAYS: Record<string, number> = { CRITICAL: 2, HIGH: 5, MEDIUM: 10, LOW: 20 };
const ISSUE_SOURCE_LABELS: Record<string, string> = {
  RULE: "Правило", AI: "AI-анализ", USER: "Вручную", DELIVERY_AUDIT: "Аудит поставки",
};

/** Методология бэкенда: CRITICAL ≥ 16, HIGH ≥ 10, MEDIUM ≥ 5, иначе LOW (issues.py assess_risk). */
function riskLevel(score: number): "CRITICAL" | "HIGH" | "MEDIUM" | "LOW" {
  return score >= 16 ? "CRITICAL" : score >= 10 ? "HIGH" : score >= 5 ? "MEDIUM" : "LOW";
}

/** Строку инпута → number | null (пусто/нечисло → null). */
function numOrNull(v: string): number | null {
  const t = v.trim().replace(/\s/g, "").replace(",", ".");
  if (!t) return null;
  const n = Number(t);
  return Number.isFinite(n) ? n : null;
}

function Field({ label, required, hint, children }: {
  label: string; required?: boolean; hint?: string; children: ReactNode;
}) {
  return (
    <div className="space-y-1.5">
      <Label className="text-sm">
        {label}
        {required && <span className="ml-0.5 text-red-500">*</span>}
      </Label>
      {children}
      {hint && <p className="text-xs text-zinc-400">{hint}</p>}
    </div>
  );
}

function ErrorText({ message }: { message: string | null }) {
  if (!message) return null;
  return <p className="text-sm font-medium text-red-600" role="alert">{message}</p>;
}

/** JSON-значение (expected_value/actual_value/difference) → строки «ключ: значение». */
function jsonLines(value: unknown): string[] | null {
  if (value === null || value === undefined) return null;
  if (typeof value !== "object") return [String(value)];
  const entries = Object.entries(value as Record<string, unknown>);
  if (entries.length === 0) return null;
  return entries.map(([k, v]) =>
    `${k}: ${v !== null && typeof v === "object" ? JSON.stringify(v) : String(v)}`);
}

/* ---------- Опрос задач (202 + job, как в commercial.tsx) ---------- */

interface JobInfo {
  id: string; type: string; status: string; progress: number | null;
  stage: string | null; error: string | null; result: Record<string, unknown> | null;
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

async function pollJob(jobId: string, tries = 30, intervalMs = 2000): Promise<JobInfo> {
  let last: JobInfo | null = null;
  for (let i = 0; i < tries; i++) {
    await sleep(intervalMs);
    last = await api<JobInfo>(`/jobs/${jobId}`);
    if (last.status === "COMPLETED" || last.status === "FAILED") return last;
  }
  return last ?? { id: jobId, type: "AI_ANALYSIS", status: "RUNNING", progress: null, stage: null, error: null, result: null };
}

/* ---------- Справочники для форм ---------- */

function useProjectOptions(enabled: boolean) {
  const [projects, setProjects] = useState<ProjectLite[] | null>(null);
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    apiList<ProjectLite>("/projects?page_size=100")
      .then((r) => { if (alive) setProjects(r.rows); })
      .catch(() => { if (alive) setProjects([]); });
    return () => { alive = false; };
  }, [enabled]);
  return projects;
}

/** Сотрудники организации (GET /users требует admin.users — поле владельца показываем только при праве). */
function useOrgUsers(enabled: boolean) {
  const [users, setUsers] = useState<UserLite[] | null>(null);
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    api<UserLite[]>("/users")
      .then((r) => { if (alive) setUsers(r); })
      .catch(() => { if (alive) setUsers([]); });
    return () => { alive = false; };
  }, [enabled]);
  return users;
}

function userLabel(u: UserLite): string {
  const name = [u.first_name, u.last_name].filter(Boolean).join(" ").trim();
  return name || u.username || u.email || u.id;
}

export function ControlView({ me, openIssueId, onOpenIssue }: {
  me: Me;
  /** Пообъектный deep link (R-06-058): #/control?issue=<id> — открытый Detail Drawer. */
  openIssueId?: string | null;
  onOpenIssue?: (id: string | null) => void;
}) {
  // Обновление списка после создания проблемы из create-меню (в т.ч. когда мы уже в разделе)
  const [reloadKey, setReloadKey] = useState(0);
  useEffect(() => {
    const handler = (e: Event) => {
      if ((e as CustomEvent<string>).detail === "issue") setReloadKey((k) => k + 1);
    };
    window.addEventListener("mc:entity-created", handler);
    return () => window.removeEventListener("mc:entity-created", handler);
  }, []);
  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Центр контроля</h1>
        <p className="text-sm text-zinc-500">Расхождения, риски, согласования и AI-выводы с evidence</p>
      </div>
      <Tabs defaultValue="issues" className="space-y-4">
        <TabsList>
          <TabsTrigger value="issues">Расхождения</TabsTrigger>
          <TabsTrigger value="risks">Риски</TabsTrigger>
          <TabsTrigger value="findings">AI-выводы</TabsTrigger>
        </TabsList>
        <TabsContent value="issues"><IssuesSection key={reloadKey} me={me} openIssueId={openIssueId} onOpenIssue={onOpenIssue} /></TabsContent>
        <TabsContent value="risks"><RisksSection me={me} /></TabsContent>
        <TabsContent value="findings"><FindingsSection /></TabsContent>
      </Tabs>
    </div>
  );
}

/* ================================ ПРОБЛЕМЫ ================================ */

function IssuesSection({ me, openIssueId, onOpenIssue }: {
  me: Me;
  openIssueId?: string | null;
  onOpenIssue?: (id: string | null) => void;
}) {
  const { toast } = useToast();
  const canResolve = can(me.permissions, "issue.resolve");
  const canUpdate = can(me.permissions, "issue.update");
  const canPickOwner = can(me.permissions, "admin.users");
  const [issues, setIssues] = useState<IssueRow[] | null>(null);
  const [filter, setFilter] = useState<string>("OPEN");
  const [sevFilter, setSevFilter] = useState<string>("ALL");
  const [ownerFilter, setOwnerFilter] = useState<string>("ALL");
  const [projectFilter, setProjectFilter] = useState<string>("ALL");
  const [ageFilter, setAgeFilter] = useState<string>("ALL");
  const [minImpact, setMinImpact] = useState<string>("");
  const [search, setSearch] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  // R-06-048: сортировка/пагинация/колонки/bulk
  const [sortKey, setSortKey] = useState<string | null>(null);
  const [sortDir, setSortDir] = useState<SortDir>("desc");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [bulkStatus, setBulkStatus] = useState<string>("NONE");
  const [bulkBusy, setBulkBusy] = useState(false);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [editFor, setEditFor] = useState<IssueRow | null>(null);
  const [mergeFor, setMergeFor] = useState<IssueRow | null>(null);
  const users = useOrgUsers(canPickOwner);
  const projects = useProjectOptions(true);
  const [columns, toggleColumn] = useVisibleColumns(
    "issues",
    ["number", "type", "title", "severity", "status", "impact", "created"],
  );
  // Detail Drawer (R-06-050): из deep link (#/control?issue=id) или по клику из таблицы
  const [drawerId, setDrawerId] = useState<string | null>(null);
  useEffect(() => { if (openIssueId) setDrawerId(openIssueId); }, [openIssueId]);
  function openDrawer(id: string | null) {
    setDrawerId(id);
    onOpenIssue?.(id);
  }

  const load = () => apiList<IssueRow>("/issues?page_size=200&sort=-created_at").then((r) => setIssues(r.rows)).catch(() => setIssues([]));
  useEffect(() => { load(); }, []);

  async function resolve(id: string) {
    setBusy(id);
    try {
      await api(`/issues/${id}/resolve`, { method: "POST", body: { resolution: "Подтверждено в центре контроля" } });
      toast({ title: "Проблема закрыта", description: "Статус обновлён, решение зафиксировано в карточке" });
      load();
    } catch (e) {
      toast({ title: "Не удалось закрыть проблему", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally { setBusy(null); }
  }

  /** Bulk change_status (R-06-048): POST /issues/bulk-action — честный частичный успех. */
  async function bulkApply() {
    if (bulkBusy || selected.size === 0 || bulkStatus === "NONE") return;
    setBulkBusy(true);
    try {
      const res = await api<{ total: number; succeeded: string[]; failed: { id: string; message: string }[] }>(
        "/issues/bulk-action",
        { method: "POST", body: { ids: [...selected], action: "change_status", params: { status: bulkStatus } } },
      );
      toast({
        title: `Массовое изменение: ${res.succeeded.length} из ${res.total}`,
        description: res.failed.length > 0
          ? `Не удалось: ${res.failed.map((f) => f.message).slice(0, 2).join(", ")}${res.failed.length > 2 ? "…" : ""}`
          : "Статус обновлён у всех выбранных проблем",
        variant: res.failed.length > 0 ? "destructive" : undefined,
      });
      setSelected(new Set());
      setBulkStatus("NONE");
      load();
    } catch (e) {
      toast({ title: "Массовая операция не выполнена", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally { setBulkBusy(false); }
  }

  if (!issues) return <Skeleton className="h-96" />;
  const isTerminal = (s: string) => ["CLOSED", "REJECTED", "RESOLVED", "ACCEPTED_RISK"].includes(s);
  const open = issues.filter((i) => !isTerminal(i.status));
  const closed = issues.filter((i) => isTerminal(i.status)); // ACC-UI3: типовой фикс (tsc TS2769)
  const minImpactNum = Number(minImpact) || 0;
  const searchQ = search.trim().toLowerCase();
  const ageLimit = ageFilter === "ALL" ? null : Number(ageFilter);
  const filtered = (filter === "OPEN" ? open : filter === "CLOSED" ? closed : issues)
    .filter((i) => sevFilter === "ALL" || i.severity === sevFilter)
    .filter((i) => ownerFilter === "ALL" || i.owner_user_id === ownerFilter)
    .filter((i) => projectFilter === "ALL" || i.project_id === projectFilter)
    .filter((i) => !ageLimit || Math.floor((Date.now() - new Date(i.created_at).getTime()) / 86400000) <= ageLimit)
    .filter((i) => !minImpactNum || Number(i.financial_impact ?? 0) >= minImpactNum)
    .filter((i) => !searchQ || i.title.toLowerCase().includes(searchQ) || i.number.toLowerCase().includes(searchQ));
  const rows = sortRows(filtered, sortKey, sortDir);
  const pageRows = rows.slice((page - 1) * pageSize, page * pageSize);
  // R-06-033: счётчики по критичности (открытые, до остальных фильтров — как в ТЗ)
  const sevCounts = SEVERITY_OPTIONS.map((s) => ({
    ...s,
    n: open.filter((i) => i.severity === s.value).length,
  }));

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

  return (
    <div className="space-y-4">
      {/* R-06-033: счётчики Critical/High/Medium/Low — клик по чипу = фильтр */}
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" onClick={() => { setSevFilter("ALL"); setPage(1); }} aria-pressed={sevFilter === "ALL"}
                className={cn(FILTER_CHIP, sevFilter === "ALL" ? FILTER_CHIP_ON : "border-zinc-200 bg-white text-zinc-600")}>
          Все открытые: {open.length}
        </button>
        {sevCounts.map((s) => (
          <button key={s.value} type="button" onClick={() => { setSevFilter((f) => (f === s.value ? "ALL" : s.value)); setPage(1); }}
                  aria-pressed={sevFilter === s.value}
                  className={cn(FILTER_CHIP, "border", severityBadge(s.value), sevFilter === s.value && "ring-2 ring-zinc-900 ring-offset-1")}>
            {s.label}: {s.n}
          </button>
        ))}
        <Badge variant="outline" className="ml-auto border-red-200 text-red-700">
          Влияние: {fmtMoney(open.reduce((s, i) => s + Number(i.financial_impact ?? 0), 0))}
        </Badge>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {[
          ["ALL", "Все"], ["OPEN", `Открытые (${open.length})`], ["CLOSED", `Закрытые (${closed.length})`],
        ].map(([key, label]) => (
          <Button key={key} size="sm" variant={filter === key ? "default" : "outline"} onClick={() => { setFilter(key); setPage(1); }}>
            {label}
          </Button>
        ))}
        {/* MASTER SPEC S5 (ТЗ 43 ч.2): критичность, ответственный, проект, возраст, влияние, поиск */}
        <Select value={sevFilter} onValueChange={(v) => { setSevFilter(v); setPage(1); }}>
          <SelectTrigger className="h-8 w-[150px]" aria-label="Фильтр по критичности"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value="ALL">Критичность: все</SelectItem>
            {SEVERITY_OPTIONS.map((s) => <SelectItem key={s.value} value={s.value}>{s.label}</SelectItem>)}
          </SelectContent>
        </Select>
        {canPickOwner && (
          <Select value={ownerFilter} onValueChange={(v) => { setOwnerFilter(v); setPage(1); }}>
            <SelectTrigger className="h-8 w-[190px]" aria-label="Фильтр по ответственному"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="ALL">Ответственный: все</SelectItem>
              {(users ?? []).map((u) => <SelectItem key={u.id} value={u.id}>{userLabel(u)}</SelectItem>)}
            </SelectContent>
          </Select>
        )}
        {/* R-06-033: фильтр по проекту и возрасту (Age) */}
        <Select value={projectFilter} onValueChange={(v) => { setProjectFilter(v); setPage(1); }}>
          <SelectTrigger className="h-8 w-[200px]" aria-label="Фильтр по проекту"><SelectValue /></SelectTrigger>
          <SelectContent className="max-h-72">
            <SelectItem value="ALL">Проект: все</SelectItem>
            {(projects ?? []).map((p) => <SelectItem key={p.id} value={p.id}>{p.number ? `${p.number} · ` : ""}{p.name}</SelectItem>)}
          </SelectContent>
        </Select>
        <Select value={ageFilter} onValueChange={(v) => { setAgeFilter(v); setPage(1); }}>
          <SelectTrigger className="h-8 w-[150px]" aria-label="Фильтр по возрасту"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value="ALL">Возраст: любой</SelectItem>
            <SelectItem value="7">≤ 7 дней</SelectItem>
            <SelectItem value="14">≤ 14 дней</SelectItem>
            <SelectItem value="30">≤ 30 дней</SelectItem>
          </SelectContent>
        </Select>
        <Input
          className="h-8 w-[170px]" type="number" min={0} placeholder="Влияние ≥ ₽" aria-label="Минимальное финансовое влияние"
          value={minImpact} onChange={(e) => { setMinImpact(e.target.value); setPage(1); }}
        />
        <Input
          className="h-8 w-[190px]" type="search" placeholder="Поиск: номер, описание…" aria-label="Поиск по проблемам"
          value={search} onChange={(e) => { setSearch(e.target.value); setPage(1); }}
        />
        <div className="ml-auto flex items-center gap-2">
          <ColumnPicker
            columns={[
              { key: "number", label: "Номер" }, { key: "type", label: "Тип" },
              { key: "title", label: "Описание" }, { key: "severity", label: "Серьёзность" },
              { key: "status", label: "Статус" }, { key: "impact", label: "Влияние" },
              { key: "created", label: "Создано" },
            ]}
            visible={columns}
            onToggle={toggleColumn}
          />
          <ExportCsvButton
            rows={rows}
            filename={`issues-${new Date().toISOString().slice(0, 10)}.csv`}
            label="CSV"
            columns={[
              { key: "number", label: "Номер" }, { key: "type", label: "Тип" },
              { key: "title", label: "Описание" }, { key: "severity", label: "Серьёзность" },
              { key: "status", label: "Статус" }, { key: "impact", label: "Влияние, ₽" },
              { key: "created", label: "Создано" },
            ]}
          />
        </div>
      </div>
      {/* R-06-048: панель bulk-операций (change_status через /issues/bulk-action) */}
      {selected.size > 0 && (
        <div className="flex flex-wrap items-center gap-2 rounded-lg border border-sky-200 bg-sky-50 px-3 py-2 text-sm">
          <span className="font-medium">Выбрано: {selected.size}</span>
          <Select value={bulkStatus} onValueChange={setBulkStatus}>
            <SelectTrigger className="h-8 w-[200px]" aria-label="Массовое изменение статуса"><SelectValue placeholder="Изменить статус…" /></SelectTrigger>
            <SelectContent>
              <SelectItem value="NONE" disabled>Изменить статус…</SelectItem>
              {ISSUE_PATCH_STATUSES.map((s) => <SelectItem key={s.value} value={s.value}>{s.label}</SelectItem>)}
            </SelectContent>
          </Select>
          <Button size="sm" disabled={bulkBusy || bulkStatus === "NONE"} onClick={bulkApply}>
            {bulkBusy ? <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" /> : <CheckCheck className="mr-1.5 h-3.5 w-3.5" />}
            Применить
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setSelected(new Set())}>Снять выделение</Button>
        </div>
      )}
      <Card>
        <CardContent className="p-0">
          {/* Desktop: таблица с выбором колонок / сортировкой / bulk-чекбоксами (R-06-048) */}
          <div className="hidden overflow-x-auto md:block">
            <Table>
              <TableHeader>
                <TableRow>
                  {canUpdate && (
                    <TableHead className="w-9">
                      <Checkbox
                        aria-label="Выбрать все на странице"
                        checked={pageRows.length > 0 && pageRows.every((i) => selected.has(i.id))}
                        onCheckedChange={(v) => {
                          const on = v === true;
                          setSelected((prev) => {
                            const next = new Set(prev);
                            pageRows.forEach((i) => (on ? next.add(i.id) : next.delete(i.id)));
                            return next;
                          });
                        }}
                      />
                    </TableHead>
                  )}
                  {columns.has("number") && <TableHead><SortHead label="Номер" dir={sortKey === "number" ? sortDir : null} onClick={() => toggleSort("number")} /></TableHead>}
                  {columns.has("type") && <TableHead>Тип</TableHead>}
                  {columns.has("title") && <TableHead><SortHead label="Описание" dir={sortKey === "title" ? sortDir : null} onClick={() => toggleSort("title")} /></TableHead>}
                  {columns.has("severity") && <TableHead><SortHead label="Серьёзность" dir={sortKey === "severity" ? sortDir : null} onClick={() => toggleSort("severity")} /></TableHead>}
                  {columns.has("status") && <TableHead><SortHead label="Статус" dir={sortKey === "status" ? sortDir : null} onClick={() => toggleSort("status")} /></TableHead>}
                  {columns.has("impact") && (
                    <TableHead className="text-right">
                      <SortHead label="Влияние" dir={sortKey === "financial_impact" ? sortDir : null} onClick={() => toggleSort("financial_impact")} className="ml-auto" />
                    </TableHead>
                  )}
                  {columns.has("created") && <TableHead><SortHead label="Создано" dir={sortKey === "created_at" ? sortDir : null} onClick={() => toggleSort("created_at")} /></TableHead>}
                  <TableHead className="text-right">Действия</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {pageRows.length === 0 && (
                  <TableRow>
                    <TableCell colSpan={9} className="py-8 text-center text-sm text-zinc-400">
                      Проблем нет — правила и AI-контроль пока не нашли расхождений
                    </TableCell>
                  </TableRow>
                )}
                {pageRows.map((i) => {
                  const ageDays = Math.floor((Date.now() - new Date(i.created_at).getTime()) / 86400000);
                  const overdueEscalation = !isTerminal(i.status) && ageDays > (ISSUE_AGE_DAYS[i.severity] ?? 20);
                  return (
                    <Fragment key={i.id}>
                      <TableRow>
                        {canUpdate && (
                          <TableCell>
                            <Checkbox checked={selected.has(i.id)}
                                      onCheckedChange={(v) => toggleSelected(i.id, v === true)}
                                      aria-label={`Выбрать проблему ${i.number}`} />
                          </TableCell>
                        )}
                        {columns.has("number") && (
                          <TableCell className="whitespace-nowrap text-xs">
                            {i.number}
                            {(i.occurrence_count ?? 1) > 1 && (
                              <Badge variant="outline" className="ml-1 border-amber-300 text-amber-700" title="Переобнаружено правилом">
                                ×{i.occurrence_count}
                              </Badge>
                            )}
                            {i.merged_into_id && (
                              <Badge variant="outline" className="ml-1 border-zinc-300 text-zinc-500">объединена</Badge>
                            )}
                          </TableCell>
                        )}
                        {columns.has("type") && <TableCell className="whitespace-nowrap text-xs">{ISSUE_TYPE_LABELS[i.type] ?? i.type}</TableCell>}
                        {columns.has("title") && (
                          <TableCell className="max-w-md">
                            <div className="font-medium">{i.title}</div>
                            <div className="text-xs text-zinc-400">
                              {fmtDateTime(i.created_at)}
                              {overdueEscalation && (
                                <span className="ml-2 font-medium text-red-600">
                                  эскалация: {ageDays} дн. &gt; {ISSUE_AGE_DAYS[i.severity] ?? 20}
                                </span>
                              )}
                            </div>
                          </TableCell>
                        )}
                        {columns.has("severity") && <TableCell><Badge variant="outline" className={severityBadge(i.severity)}>{statusLabel(i.severity)}</Badge></TableCell>}
                        {columns.has("status") && <TableCell><Badge variant="outline" className={toneBadge(i.status)}>{statusLabel(i.status)}</Badge></TableCell>}
                        {columns.has("impact") && <TableCell className="whitespace-nowrap text-right">{i.financial_impact ? fmtMoney(i.financial_impact) : "—"}</TableCell>}
                        {columns.has("created") && <TableCell className="whitespace-nowrap text-xs text-zinc-500">{fmtDateTime(i.created_at)}</TableCell>}
                        <TableCell>
                          {/* ACC-UI1: компактные иконки действий (aria-label + title).
                              Eye теперь открывает Detail Drawer (R-06-050); «Открыть
                              полностью» — инлайн-карточка из drawer'а. */}
                          <div className="flex flex-wrap items-center justify-end gap-1">
                            <Button
                              size="sm" variant="ghost" className="h-7 w-7 p-0"
                              aria-label={`Карточка проблемы ${i.number}`} title="Открыть карточку (drawer)"
                              onClick={() => openDrawer(i.id)}
                            >
                              <Eye className="h-3.5 w-3.5" />
                            </Button>
                            {canUpdate && !["CLOSED", "ACCEPTED_RISK"].includes(i.status) && (
                              <Button size="sm" variant="outline" className="h-7 w-7 p-0"
                                      aria-label={`Изменить проблему ${i.number}`} title="Изменить"
                                      onClick={() => setEditFor(i)}>
                                <PencilLine className="h-3.5 w-3.5" />
                              </Button>
                            )}
                            {canResolve && !isTerminal(i.status) && open.filter((o) => o.id !== i.id).length > 0 && (
                              <Button size="sm" variant="outline" className="h-7 w-7 p-0"
                                      aria-label={`Объединить дубли ${i.number}`} title="Объединить дубли"
                                      onClick={() => setMergeFor(i)}>
                                <GitMerge className="h-3.5 w-3.5" />
                              </Button>
                            )}
                            {canResolve && !["CLOSED", "RESOLVED", "REJECTED", "ACCEPTED_RISK"].includes(i.status) && (
                              <Button size="sm" variant="outline" className="h-7 w-7 p-0" disabled={busy === i.id}
                                      aria-label={`Закрыть проблему ${i.number}`} title="Закрыть (resolve)"
                                      onClick={() => resolve(i.id)}>
                                <CheckCheck className="h-3.5 w-3.5" />
                              </Button>
                            )}
                          </div>
                        </TableCell>
                      </TableRow>
                      {expanded === i.id && (
                        <TableRow className="hover:bg-transparent">
                          <TableCell colSpan={9} className="bg-zinc-50/70 p-0">
                            <IssueDetailCard issueId={i.id} canUpdate={canUpdate} onActionAssigned={load} />
                          </TableCell>
                        </TableRow>
                      )}
                    </Fragment>
                  );
                })}
              </TableBody>
            </Table>
          </div>
          {/* R-06-045 (мобильные приоритеты): на <md таблица → карточки */}
          <div className="space-y-2 p-3 md:hidden">
            {pageRows.length === 0 && (
              <p className="py-6 text-center text-sm text-zinc-400">Проблем нет</p>
            )}
            {pageRows.map((i) => (
              <div key={i.id} className="rounded-lg border p-3">
                <div className="flex items-center gap-2">
                  <span className="font-mono text-xs text-zinc-400">{i.number}</span>
                  <Badge variant="outline" className={severityBadge(i.severity)}>{statusLabel(i.severity)}</Badge>
                  <Badge variant="outline" className={toneBadge(i.status)}>{statusLabel(i.status)}</Badge>
                </div>
                <div className="mt-1 text-sm font-medium">{i.title}</div>
                <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-zinc-500">
                  <span>{ISSUE_TYPE_LABELS[i.type] ?? i.type}</span>
                  <span>{fmtDateTime(i.created_at)}</span>
                  {i.financial_impact ? <span className="text-red-600">{fmtMoney(i.financial_impact)}</span> : null}
                </div>
                <div className="mt-2 flex gap-2">
                  <Button size="sm" variant="outline" className="min-h-11" onClick={() => openDrawer(i.id)}>
                    <Eye className="mr-1.5 h-4 w-4" /> Карточка
                  </Button>
                  {canResolve && !["CLOSED", "RESOLVED", "REJECTED", "ACCEPTED_RISK"].includes(i.status) && (
                    <Button size="sm" variant="outline" className="min-h-11" disabled={busy === i.id} onClick={() => resolve(i.id)}>
                      <CheckCheck className="mr-1.5 h-4 w-4" /> Закрыть
                    </Button>
                  )}
                </div>
              </div>
            ))}
          </div>
          {/* R-06-048: пагинация (клиентская по загруженной странице ≤200) */}
          <PaginationBar page={page} pageSize={pageSize} total={rows.length}
                         onPage={setPage} onPageSize={(n) => { setPageSize(n); setPage(1); }} />
        </CardContent>
      </Card>
      {/* R-06-050: Detail Drawer — summary/evidence/owner/status/actions + «Открыть полностью» */}
      <IssueDrawer
        issueId={drawerId}
        me={me}
        open={!!drawerId}
        onOpenChange={(o) => { if (!o) openDrawer(null); }}
        onOpenFull={(id) => setExpanded(id)}
        onResolved={load}
      />
      {editFor && (
        <EditIssueDialog
          issue={editFor} open onOpenChange={(o) => { if (!o) setEditFor(null); }}
          onSaved={load} me={me}
        />
      )}
      {mergeFor && (
        <MergeIssueDialog
          duplicate={mergeFor} candidates={open.filter((o) => o.id !== mergeFor.id)}
          open onOpenChange={(o) => { if (!o) setMergeFor(null); }}
          onMerged={load}
        />
      )}
    </div>
  );
}

/** Полная карточка проблемы: GET /issues/{id} (expected/actual/difference/resolution). */
interface IssueDetail {
  id: string; number: string; title: string; description: string | null;
  type: string; severity: string; status: string; source_type: string | null;
  expected_value: unknown; actual_value: unknown; difference: unknown;
  financial_impact: number | null; schedule_impact_days: number | null;
  resolution: string | null; owner_user_id: string | null; created_at: string;
}

function Fact({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div>
      <div className="text-xs font-medium text-zinc-500">{label}</div>
      <div className="text-sm">{value}</div>
    </div>
  );
}

function JsonBlock({ title, value }: { title: string; value: unknown }) {
  const lines = jsonLines(value);
  return (
    <div className="rounded-lg border bg-white p-3">
      <div className="text-xs font-semibold text-zinc-500">{title}</div>
      {lines ? (
        <dl className="mt-1 space-y-0.5 text-sm">
          {lines.map((l, idx) => <dd key={idx} className="break-words text-zinc-700">{l}</dd>)}
        </dl>
      ) : (
        <div className="mt-1 text-sm text-zinc-400">—</div>
      )}
    </div>
  );
}

function IssueDetailCard({ issueId, canUpdate, onActionAssigned }: { issueId: string; canUpdate: boolean; onActionAssigned?: () => void }) {
  const [d, setD] = useState<IssueDetail | null>(null);
  const [err, setErr] = useState(false);
  useEffect(() => {
    let alive = true;
    api<IssueDetail>(`/issues/${issueId}`)
      .then((r) => { if (alive) setD(r); })
      .catch(() => { if (alive) setErr(true); });
    return () => { alive = false; };
  }, [issueId]);

  if (err) return <div className="p-4 text-sm text-red-600" role="alert">Не удалось загрузить карточку проблемы</div>;
  if (!d) return <div className="p-4"><Skeleton className="h-28" /></div>;

  return (
    <div className="space-y-3 p-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Fact label="Тип" value={ISSUE_TYPE_LABELS[d.type] ?? d.type} />
        <Fact label="Источник" value={d.source_type ? (ISSUE_SOURCE_LABELS[d.source_type] ?? d.source_type) : "—"} />
        <Fact label="Финансовое влияние" value={d.financial_impact ? fmtMoney(d.financial_impact) : "—"} />
        <Fact label="Влияние на срок" value={d.schedule_impact_days ? `${fmtNum(d.schedule_impact_days)} дн.` : "—"} />
      </div>
      <div className="grid gap-3 lg:grid-cols-3">
        <JsonBlock title="Ожидаемое" value={d.expected_value} />
        <JsonBlock title="Фактическое" value={d.actual_value} />
        <JsonBlock title="Разница" value={d.difference} />
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <div className="text-xs font-medium text-zinc-500">Описание</div>
          <p className="text-sm text-zinc-700">{d.description ?? "—"}</p>
        </div>
        <div>
          <div className="text-xs font-medium text-zinc-500">Решение</div>
          <p className="text-sm text-zinc-700">{d.resolution ?? "Ещё не решена"}</p>
        </div>
      </div>
      {/* MASTER SPEC S5 (ТЗ 43 ч.2): действия по проблеме — Task(assignee/due/status), история */}
      <IssueActionsBlock issueId={issueId} terminal={["CLOSED", "ACCEPTED_RISK"].includes(d.status)} canUpdate={canUpdate} onActionAssigned={onActionAssigned} />
      <div className="text-xs text-zinc-400">Создано: {fmtDateTime(d.created_at)}</div>
    </div>
  );
}

/** Действия по проблеме: GET/POST /issues/{id}/actions — Task(source=USER, issue_id). */
function IssueActionsBlock({ issueId, terminal, canUpdate, onActionAssigned }: {
  issueId: string; terminal: boolean; canUpdate: boolean; onActionAssigned?: () => void;
}) {
  const { toast } = useToast();
  const [actions, setActions] = useState<IssueActionRow[] | null>(null);
  const [open, setOpen] = useState(false);
  const [title, setTitle] = useState("");
  const [assignee, setAssignee] = useState<string>(NONE);
  const [due, setDue] = useState("");
  const [busy, setBusy] = useState(false);
  const users = useOrgUsers(open);

  const load = () => api<{ items: IssueActionRow[] }>(`/issues/${issueId}/actions`)
    .then((r) => setActions(r.items ?? []))
    .catch(() => setActions([]));
  useEffect(() => { load(); }, [issueId]);

  async function assign(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    try {
      await api(`/issues/${issueId}/actions`, {
        method: "POST",
        body: { title, assignee_id: assignee === NONE ? null : assignee, due_date: due || null },
      });
      toast({ title: "Действие назначено", description: "Задача создана и связана с проблемой" });
      setOpen(false);
      setTitle("");
      setDue("");
      setAssignee(NONE);
      load();
      onActionAssigned?.();
    } catch (e2) {
      toast({ title: "Не удалось назначить действие", description: e2 instanceof Error ? e2.message : "—", variant: "destructive" });
    } finally { setBusy(false); }
  }

  return (
    <div className="rounded-lg border bg-white p-3">
      <div className="flex items-center justify-between gap-2">
        <div className="text-xs font-semibold text-zinc-500">Действия по проблеме (задачи)</div>
        {canUpdate && !terminal && (
          <Button size="sm" variant="outline" onClick={() => setOpen(true)}>
            <Plus className="mr-1 h-3.5 w-3.5" /> Назначить действие
          </Button>
        )}
      </div>
      {actions === null ? (
        <Skeleton className="mt-2 h-10" />
      ) : actions.length === 0 ? (
        <div className="mt-2 text-sm text-zinc-400">Действий ещё нет</div>
      ) : (
        <ul className="mt-2 space-y-1.5">
          {actions.map((a) => (
            <li key={a.id} className="flex flex-wrap items-center gap-2 text-sm">
              <Badge variant="outline" className={toneBadge(a.status)}>{statusLabel(a.status)}</Badge>
              <span className="font-medium">{a.title}</span>
              {a.due_date && <span className="text-xs text-zinc-400">до {a.due_date}</span>}
              {a.source_type === "ESCALATION" && (
                <Badge variant="outline" className="border-red-200 text-red-700">эскалация</Badge>
              )}
            </li>
          ))}
        </ul>
      )}
      <Dialog open={open} onOpenChange={(o) => { if (!busy) setOpen(o); }}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Назначить действие</DialogTitle>
            <DialogDescription>Задача будет связана с проблемой (история — в задаче и аудите)</DialogDescription>
          </DialogHeader>
          <form onSubmit={assign} className="space-y-3">
            <Field label="Что сделать" required>
              <Input value={title} onChange={(e) => setTitle(e.target.value)} required aria-label="Название действия" />
            </Field>
            <Field label="Исполнитель">
              <Select value={assignee} onValueChange={setAssignee}>
                <SelectTrigger aria-label="Исполнитель действия"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value={NONE}>— Не назначен —</SelectItem>
                  {(users ?? []).map((u) => <SelectItem key={u.id} value={u.id}>{userLabel(u)}</SelectItem>)}
                </SelectContent>
              </Select>
            </Field>
            <Field label="Срок">
              <Input type="date" value={due} onChange={(e) => setDue(e.target.value)} aria-label="Срок действия" />
            </Field>
            <DialogFooter className="gap-2">
              <Button type="button" variant="outline" onClick={() => setOpen(false)} disabled={busy}>Отмена</Button>
              <Button type="submit" disabled={busy || !title.trim()}>
                {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Назначить
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}

/** Объединение дублей (MASTER SPEC S5, ТЗ 43 ч.2): дубль → CLOSED (не RESOLVED). */
function MergeIssueDialog({ duplicate, candidates, open, onOpenChange, onMerged }: {
  duplicate: IssueRow;
  candidates: IssueRow[];
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onMerged: () => void;
}) {
  const { toast } = useToast();
  const [primaryId, setPrimaryId] = useState<string>(NONE);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (primaryId === NONE) return;
    setBusy(true);
    try {
      await api(`/issues/${duplicate.id}/merge`, {
        method: "POST",
        body: { primary_issue_id: primaryId, reason: reason || null },
      });
      toast({ title: "Проблемы объединены", description: `${duplicate.number} закрыт как дубль; первичная осталась активной` });
      onMerged();
      onOpenChange(false);
    } catch (e2) {
      toast({ title: "Не удалось объединить", description: e2 instanceof Error ? e2.message : "—", variant: "destructive" });
    } finally { setBusy(false); }
  }

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!busy) onOpenChange(o); }}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Объединить {duplicate.number} с первичной проблемой</DialogTitle>
          <DialogDescription>
            Дубль закроется со ссылкой на первичную (статус CLOSED, не «Решено» —
            причина устраняется в первичной проблеме). Счётчик переобнаружений перенесётся.
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-3">
          <Field label="Первичная проблема" required>
            <Select value={primaryId} onValueChange={setPrimaryId}>
              <SelectTrigger aria-label="Первичная проблема"><SelectValue placeholder="Выберите проблему" /></SelectTrigger>
              <SelectContent>
                {candidates.map((c) => (
                  <SelectItem key={c.id} value={c.id}>{c.number} · {c.title}</SelectItem>
                ))}
              </SelectContent>
            </Select>
          </Field>
          <Field label="Основание">
            <Input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="дубль по fingerprint" aria-label="Основание объединения" />
          </Field>
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy || primaryId === NONE}>
              {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Объединить
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** Редактирование проблемы: PATCH /issues/{id} (severity/status/owner/due_date — поля IssueUpdateIn). */
function EditIssueDialog({ issue, open, onOpenChange, onSaved, me }: {
  issue: IssueRow;
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onSaved: () => void;
  me: Me;
}) {
  const { toast } = useToast();
  const canPickOwner = can(me.permissions, "admin.users");
  const users = useOrgUsers(open && canPickOwner);
  const [severity, setSeverity] = useState(issue.severity);
  const [status, setStatus] = useState(issue.status);
  const [owner, setOwner] = useState(issue.owner_user_id ?? NONE);
  const [dueDate, setDueDate] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setSeverity(issue.severity);
      setStatus(issue.status);
      setOwner(issue.owner_user_id ?? NONE);
      setDueDate("");
      setErr(null);
    }
  }, [open, issue]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      const body: Record<string, unknown> = { severity, status };
      if (canPickOwner) body.owner_user_id = owner === NONE ? null : owner;
      if (dueDate) body.due_date = dueDate; // пусто = не менять (API не возвращает текущий дедлайн)
      await api(`/issues/${issue.id}`, { method: "PATCH", body });
      toast({ title: "Проблема обновлена", description: issue.number });
      onSaved();
      onOpenChange(false);
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось обновить проблему");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!busy) onOpenChange(o); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Изменить проблему {issue.number}</DialogTitle>
          <DialogDescription>
            Критичность, статус, владелец и дедлайн. Закрытие — кнопкой «Закрыть» (POST /resolve)
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Field label="Серьёзность" required>
              <Select value={severity} onValueChange={setSeverity}>
                <SelectTrigger aria-label="Серьёзность проблемы"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {SEVERITY_OPTIONS.map((s) => (
                    <SelectItem key={s.value} value={s.value}>{s.label}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
            <Field label="Статус" required hint="Переходы ограничены статус-машиной; закрытие — POST /resolve, объединение — через «Объединить»">
              <Select value={status} onValueChange={setStatus}>
                <SelectTrigger aria-label="Статус проблемы"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {ISSUE_PATCH_STATUSES
                    .filter((s) => (ISSUE_ALLOWED_TARGETS[issue.status] ?? [issue.status]).includes(s.value))
                    .map((s) => (
                      <SelectItem key={s.value} value={s.value}>{s.label}</SelectItem>
                    ))}
                </SelectContent>
              </Select>
            </Field>
          </div>
          {canPickOwner && (
            <Field label="Владелец" hint="Ответственный за проработку проблемы">
              <Select value={owner} onValueChange={setOwner}>
                <SelectTrigger aria-label="Владелец проблемы">
                  <SelectValue placeholder={users === null ? "Загрузка…" : "Не назначен"} />
                </SelectTrigger>
                <SelectContent>
                  {users === null && <SelectItem value="__loading" disabled>Загрузка…</SelectItem>}
                  <SelectItem value={NONE}>— Не назначен —</SelectItem>
                  {(users ?? []).map((u) => (
                    <SelectItem key={u.id} value={u.id}>{userLabel(u)}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
          )}
          <Field label="Дедлайн" hint="Пусто — не менять (текущий дедлайн API не возвращает)">
            <Input type="date" value={dueDate} onChange={(e) => setDueDate(e.target.value)} aria-label="Дедлайн проблемы" />
          </Field>
          <ErrorText message={err} />
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy}>
              {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Сохранить
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/* ================================ РИСКИ ================================ */

function RisksSection({ me }: { me: Me }) {
  const canCreate = can(me.permissions, "risk.create");
  const canAssess = can(me.permissions, "risk.update");
  const canAiRun = can(me.permissions, "ai.run");
  const [risks, setRisks] = useState<RiskRow[] | null>(null);
  const projects = useProjectOptions(true);
  const [createOpen, setCreateOpen] = useState(false);
  const [assessFor, setAssessFor] = useState<RiskRow | null>(null);

  const load = () => apiList<RiskRow>("/risks?page_size=100").then((r) => setRisks(r.rows)).catch(() => setRisks([]));
  useEffect(() => { load(); }, []);

  if (!risks) return <Skeleton className="h-96" />;
  const projectMap = new Map((projects ?? []).map((p) => [p.id, p.number ? `${p.number} · ${p.name}` : p.name]));

  return (
    <div className="space-y-4">
      {(canCreate || canAiRun) && (
        <div className="flex flex-wrap items-center gap-2">
          {canCreate && (
            <Button size="sm" onClick={() => setCreateOpen(true)}>
              <Plus className="mr-1 h-4 w-4" /> Создать риск
            </Button>
          )}
          {canAiRun && <AiRiskAnalysis me={me} onAdded={load} />}
        </div>
      )}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base"><ShieldAlert className="h-4 w-4" /> Матрица 3×3</CardTitle>
          <CardDescription>RISK SCORE = PROBABILITY × IMPACT; выделенные ячейки содержат риски</CardDescription>
        </CardHeader>
        <CardContent>
          <div className="grid grid-cols-4 gap-1.5 text-center text-xs">
            <div />
            <div className="font-medium text-zinc-500">Влияние низкое</div>
            <div className="font-medium text-zinc-500">Среднее</div>
            <div className="font-medium text-zinc-500">Высокое</div>
            {[5, 4, 3, 2, 1].map((p) => (
              <div key={p} className="contents">
                <div className="flex items-center justify-end pr-2 text-zinc-500">P={p}</div>
                {[2, 3, 5].map((imp) => {
                  const score = p * imp;
                  const inCell = risks.filter((r) => Math.round(r.probability) === p && Math.round(r.impact) === imp);
                  return (
                    <div key={imp} className={cn("flex h-14 flex-col items-center justify-center rounded font-semibold",
                      score >= 16 ? "bg-red-500 text-white" : score >= 10 ? "bg-amber-400" : score >= 5 ? "bg-yellow-200" : "bg-emerald-300",
                      inCell.length > 0 && "ring-2 ring-zinc-900")}>
                      {inCell.length > 0 ? inCell.map((r) => <span key={r.id}>{fmtNum(r.risk_score)}</span>) : statusLabel(riskLevel(score))}
                    </div>
                  );
                })}
              </div>
            ))}
          </div>
        </CardContent>
      </Card>
      {risks.length === 0 && (
        <Card>
          <CardContent className="p-6 text-sm text-zinc-500">
            Рисков пока нет. Создайте риск вручную
            {canAiRun ? " или запустите AI-анализ по проекту — агент проверит недопоставки, маржу и открытые проблемы." : "."}
          </CardContent>
        </Card>
      )}
      <div className="grid gap-3 md:grid-cols-2">
        {risks.map((r) => (
          <Card key={r.id}>
            <CardHeader className="pb-2">
              <div className="flex items-start justify-between gap-2">
                <CardTitle className="text-sm leading-snug">{r.title}</CardTitle>
                <Badge variant="outline" className={severityBadge(r.risk_level)}>{statusLabel(r.risk_level)}</Badge>
              </div>
              <CardDescription>
                {r.category ? (RISK_CATEGORY_LABELS[r.category] ?? r.category) : "Без категории"}
                {" · "}P{fmtNum(r.probability)}×I{fmtNum(r.impact)} = {fmtNum(r.risk_score)} · {statusLabel(r.status)}
                {r.project_id && projectMap.get(r.project_id) ? ` · ${projectMap.get(r.project_id)}` : ""}
              </CardDescription>
            </CardHeader>
            {(r.mitigation || r.financial_impact || canAssess) && (
              <CardContent className="space-y-2 pt-0 text-xs text-zinc-600">
                {r.financial_impact ? (
                  <div><span className="font-medium">Финансовое влияние:</span> {fmtMoney(r.financial_impact)}</div>
                ) : null}
                {r.mitigation && (
                  <div><span className="font-medium">Митигация:</span> {r.mitigation}</div>
                )}
                {canAssess && (
                  <div>
                    <Button size="sm" variant="outline" onClick={() => setAssessFor(r)}>
                      <Gauge className="mr-1 h-3.5 w-3.5" /> Оценить
                    </Button>
                  </div>
                )}
              </CardContent>
            )}
          </Card>
        ))}
      </div>
      <CreateRiskDialog open={createOpen} onOpenChange={setCreateOpen} onCreated={load} me={me} />
      {assessFor && (
        <AssessRiskDialog
          risk={assessFor} open onOpenChange={(o) => { if (!o) setAssessFor(null); }} onSaved={load}
        />
      )}
    </div>
  );
}

/** Создание риска: POST /risks (write_fields спецификации risks: project/title/description/category/probability/impact/impact_kind/financial_impact/status/source_type/mitigation/created_by). */
function CreateRiskDialog({ open, onOpenChange, onCreated, me }: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onCreated: () => void;
  me: Me;
}) {
  const projects = useProjectOptions(open);
  const [projectId, setProjectId] = useState(NONE);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [category, setCategory] = useState(NONE);
  const [probability, setProbability] = useState("3");
  const [impact, setImpact] = useState("3");
  const [impactKind, setImpactKind] = useState(NONE);
  const [financialImpact, setFinancialImpact] = useState("");
  const [mitigation, setMitigation] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setProjectId(NONE);
      setTitle("");
      setDescription("");
      setCategory(NONE);
      setProbability("3");
      setImpact("3");
      setImpactKind(NONE);
      setFinancialImpact("");
      setMitigation("");
      setErr(null);
    }
  }, [open]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!title.trim()) { setErr("Укажите название риска"); return; }
    const p = numOrNull(probability);
    const im = numOrNull(impact);
    if (p === null || p < 1 || p > 5) { setErr("Вероятность — число от 1 до 5"); return; }
    if (im === null || im < 1 || im > 5) { setErr("Влияние — число от 1 до 5"); return; }
    setBusy(true);
    setErr(null);
    try {
      await api("/risks", {
        method: "POST",
        body: {
          project_id: projectId !== NONE ? projectId : null,
          title: title.trim(),
          description: description.trim() || null,
          category: category !== NONE ? category : null,
          probability: p,
          impact: im,
          impact_kind: impactKind !== NONE ? impactKind : null,
          financial_impact: numOrNull(financialImpact),
          mitigation: mitigation.trim() || null,
          status: "DETECTED",
          source_type: "USER",
          created_by: me.user.id,
        },
      });
      onCreated();
      onOpenChange(false);
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось создать риск");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!busy) onOpenChange(o); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Новый риск</DialogTitle>
          <DialogDescription>
            Риск попадёт в реестр со статусом «Обнаружено»; оценку можно выполнить кнопкой «Оценить»
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <Field label="Проект" hint="Необязательно: риск может не относиться к проекту">
            <Select value={projectId} onValueChange={setProjectId}>
              <SelectTrigger aria-label="Проект риска">
                <SelectValue placeholder={projects === null ? "Загрузка…" : "Выберите проект"} />
              </SelectTrigger>
              <SelectContent>
                {projects === null && <SelectItem value="__loading" disabled>Загрузка…</SelectItem>}
                <SelectItem value={NONE}>— Без проекта —</SelectItem>
                {(projects ?? []).map((p) => (
                  <SelectItem key={p.id} value={p.id}>{p.number ? `${p.number} · ${p.name}` : p.name}</SelectItem>
                ))}
              </SelectContent>
            </Select>
          </Field>
          <Field label="Название" required>
            <Input
              autoFocus
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="Срыв поставки щитов до начала монтажа"
            />
          </Field>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Field label="Категория">
              <Select value={category} onValueChange={setCategory}>
                <SelectTrigger aria-label="Категория риска"><SelectValue placeholder="Не указана" /></SelectTrigger>
                <SelectContent>
                  <SelectItem value={NONE}>— Не указана —</SelectItem>
                  {Object.entries(RISK_CATEGORY_LABELS).map(([value, label]) => (
                    <SelectItem key={value} value={value}>{label}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
            <Field label="Вид влияния" hint="На что влияет риск (методология оценки)">
              <Select value={impactKind} onValueChange={setImpactKind}>
                <SelectTrigger aria-label="Вид влияния риска"><SelectValue placeholder="Не указан" /></SelectTrigger>
                <SelectContent>
                  <SelectItem value={NONE}>— Не указан —</SelectItem>
                  {IMPACT_KIND_OPTIONS.map((k) => (
                    <SelectItem key={k} value={k}>{k}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
          </div>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            <Field label="Вероятность (1–5)" required>
              <Input type="number" min={1} max={5} step={0.5} value={probability} onChange={(e) => setProbability(e.target.value)} aria-label="Вероятность риска" />
            </Field>
            <Field label="Влияние (1–5)" required>
              <Input type="number" min={1} max={5} step={0.5} value={impact} onChange={(e) => setImpact(e.target.value)} aria-label="Влияние риска" />
            </Field>
            <Field label="Финансовое влияние, ₽">
              <Input type="number" step="any" value={financialImpact} onChange={(e) => setFinancialImpact(e.target.value)} placeholder="0" aria-label="Финансовое влияние риска" />
            </Field>
          </div>
          <Field label="Описание">
            <Textarea rows={2} value={description} onChange={(e) => setDescription(e.target.value)} placeholder="В чём состоит риск и чем он грозит…" />
          </Field>
          <Field label="Митигация">
            <Textarea rows={2} value={mitigation} onChange={(e) => setMitigation(e.target.value)} placeholder="План снижения риска: действия, ответственные, сроки…" />
          </Field>
          <ErrorText message={err} />
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy}>
              {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Создать
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** Оценка риска: POST /risks/{id}/assess — RISK SCORE = PROBABILITY × IMPACT (методика ТЗ 14 ч.1). */
function AssessRiskDialog({ risk, open, onOpenChange, onSaved }: {
  risk: RiskRow;
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onSaved: () => void;
}) {
  const { toast } = useToast();
  const [probability, setProbability] = useState(String(risk.probability));
  const [impact, setImpact] = useState(String(risk.impact));
  const [impactKind, setImpactKind] = useState(risk.impact_kind ?? NONE);
  const [financialImpact, setFinancialImpact] = useState(risk.financial_impact ? String(risk.financial_impact) : "");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setProbability(String(risk.probability));
      setImpact(String(risk.impact));
      setImpactKind(risk.impact_kind ?? NONE);
      setFinancialImpact(risk.financial_impact ? String(risk.financial_impact) : "");
      setErr(null);
    }
  }, [open, risk]);

  const p = numOrNull(probability);
  const im = numOrNull(impact);
  const previewScore = p !== null && im !== null ? p * im : null;
  const previewLevel = previewScore !== null ? riskLevel(previewScore) : null;

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (p === null || p < 1 || p > 5) { setErr("Вероятность — число от 1 до 5"); return; }
    if (im === null || im < 1 || im > 5) { setErr("Влияние — число от 1 до 5"); return; }
    setBusy(true);
    setErr(null);
    try {
      const res = await api<{ id: string; risk_score: number; risk_level: string }>(`/risks/${risk.id}/assess`, {
        method: "POST",
        body: {
          probability: p,
          impact: im,
          impact_kind: impactKind !== NONE ? impactKind : null,
          financial_impact: numOrNull(financialImpact),
        },
      });
      toast({
        title: `Риск оценён: ${fmtNum(res.risk_score)} — ${statusLabel(res.risk_level)}`,
        description: "RISK SCORE = PROBABILITY × IMPACT, методика сохранена в карточке риска",
      });
      onSaved();
      onOpenChange(false);
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось оценить риск");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!busy) onOpenChange(o); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Оценка риска</DialogTitle>
          <DialogDescription>{risk.title}</DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Field label="Вероятность (1–5)" required>
              <Input type="number" min={1} max={5} step={0.5} value={probability} onChange={(e) => setProbability(e.target.value)} aria-label="Вероятность риска" />
            </Field>
            <Field label="Влияние (1–5)" required>
              <Input type="number" min={1} max={5} step={0.5} value={impact} onChange={(e) => setImpact(e.target.value)} aria-label="Влияние риска" />
            </Field>
          </div>
          <Field label="Вид влияния" hint="Деньги / сроки / безопасность / договор / репутация / остановка (ТЗ 14 ч.1)">
            <Select value={impactKind} onValueChange={setImpactKind}>
              <SelectTrigger aria-label="Вид влияния риска"><SelectValue placeholder="Не указан" /></SelectTrigger>
              <SelectContent>
                <SelectItem value={NONE}>— Не указан —</SelectItem>
                {IMPACT_KIND_OPTIONS.map((k) => (
                  <SelectItem key={k} value={k}>{k}</SelectItem>
                ))}
              </SelectContent>
            </Select>
          </Field>
          <Field label="Финансовое влияние, ₽">
            <Input type="number" step="any" value={financialImpact} onChange={(e) => setFinancialImpact(e.target.value)} placeholder="0" aria-label="Финансовое влияние риска" />
          </Field>
          <div className="flex items-center gap-2 rounded-lg border bg-zinc-50 p-3 text-sm">
            <span className="text-zinc-500">Предварительная оценка:</span>
            {previewScore !== null && previewLevel ? (
              <>
                <b>{fmtNum(previewScore)}</b>
                <Badge variant="outline" className={severityBadge(previewLevel)}>{statusLabel(previewLevel)}</Badge>
              </>
            ) : (
              <span className="text-zinc-400">укажите вероятность и влияние</span>
            )}
          </div>
          <ErrorText message={err} />
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy}>
              {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Оценить
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** AI-анализ рисков: POST /projects/{id}/risk-analysis → job → поллинг GET /jobs/{id} → найденные риски добавляются в реестр только по подтверждению. */
interface AiFoundRisk {
  title: string;
  probability?: number | string;
  impact?: number | string;
  category?: string | null;
}

function AiRiskAnalysis({ me, onAdded }: { me: Me; onAdded: () => void }) {
  const { toast } = useToast();
  const [open, setOpen] = useState(false);
  const projects = useProjectOptions(open);
  const [projectId, setProjectId] = useState(NONE);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [found, setFound] = useState<AiFoundRisk[] | null>(null);
  const [aiTaskId, setAiTaskId] = useState<string | null>(null);
  const [addedIdx, setAddedIdx] = useState<Set<number>>(new Set());
  const canAdd = can(me.permissions, "risk.create");

  async function start() {
    if (projectId === NONE) { setError("Выберите проект для анализа"); return; }
    setRunning(true);
    setError(null);
    setFound(null);
    setAddedIdx(new Set());
    try {
      const { job_id } = await api<{ job_id: string }>(`/projects/${projectId}/risk-analysis`, { method: "POST" });
      const job = await pollJob(job_id);
      if (job.status !== "COMPLETED") {
        setError(job.error || "Анализ не завершился — попробуйте позже");
        return;
      }
      const output = (job.result?.output ?? null) as { risks?: unknown } | null;
      const list = Array.isArray(output?.risks) ? (output.risks as AiFoundRisk[]) : [];
      setFound(list);
      const tid = job.result?.ai_task_id;
      setAiTaskId(tid ? String(tid) : null);
      if (list.length === 0) {
        toast({ title: "AI не выявил рисков", description: "По выбранному проекту критичных сигналов нет" });
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Не удалось запустить AI-анализ");
    } finally {
      setRunning(false);
    }
  }

  async function addRisk(r: AiFoundRisk, idx: number) {
    try {
      await api("/risks", {
        method: "POST",
        body: {
          project_id: projectId !== NONE ? projectId : null,
          title: r.title,
          probability: Number(r.probability) || 3,
          impact: Number(r.impact) || 3,
          category: r.category ?? null,
          source_type: "AI",
          source_id: aiTaskId,
        },
      });
      setAddedIdx((prev) => new Set(prev).add(idx));
      toast({ title: "Риск добавлен в реестр", description: r.title });
      onAdded();
    } catch (e) {
      toast({ title: "Не удалось добавить риск", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    }
  }

  return (
    <>
      <Button size="sm" variant="outline" onClick={() => setOpen(true)}>
        <Sparkles className="mr-1 h-4 w-4" /> AI-анализ рисков
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>AI-анализ рисков проекта</DialogTitle>
            <DialogDescription>
              Агент RISK_ANALYST проверяет факты проекта (недопоставки, маржу, открытые проблемы).
              Найденное попадает в реестр только после подтверждения
            </DialogDescription>
          </DialogHeader>
          {running ? (
            <div className="flex items-center gap-3 py-6 text-sm text-zinc-600" role="status">
              <Loader2 className="h-4 w-4 animate-spin" /> Анализ выполняется, это может занять до минуты…
            </div>
          ) : (
            <div className="space-y-4">
              <Field label="Проект" required>
                <Select value={projectId} onValueChange={setProjectId}>
                  <SelectTrigger aria-label="Проект для AI-анализа рисков">
                    <SelectValue placeholder={projects === null ? "Загрузка…" : "Выберите проект"} />
                  </SelectTrigger>
                  <SelectContent>
                    {projects === null && <SelectItem value="__loading" disabled>Загрузка…</SelectItem>}
                    {(projects ?? []).map((p) => (
                      <SelectItem key={p.id} value={p.id}>{p.number ? `${p.number} · ${p.name}` : p.name}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>
              <ErrorText message={error} />
              {found !== null && (found.length === 0 ? (
                <p className="text-sm text-zinc-500">По выбранному проекту AI не выявил рисков.</p>
              ) : (
                <div className="max-h-72 space-y-2 overflow-y-auto pr-1">
                  {found.map((r, idx) => {
                    const score = (Number(r.probability) || 0) * (Number(r.impact) || 0);
                    return (
                      <div key={idx} className="rounded-lg border p-3 text-sm">
                        <div className="flex items-start justify-between gap-2">
                          <div className="font-medium">{r.title}</div>
                          {addedIdx.has(idx) ? (
                            <Badge variant="outline" className="border-emerald-200 bg-emerald-50 text-emerald-700">Добавлено</Badge>
                          ) : (
                            <Badge variant="outline" className={severityBadge(riskLevel(score))}>{statusLabel(riskLevel(score))}</Badge>
                          )}
                        </div>
                        <div className="mt-1 text-xs text-zinc-500">
                          P{fmtNum(r.probability)} × I{fmtNum(r.impact)} · {r.category ? (RISK_CATEGORY_LABELS[r.category] ?? r.category) : "категория не указана"}
                        </div>
                        {canAdd && !addedIdx.has(idx) && (
                          <Button size="sm" variant="outline" className="mt-2" onClick={() => addRisk(r, idx)}>
                            Добавить в реестр
                          </Button>
                        )}
                      </div>
                    );
                  })}
                </div>
              ))}
              {!canAdd && found !== null && found.length > 0 && (
                <p className="text-xs text-zinc-400">Для добавления рисков в реестр нужно право risk.create.</p>
              )}
              <DialogFooter className="gap-2">
                {found === null && (
                  <Button onClick={start} disabled={projectId === NONE}>
                    <Sparkles className="mr-1 h-4 w-4" /> Запустить анализ
                  </Button>
                )}
                <Button variant="outline" onClick={() => setOpen(false)}>{found === null ? "Отмена" : "Готово"}</Button>
              </DialogFooter>
            </div>
          )}
        </DialogContent>
      </Dialog>
    </>
  );
}

/* ================================ AI-ВЫВОДЫ ================================ */

function FindingsSection() {
  const [findings, setFindings] = useState<FindingRow[] | null>(null);
  const [evidence, setEvidence] = useState<Record<string, { id: string; page_number: number | null; quoted_text: string | null }[]>>({});
  useEffect(() => {
    apiList<FindingRow>("/ai-findings?page_size=50").then((r) => setFindings(r.rows)).catch(() => setFindings([]));
  }, []);

  async function showEvidence(f: FindingRow) {
    if (evidence[f.id]) return;
    try {
      const rows = await api<typeof evidence[string]>(`/ai-findings/${f.id}/evidence`);
      setEvidence((prev) => ({ ...prev, [f.id]: rows }));
    } catch { /* ignore */ }
  }

  async function feedback(f: FindingRow, type: "CONFIRMED" | "REJECTED") {
    try {
      await api(`/ai-findings/${f.id}/feedback`, { method: "POST", body: { feedback_type: type } });
      const rows = await apiList<FindingRow>("/ai-findings?page_size=50");
      setFindings(rows.rows);
    } catch { /* нет права */ }
  }

  if (!findings) return <Skeleton className="h-96" />;
  return (
    <div className="space-y-4">
      <Card className="border-dashed bg-zinc-50/50">
        <CardContent className="flex items-start gap-3 p-4 text-sm text-zinc-600">
          <Brain className="mt-0.5 h-5 w-5 shrink-0 text-violet-500" />
          AI-выводы никогда не меняют данные напрямую. Подтверждённый finding конвертируется в Issue
          и проходит workflow. Каждый вывод — с evidence (документ/страница/цитата).
        </CardContent>
      </Card>
      {findings.map((f) => (
        <Card key={f.id}>
          <CardHeader className="pb-2">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <CardTitle className="text-base">{f.title}</CardTitle>
                <CardDescription>
                  {ISSUE_TYPE_LABELS[f.finding_type] ?? f.finding_type} · {f.entity_type} · confidence{" "}
                  <b className={cn(f.confidence_level === "HIGH" ? "text-emerald-600" : "text-amber-600")}>
                    {f.confidence ? fmtNum(Number(f.confidence) * 100) + "%" : "—"} ({f.confidence_level})
                  </b>
                </CardDescription>
              </div>
              <div className="flex gap-2">
                <Badge variant="outline" className={severityBadge(f.severity)}>{statusLabel(f.severity)}</Badge>
                <Badge variant="outline" className={toneBadge(f.status)}>{statusLabel(f.status)}</Badge>
              </div>
            </div>
          </CardHeader>
          <CardContent className="space-y-3">
            {f.description && <p className="text-sm text-zinc-600">{f.description}</p>}
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="outline" onClick={() => showEvidence(f)}>
                Evidence ({f.evidence_count})
              </Button>
              {f.status !== "CONFIRMED" && f.status !== "REJECTED" && (
                <>
                  <Button size="sm" onClick={() => feedback(f, "CONFIRMED")} className="bg-emerald-600 hover:bg-emerald-500">
                    <CircleCheck className="mr-1 h-3.5 w-3.5" /> Подтвердить
                  </Button>
                  <Button size="sm" variant="outline" onClick={() => feedback(f, "REJECTED")} className="text-red-600">Отклонить</Button>
                </>
              )}
            </div>
            {evidence[f.id]?.map((ev) => (
              <div key={ev.id} className="rounded-lg border bg-amber-50/50 p-3 text-sm">
                <div className="text-xs font-medium text-amber-700">
                  Документ, стр. {ev.page_number ?? "—"}
                </div>
                {ev.quoted_text && <div className="mt-1 italic text-zinc-700">«{ev.quoted_text}»</div>}
              </div>
            ))}
          </CardContent>
        </Card>
      ))}
    </div>
  );
}
