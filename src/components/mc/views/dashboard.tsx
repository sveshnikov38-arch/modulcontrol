"use client";

import { useEffect, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { api, apiList, type Me } from "@/lib/mc-api";
import { fmtMoney, fmtPercent, marginKindTitle, statusLabel, statusTone } from "@/lib/mc-format";
import { cn } from "@/lib/utils";
import { OnboardingChecklist } from "@/components/mc/onboarding/checklist";
import {
  AlertTriangle, ArrowRight, CalendarClock, FileWarning, PackageX,
  Siren, TrendingDown, Wallet,
} from "lucide-react";

interface Attention {
  critical_issues: number;
  financial_risk_projects: number;
  shortages: number;
  unapproved_changes: number;
  documents_review: number;
  deadline_risk_projects: number;
  active_projects: number;
  rfq_in_work: number;
  overdue_tasks: number;
  open_risks: number;
}

interface AnalyticsOverview {
  projects: { total: number; active: number; overdue: number; critical: number };
  issues_open: number;
  risks_open: number;
  finance: { revenue: number; cost: number; margin: number; margin_percent: number; kind: string };
}

interface ProjectRow {
  id: string;
  number: string;
  name: string;
  status: string;
  health_status: string;
  planned_revenue: number | null;
  planned_margin: number | null;
  actual_revenue: number | null;
  actual_cost: number | null;
  actual_margin: number | null;
  planned_end_date: string | null;
}

interface IssueRow {
  id: string;
  number: string;
  title: string;
  type: string;
  severity: string;
  status: string;
  financial_impact: number | null;
  created_at: string;
}

const TONE_CARD: Record<string, string> = {
  critical: "border-red-200 bg-red-50/60",
  warning: "border-amber-200 bg-amber-50/60",
  ok: "border-emerald-200 bg-emerald-50/60",
};

export function DashboardView({ me, onNavigate }: { me: Me; onNavigate: (v: "projects" | "control" | "supply" | "analytics" | "assistant" | "commercial" | "learn") => void }) {
  const [attention, setAttention] = useState<Attention | null>(null);
  const [analytics, setAnalytics] = useState<AnalyticsOverview | null>(null);
  const [projects, setProjects] = useState<ProjectRow[]>([]);
  const [issues, setIssues] = useState<IssueRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    (async () => {
      try {
        const [att, proj] = await Promise.all([
          api<Attention>("/dashboard"),
          apiList<ProjectRow>("/projects?page_size=10"),
        ]);
        setAttention(att);
        setProjects(proj.rows);
        try {
          setIssues((await apiList<IssueRow>("/issues?page_size=6&sort=-created_at")).rows);
        } catch { /* нет права issue.read */ }
        try {
          setAnalytics(await api<AnalyticsOverview>("/analytics/dashboard"));
        } catch { /* нет права analytics.read */ }
      } catch (e) {
        setError(e instanceof Error ? e.message : "Не удалось загрузить дашборд");
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  if (loading) {
    return (
      <div className="space-y-6">
        <Skeleton className="h-8 w-64" />
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-28" />)}
        </div>
        <Skeleton className="h-72" />
      </div>
    );
  }

  if (error || !attention) {
    return (
      <Alert variant="destructive">
        <AlertTriangle className="h-4 w-4" />
        <AlertTitle>Ошибка загрузки</AlertTitle>
        <AlertDescription>{error}</AlertDescription>
      </Alert>
    );
  }

  const cards = [
    { label: "Критические проблемы", value: attention.critical_issues, icon: Siren, tone: attention.critical_issues > 0 ? "critical" : "ok", view: "control" as const },
    { label: "Недопоставки", value: attention.shortages, icon: PackageX, tone: attention.shortages > 0 ? "critical" : "ok", view: "supply" as const },
    { label: "Несогласованные изменения", value: attention.unapproved_changes, icon: FileWarning, tone: attention.unapproved_changes > 0 ? "warning" : "ok", view: "control" as const },
    { label: "Документы на проверке", value: attention.documents_review, icon: FileWarning, tone: attention.documents_review > 0 ? "warning" : "ok", view: "projects" as const },
    { label: "Проекты с риском срока", value: attention.deadline_risk_projects, icon: CalendarClock, tone: attention.deadline_risk_projects > 0 ? "warning" : "ok", view: "projects" as const },
    { label: "Проекты с фин. риском", value: attention.financial_risk_projects, icon: Wallet, tone: attention.financial_risk_projects > 0 ? "warning" : "ok", view: "analytics" as const },
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Требует внимания</h1>
          <p className="text-sm text-zinc-500">
            {me.organization.name} · активных проектов: {attention.active_projects}, RFQ в работе: {attention.rfq_in_work}
          </p>
        </div>
        <Button variant="outline" size="sm" onClick={() => onNavigate("assistant")}>
          Спросить AI-ассистента <ArrowRight className="ml-1 h-4 w-4" />
        </Button>
      </div>

      {/* Онбординг: чеклист первых шагов (скрывается после выполнения/закрытия) */}
      <OnboardingChecklist me={me} onNavigate={onNavigate} />

      {/* Attention cards */}
      {/* grid-cols-1 (minmax(0,1fr)) обязателен на mobile: без явных base-колонок
          неявная auto-колонка раздувается до max-content (nowrap/truncate-строки)
          и даёт горизонтальное переполнение при 390px (инцидент 20.11.2026, +302px). */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {cards.map((c) => (
          <button key={c.label} onClick={() => onNavigate(c.view)} className="text-left">
            <Card className={cn("h-full transition-shadow hover:shadow-md", TONE_CARD[c.tone])}>
              <CardContent className="flex items-start gap-4 p-5">
                <div className={cn(
                  "flex h-10 w-10 shrink-0 items-center justify-center rounded-lg",
                  c.tone === "critical" ? "bg-red-100 text-red-600"
                    : c.tone === "warning" ? "bg-amber-100 text-amber-600" : "bg-emerald-100 text-emerald-600"
                )}>
                  <c.icon className="h-5 w-5" />
                </div>
                <div>
                  <div className="text-3xl font-bold leading-none">{c.value}</div>
                  <div className="mt-1 text-sm text-zinc-600">{c.label}</div>
                </div>
              </CardContent>
            </Card>
          </button>
        ))}
      </div>

      {/* Finance strip */}
      {analytics && (
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-base">Финансовый снимок портфеля</CardTitle>
            <CardDescription>Данные считаются на backend; прогнозы помечаются FORECAST ≠ FACT</CardDescription>
          </CardHeader>
          <CardContent className="grid grid-cols-2 gap-4 sm:grid-cols-4">
            <div>
              <div className="text-xs text-zinc-500">Выручка (факт)</div>
              <div className="text-lg font-semibold">{fmtMoney(analytics.finance.revenue)}</div>
            </div>
            <div>
              <div className="text-xs text-zinc-500">Затраты</div>
              <div className="text-lg font-semibold">{fmtMoney(analytics.finance.cost)}</div>
            </div>
            <div>
              <div className="text-xs text-zinc-500" title={marginKindTitle(analytics.finance.kind)}>Маржа (текущая оценка)</div>
              <div className="text-lg font-semibold">{fmtMoney(analytics.finance.margin)}</div>
            </div>
            <div>
              <div className="text-xs text-zinc-500" title={marginKindTitle(analytics.finance.kind)}>Маржинальность</div>
              <div className={cn("text-lg font-semibold", analytics.finance.margin_percent < 18 ? "text-amber-600" : "text-emerald-600")}>
                {fmtPercent(analytics.finance.margin_percent, 1)}
              </div>
            </div>
          </CardContent>
        </Card>
      )}

      {/* grid-cols-1: см. комментарий выше — неявная auto-колонка грида без явных
          base-колонок ширится по max-content карточек (truncate-строки) → +302px на 390px. */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {/* Projects */}
        <Card>
          <CardHeader className="flex-row items-center justify-between space-y-0 pb-2">
            <CardTitle className="text-base">Проекты</CardTitle>
            <Button variant="ghost" size="sm" onClick={() => onNavigate("projects")}>
              Все проекты <ArrowRight className="ml-1 h-4 w-4" />
            </Button>
          </CardHeader>
          <CardContent className="space-y-3">
            {projects.length === 0 && <div className="py-6 text-center text-sm text-zinc-400">Проектов пока нет</div>}
            {projects.map((p) => {
              const margin = p.actual_revenue && p.actual_cost
                ? ((p.actual_revenue - p.actual_cost) / p.actual_revenue) * 100 : null;
              return (
                <div key={p.id} className="flex items-center justify-between gap-3 rounded-lg border p-3">
                  <div className="min-w-0">
                    <div className="truncate text-sm font-medium">{p.name}</div>
                    <div className="text-xs text-zinc-500">{p.number} · срок {p.planned_end_date ? new Date(p.planned_end_date).toLocaleDateString("ru-RU") : "—"}</div>
                  </div>
                  <div className="flex shrink-0 items-center gap-2">
                    {margin !== null && (
                      <Badge
                        variant="outline"
                        className={margin < 18 ? "border-amber-300 text-amber-700" : "border-emerald-300 text-emerald-700"}
                        title="По сохранённым значениям проекта (actual_*): значение не пересчитывается живым расчётом и может отличаться от текущей формулы"
                      >
                        <TrendingDown className="mr-1 h-3 w-3" />{margin.toFixed(1)}%
                      </Badge>
                    )}
                    <Badge className={cn("border", toneBadge(p.health_status))}>{statusLabel(p.health_status)}</Badge>
                  </div>
                </div>
              );
            })}
          </CardContent>
        </Card>

        {/* Issues */}
        <Card>
          <CardHeader className="flex-row items-center justify-between space-y-0 pb-2">
            <CardTitle className="text-base">Открытые расхождения</CardTitle>
            <Button variant="ghost" size="sm" onClick={() => onNavigate("control")}>
              Центр контроля <ArrowRight className="ml-1 h-4 w-4" />
            </Button>
          </CardHeader>
          <CardContent className="space-y-3">
            {issues.length === 0 && <div className="py-6 text-center text-sm text-zinc-400">Нет данных (нет права или проблем)</div>}
            {issues.filter((i) => !["CLOSED", "REJECTED", "RESOLVED"].includes(i.status)).slice(0, 5).map((i) => (
              <div key={i.id} className="flex items-start justify-between gap-3 rounded-lg border p-3">
                <div className="min-w-0">
                  <div className="truncate text-sm font-medium">{i.title}</div>
                  <div className="text-xs text-zinc-500">{i.number} · {i.type.replaceAll("_", " ")}</div>
                </div>
                <div className="flex shrink-0 flex-col items-end gap-1">
                  <Badge variant="outline" className={severityBadge(i.severity)}>{statusLabel(i.severity)}</Badge>
                  {i.financial_impact ? <span className="text-xs text-zinc-500">{fmtMoney(i.financial_impact)}</span> : null}
                </div>
              </div>
            ))}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

export function toneBadge(status: unknown): string {
  const t = statusTone(status);
  return t === "critical" ? "border-red-200 bg-red-50 text-red-700 hover:bg-red-50"
    : t === "warning" ? "border-amber-200 bg-amber-50 text-amber-700 hover:bg-amber-50"
    : t === "success" ? "border-emerald-200 bg-emerald-50 text-emerald-700 hover:bg-emerald-50"
    : t === "info" ? "border-sky-200 bg-sky-50 text-sky-700 hover:bg-sky-50"
    : "border-zinc-200 bg-zinc-50 text-zinc-600 hover:bg-zinc-50";
}

export function severityBadge(severity: unknown): string {
  const s = String(severity ?? "").toUpperCase();
  return s === "CRITICAL" ? "border-red-200 bg-red-50 text-red-700"
    : s === "HIGH" ? "border-orange-200 bg-orange-50 text-orange-700"
    : s === "MEDIUM" ? "border-amber-200 bg-amber-50 text-amber-700"
    : "border-zinc-200 bg-zinc-50 text-zinc-600";
}

