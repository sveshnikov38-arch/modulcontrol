"use client";

/**
 * Detail Drawer для issues (R-06-050, ТЗ 6.49): правый drawer (shadcn Sheet) с
 * summary / evidence (expected-actual-difference) / owner / status / actions и
 * кнопкой [Открыть полностью] — переход в инлайн-карточку списка. Комментарии
 * в теле drawer'а (R-06-060, тот же CommentThread).
 */

import { useEffect, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import {
  Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle,
} from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { api, can, type Me } from "@/lib/mc-api";
import { fmtDateTime, fmtMoney, fmtNum, ISSUE_TYPE_LABELS, statusLabel } from "@/lib/mc-format";
import { severityBadge, toneBadge } from "@/components/mc/views/dashboard";
import { CommentThread } from "@/components/mc/comment-thread";
import { CopyLinkButton } from "@/components/mc/copy-link-button";
import { ArrowUpRight, CheckCheck, ExternalLink } from "lucide-react";
import { useToast } from "@/hooks/use-toast";
import { cn } from "@/lib/utils";

interface IssueDetail {
  id: string; number: string; title: string; description: string | null;
  type: string; severity: string; status: string; source_type: string | null;
  expected_value: unknown; actual_value: unknown; difference: unknown;
  financial_impact: number | null; schedule_impact_days: number | null;
  resolution: string | null; owner_user_id: string | null; created_at: string;
  project_id: string | null;
}

interface IssueActionRow {
  id: string; title: string; status: string; priority: string;
  assignee_id: string | null; due_date: string | null;
}

function jsonLines(value: unknown): string[] | null {
  if (value === null || value === undefined) return null;
  if (typeof value !== "object") return [String(value)];
  const entries = Object.entries(value as Record<string, unknown>);
  if (entries.length === 0) return null;
  return entries.map(([k, v]) =>
    `${k}: ${v !== null && typeof v === "object" ? JSON.stringify(v) : String(v)}`);
}

function EvidenceBlock({ title, value }: { title: string; value: unknown }) {
  const lines = jsonLines(value);
  return (
    <div className="rounded-lg border bg-white p-3">
      <div className="text-xs font-semibold text-zinc-500">{title}</div>
      {lines ? (
        <dl className="mt-1 space-y-0.5 text-sm">
          {lines.map((l, i) => <dd key={i} className="break-words text-zinc-700">{l}</dd>)}
        </dl>
      ) : (
        <div className="mt-1 text-sm text-zinc-400">—</div>
      )}
    </div>
  );
}

const ISSUE_SOURCE_LABELS: Record<string, string> = {
  RULE: "Правило", AI: "AI-анализ", USER: "Вручную", DELIVERY_AUDIT: "Аудит поставки",
};

export function IssueDrawer({ issueId, me, open, onOpenChange, onOpenFull, onResolved }: {
  issueId: string | null;
  me: Me;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** «Открыть полностью» — инлайн-карточка в списке раздела. */
  onOpenFull?: (issueId: string) => void;
  onResolved?: () => void;
}) {
  const { toast } = useToast();
  const [d, setD] = useState<IssueDetail | null>(null);
  const [actions, setActions] = useState<IssueActionRow[]>([]);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open || !issueId) { setD(null); return; }
    let alive = true;
    setD(null);
    api<IssueDetail>(`/issues/${issueId}`)
      .then((r) => { if (alive) setD(r); })
      .catch((e) => {
        if (alive) {
          setD(null);
          toast({ title: "Карточка проблемы недоступна", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
          onOpenChange(false);
        }
      });
    api<{ items: IssueActionRow[] }>(`/issues/${issueId}/actions`)
      .then((r) => { if (alive) setActions(r.items ?? []); })
      .catch(() => { if (alive) setActions([]); });
    return () => { alive = false; };
  }, [issueId, open]);

  const canResolve = can(me.permissions, "issue.resolve");

  async function resolve() {
    if (!issueId || busy) return;
    setBusy(true);
    try {
      await api(`/issues/${issueId}/resolve`, { method: "POST", body: { resolution: "Закрыто из Detail Drawer" } });
      toast({ title: "Проблема закрыта", description: "Решение зафиксировано в карточке" });
      onOpenChange(false);
      onResolved?.();
    } catch (e) {
      toast({ title: "Не удалось закрыть проблему", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="flex w-full flex-col gap-0 p-0 sm:max-w-lg" aria-describedby={undefined}>
        <SheetHeader className="border-b px-4 py-3.5">
          <SheetTitle className="flex items-center gap-2 text-base">
            {d ? (
              <>
                <span className="font-mono text-xs text-zinc-400">{d.number}</span>
                <span className="min-w-0 truncate">{d.title}</span>
                {/* R-06-058: пообъектная ссылка #/issues/<id> */}
                <CopyLinkButton entity="issues" id={d.id} label="Проблема" className="h-7 w-7 shrink-0" />
              </>
            ) : "Карточка проблемы"}
          </SheetTitle>
          <SheetDescription className="sr-only">
            Сводка, доказательства, статус и действия по проблеме
          </SheetDescription>
        </SheetHeader>

        <div className="min-h-0 flex-1 overflow-y-auto px-4 py-4">
          {!d ? (
            <div className="space-y-3">
              <Skeleton className="h-8 w-2/3" />
              <Skeleton className="h-24" />
              <Skeleton className="h-24" />
            </div>
          ) : (
            <div className="space-y-4">
              {/* Статус-строка */}
              <div className="flex flex-wrap items-center gap-1.5">
                <Badge variant="outline" className={severityBadge(d.severity)}>{statusLabel(d.severity)}</Badge>
                <Badge variant="outline" className={toneBadge(d.status)}>{statusLabel(d.status)}</Badge>
                <Badge variant="outline">{ISSUE_TYPE_LABELS[d.type] ?? d.type}</Badge>
                {d.source_type && (
                  <Badge variant="outline" className="text-zinc-500">
                    {ISSUE_SOURCE_LABELS[d.source_type] ?? d.source_type}
                  </Badge>
                )}
              </div>

              {/* Summary */}
              <div className="grid grid-cols-2 gap-3 text-sm">
                <div>
                  <div className="text-xs font-medium text-zinc-500">Финансовое влияние</div>
                  <div className={cn(d.financial_impact ? "font-semibold text-red-600" : "text-zinc-400")}>
                    {d.financial_impact ? fmtMoney(d.financial_impact) : "—"}
                  </div>
                </div>
                <div>
                  <div className="text-xs font-medium text-zinc-500">Влияние на срок</div>
                  <div className={cn(d.schedule_impact_days ? "font-semibold text-amber-600" : "text-zinc-400")}>
                    {d.schedule_impact_days ? `${fmtNum(d.schedule_impact_days)} дн.` : "—"}
                  </div>
                </div>
                <div>
                  <div className="text-xs font-medium text-zinc-500">Ответственный</div>
                  <div className="text-zinc-700">{d.owner_user_id ? d.owner_user_id.slice(0, 8) + "…" : "— не назначен"}</div>
                </div>
                <div>
                  <div className="text-xs font-medium text-zinc-500">Создано</div>
                  <div className="text-zinc-700">{fmtDateTime(d.created_at)}</div>
                </div>
              </div>

              {d.description && (
                <div>
                  <div className="text-xs font-medium text-zinc-500">Описание</div>
                  <p className="whitespace-pre-wrap break-words text-sm text-zinc-700">{d.description}</p>
                </div>
              )}

              <Separator />

              {/* Evidence: ожидаемое / фактическое / разница (доказательная база) */}
              <div className="space-y-2">
                <div className="text-xs font-semibold uppercase tracking-wide text-zinc-400">Evidence — доказательства</div>
                <EvidenceBlock title="Ожидаемое (источник истины)" value={d.expected_value} />
                <EvidenceBlock title="Фактическое (данные системы)" value={d.actual_value} />
                <EvidenceBlock title="Разница" value={d.difference} />
              </div>

              {d.resolution && (
                <div className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-sm">
                  <div className="text-xs font-semibold text-emerald-700">Решение</div>
                  <p className="mt-1 text-zinc-700">{d.resolution}</p>
                </div>
              )}

              <Separator />

              {/* Actions: задачи по проблеме */}
              <div className="space-y-2">
                <div className="text-xs font-semibold uppercase tracking-wide text-zinc-400">Действия (задачи)</div>
                {actions.length === 0 ? (
                  <p className="text-sm text-zinc-400">Действий ещё нет — назначьте из полной карточки</p>
                ) : actions.map((a) => (
                  <div key={a.id} className="flex items-center gap-2 rounded-lg border px-3 py-2 text-sm">
                    <span className="min-w-0 flex-1 truncate">{a.title}</span>
                    <Badge variant="outline" className="shrink-0 text-[10px]">{statusLabel(a.status)}</Badge>
                    {a.due_date && <span className="shrink-0 text-xs text-zinc-400">до {fmtDateTime(a.due_date)}</span>}
                  </div>
                ))}
              </div>

              <Separator />

              {/* Обсуждение (R-06-060) */}
              {issueId && (
                <div className="space-y-2">
                  <div className="text-xs font-semibold uppercase tracking-wide text-zinc-400">Обсуждение</div>
                  <CommentThread entityType="issue" entityId={issueId} />
                </div>
              )}
            </div>
          )}
        </div>

        {/* Действия drawer'а: Open full + resolve */}
        {d && (
          <div className="flex items-center gap-2 border-t bg-white px-4 py-3">
            <Button size="sm" variant="outline" onClick={() => { onOpenChange(false); onOpenFull?.(d.id); }}>
              <ExternalLink className="mr-1.5 h-3.5 w-3.5" /> Открыть полностью
            </Button>
            {canResolve && !["CLOSED", "RESOLVED", "REJECTED", "ACCEPTED_RISK"].includes(d.status) && (
              <Button size="sm" disabled={busy} onClick={resolve} className="ml-auto">
                <CheckCheck className="mr-1.5 h-3.5 w-3.5" /> Закрыть
              </Button>
            )}
            {d.project_id && (
              <Button size="sm" variant="ghost" className={cn(canResolve ? "" : "ml-auto")}
                      onClick={() => window.dispatchEvent(new CustomEvent("mc:open-project", { detail: { id: d.project_id, tab: "issues" } }))}
                      aria-label="Открыть проект проблемы">
                <ArrowUpRight className="mr-1 h-3.5 w-3.5" /> Проект
              </Button>
            )}
          </div>
        )}
      </SheetContent>
    </Sheet>
  );
}
