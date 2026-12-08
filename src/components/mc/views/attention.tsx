"use client";

/**
 * Центр внимания — единый операционный обзор подтверждённых проблем.
 *
 * Источник данных: GET /api/v1/attention/center (серверная агрегация,
 * READ-ONLY — без снимков и аудита). Категории/правила приоритета/дедупликация
 * определены в backend (app/services/attention_service.py) — здесь только
 * отображение, фильтры и переходы к исходным объектам. Фиктивных действий нет:
 * карточка показывает фактическое следующее допустимое действие (эндпоинт +
 * право) и навигацию к месту, где оно выполняется штатно.
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import type { ViewKey } from "@/components/mc/app-shell";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { api, apiEnvelope, can, type Me } from "@/lib/mc-api";
import { fmtDateTime, statusLabel } from "@/lib/mc-format";
import { severityBadge, toneBadge } from "./dashboard";
import { useDomainEvents } from "@/lib/mc-live";
import { cn } from "@/lib/utils";
import {
  AlertTriangle, Ban, ChevronRight, CircleAlert, Info, RefreshCw, ShieldAlert,
} from "lucide-react";

interface AttentionItem {
  id: string;
  dedup_key: string;
  categories: string[];
  category: string;
  kind: string;               // BLOCKER | WARNING | INFO
  severity: string;
  entity_type: string;
  entity_id: string;
  number: string | null;
  title: string;
  explanation: string;
  project_id: string | null;
  project: { id: string; number: string; name: string; status: string } | null;
  status: string | null;
  source: { module: string; model: string; endpoint: string; entity_ref?: string };
  last_confirmed_at: string | null;
  priority_reason: string;
  blocked: boolean | null;
  at_risk: string | null;
  next_action:
    | { label: string; method: string; endpoint: string | null; permission: string | null; note?: string }
    | null;
  link: { view: string; project_id: string | null; tab: string | null } | null;
  evidence: Record<string, unknown>;
  also_seen_in: { category: string; source?: string; priority_reason?: string }[];
}

interface AttentionMeta {
  counts: Record<string, number>;
  totals: { all: number; blocked: number; warnings: number; info: number };
  category_titles: Record<string, string>;
  category_permissions: Record<string, string>;
  coverage: Record<string, Record<string, unknown>>;
  excluded_categories: { category: string; required_permission: string }[];
}

const KIND_LABEL: Record<string, string> = {
  BLOCKER: "Блокер",
  WARNING: "Предупреждение",
  INFO: "Инфо",
};

const KIND_BADGE: Record<string, string> = {
  BLOCKER: "border-red-200 bg-red-50 text-red-700",
  WARNING: "border-amber-200 bg-amber-50 text-amber-700",
  INFO: "border-zinc-200 bg-zinc-50 text-zinc-600",
};

const KIND_ICON: Record<string, React.ElementType> = {
  BLOCKER: Ban,
  WARNING: AlertTriangle,
  INFO: Info,
};

/** Открыть исходный объект в штатном разделе (реальная навигация, не действие). */
function openSource(item: AttentionItem, onNavigate: (v: ViewKey) => void) {
  if (item.project_id) {
    window.dispatchEvent(new CustomEvent("mc:open-project", {
      detail: { id: item.project_id, tab: item.link?.tab ?? undefined },
    }));
    return;
  }
  // Коммерческие/технические сущности без проекта — через штатную навигацию раздела
  const viewByEntity: Record<string, string> = {
    quote: "commercial",
    approval_request: "commercial",
    issue: "control",
    shortage: "supply",
    delivery_audit: "supply",
  };
  const view = (viewByEntity[item.entity_type] ?? item.link?.view) as ViewKey | undefined;
  if (view) onNavigate(view);
}

export function AttentionView({ me, onNavigate }: {
  me: Me; onNavigate: (v: ViewKey) => void;
}) {
  const [items, setItems] = useState<AttentionItem[] | null>(null);
  const [meta, setMeta] = useState<AttentionMeta | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [category, setCategory] = useState<string>("all");
  const [severity, setSeverity] = useState<string>("all");
  const [projectId, setProjectId] = useState<string>("all");

  const load = useCallback(() => {
    const params = new URLSearchParams({ page_size: "200" });
    if (category !== "all") params.set("category", category);
    if (severity !== "all") params.set("severity", severity);
    if (projectId !== "all") params.set("project_id", projectId);
    apiEnvelope<AttentionItem>(`/attention/center?${params.toString()}`)
      .then(({ data, meta: m }) => {
        setItems(Array.isArray(data) ? data : []);
        setMeta(m as unknown as AttentionMeta);
        setError(null);
      })
      .catch((e: Error) => setError(e.message));
  }, [category, severity, projectId]);

  useEffect(() => { load(); }, [load, reloadKey]);

  // Живая перезагрузка на события домена (существующая SSE-инфраструктура)
  useDomainEvents(useCallback(() => setReloadKey((k) => k + 1), []),
    ["ISSUE_CREATED", "APPROVAL_REQUESTED", "APPROVAL_DECIDED", "JOB_FAILED", "SYSTEM_ALERT"]);

  const categoryChips = useMemo(() => {
    if (!meta) return [];
    return Object.entries(meta.category_titles)
      .map(([key, title]) => ({ key, title, count: meta.counts[key] ?? 0 }));
  }, [meta]);

  const truncatedSources = useMemo(() => {
    if (!meta?.coverage) return [];
    return Object.entries(meta.coverage)
      .filter(([, v]) => v && (v.truncated === true))
      .map(([k]) => meta.category_titles[k] ?? k);
  }, [meta]);

  const loading = items === null;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Центр внимания</h1>
          <p className="text-sm text-zinc-500">
            Единый обзор подтверждённых проблем, блокеров и необходимых действий
            из существующих модулей (только чтение; источник и время каждого
            элемента указаны на карточке)
          </p>
        </div>
        <Button variant="outline" size="sm" onClick={() => setReloadKey((k) => k + 1)}>
          <RefreshCw className="mr-1 h-4 w-4" /> Обновить
        </Button>
      </div>

      {/* Сводка по категориям — кликабельные фильтры */}
      <div className="flex flex-wrap gap-2">
        <Chip active={category === "all"} onClick={() => setCategory("all")}
          label="Все категории" count={meta?.totals.all ?? 0} />
        {categoryChips.map((c) => (
          <Chip key={c.key} active={category === c.key}
            onClick={() => setCategory(category === c.key ? "all" : c.key)}
            label={c.title} count={c.count} />
        ))}
      </div>

      {/* Фильтры */}
      <div className="flex flex-wrap items-center gap-2">
        <Select value={severity} onValueChange={setSeverity}>
          <SelectTrigger className="w-[190px]"><SelectValue placeholder="Серьёзность" /></SelectTrigger>
          <SelectContent>
            <SelectItem value="all">Любая серьёзность</SelectItem>
            <SelectItem value="CRITICAL">Критическая</SelectItem>
            <SelectItem value="HIGH">Высокая</SelectItem>
            <SelectItem value="MEDIUM">Средняя</SelectItem>
            <SelectItem value="LOW">Низкая</SelectItem>
          </SelectContent>
        </Select>
        <Select value={projectId} onValueChange={setProjectId}>
          <SelectTrigger className="w-[260px]"><SelectValue placeholder="Проект" /></SelectTrigger>
          <SelectContent>
            <SelectItem value="all">Все проекты</SelectItem>
            {(meta ? distinctProjects(items ?? []) : []).map((p) => (
              <SelectItem key={p.id} value={p.id}>
                {p.number ? `${p.number} — ${p.name}` : p.name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {(category !== "all" || severity !== "all" || projectId !== "all") && (
          <Button variant="ghost" size="sm"
            onClick={() => { setCategory("all"); setSeverity("all"); setProjectId("all"); }}>
            Сбросить фильтры
          </Button>
        )}
        <span className="ml-auto text-xs text-zinc-400">
          {meta ? (
            <>Всего: {meta.totals.all} · блокеров: {meta.totals.blocked} · предупреждений: {meta.totals.warnings}</>
          ) : null}
        </span>
      </div>

      {/* Честные ограничения источников */}
      {meta && meta.excluded_categories.length > 0 && (
        <Alert className="border-zinc-200 bg-zinc-50">
          <ShieldAlert className="h-4 w-4" />
          <AlertTitle>Часть категорий скрыта правами</AlertTitle>
          <AlertDescription>
            Для просмотра нужны права: {meta.excluded_categories.map(
              (e) => `${meta.category_titles[e.category] ?? e.category} (${e.required_permission})`).join(", ")}.
          </AlertDescription>
        </Alert>
      )}
      {truncatedSources.length > 0 && (
        <Alert className="border-amber-200 bg-amber-50">
          <CircleAlert className="h-4 w-4" />
          <AlertTitle>Источники просмотрены частично</AlertTitle>
          <AlertDescription>
            По категориям «{truncatedSources.join(", ")}» достигнуто ограничение
            объёма выборки — показаны наиболее свежие элементы. Уточните фильтрами
            (проект/категория), чтобы увидеть остальное.
          </AlertDescription>
        </Alert>
      )}

      {error && (
        <Alert variant="destructive">
          <AlertTriangle className="h-4 w-4" />
          <AlertTitle>Не удалось загрузить центр внимания</AlertTitle>
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      {loading && <Skeleton className="h-96 w-full" />}

      {!loading && !error && items && items.length === 0 && (
        <Card>
          <CardContent className="flex flex-col items-center gap-2 py-12 text-center">
            <Info className="h-8 w-8 text-emerald-500" />
            <p className="font-medium">Подтверждённых проблем нет</p>
            <p className="max-w-md text-sm text-zinc-500">
              Все подключённые источники (проблемы, Project Truth, поставки,
              Margin Guard, согласования, Closure Gate, изменения, техническое
              состояние) не содержат элементов, требующих внимания, по текущим
              фильтрам.
            </p>
          </CardContent>
        </Card>
      )}

      {!loading && !error && items && items.length > 0 && (
        <div className="space-y-3">
          {items.map((item) => (
            <AttentionCard key={item.id} item={item} meta={meta} me={me} onNavigate={onNavigate} />
          ))}
        </div>
      )}
    </div>
  );
}

function distinctProjects(items: AttentionItem[]) {
  const map = new Map<string, { id: string; number: string; name: string }>();
  for (const it of items) {
    if (it.project) map.set(it.project.id, it.project);
  }
  return [...map.values()].sort((a, b) => (a.number ?? "").localeCompare(b.number ?? ""));
}

function Chip({ active, onClick, label, count }: {
  active: boolean; onClick: () => void; label: string; count: number;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        "rounded-full border px-3 py-1.5 text-xs font-medium transition-colors",
        active
          ? "border-zinc-900 bg-zinc-900 text-white"
          : "border-zinc-200 bg-white text-zinc-600 hover:bg-zinc-50"
      )}
    >
      {label}
      <span className={cn("ml-1.5 rounded-full px-1.5 py-0.5 text-[10px]",
        active ? "bg-white/20 text-white" : "bg-zinc-100 text-zinc-500")}>
        {count}
      </span>
    </button>
  );
}

function AttentionCard({ item, meta, me, onNavigate }: {
  item: AttentionItem; meta: AttentionMeta | null; me: Me; onNavigate: (v: ViewKey) => void;
}) {
  const KindIcon = KIND_ICON[item.kind] ?? Info;
  const titles = meta?.category_titles ?? {};
  const primary = titles[item.category] ?? item.category;
  const alsoCats = item.also_seen_in
    ?.map((a) => titles[a.category] ?? a.category)
    .filter((t) => t !== primary) ?? [];
  const action = item.next_action;
  const actionAllowed = !action?.permission || can(me.permissions, action.permission);

  return (
    <Card className={cn(
      item.blocked === true || item.kind === "BLOCKER" ? "border-red-100 bg-red-50/40" : null
    )}>
      <CardContent className="p-4 sm:p-5">
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant="outline" className={cn("border", KIND_BADGE[item.kind])}>
            <KindIcon className="mr-1 h-3 w-3" />
            {KIND_LABEL[item.kind] ?? item.kind}
          </Badge>
          <Badge variant="outline" className={cn("border", severityBadge(item.severity))}>
            {statusLabel(item.severity)}
          </Badge>
          {item.status && (
            <Badge variant="outline" className={cn("border", toneBadge(item.status))}>
              {statusLabel(item.status)}
            </Badge>
          )}
          {item.number && (
            <span className="rounded bg-zinc-100 px-1.5 py-0.5 font-mono text-xs text-zinc-600">
              {item.number}
            </span>
          )}
          <span className="ml-auto text-xs text-zinc-400">
            подтверждено: {fmtDateTime(item.last_confirmed_at)}
          </span>
        </div>

        <h3 className="mt-2 font-medium leading-snug">{item.title}</h3>

        {item.project && (
          <button
            type="button"
            className="mt-1 text-sm text-zinc-500 underline-offset-2 hover:text-zinc-900 hover:underline"
            onClick={() => openSource(item, onNavigate)}
          >
            Проект {item.project.number ? `${item.project.number} — ` : ""}
            {item.project.name}
          </button>
        )}

        <p className="mt-1.5 text-sm text-zinc-700">{item.explanation}</p>

        {item.at_risk && (
          <p className="mt-1.5 text-sm text-amber-700">
            {item.blocked === true ? "Заблокировано" : "Под риском"}: {item.at_risk}
          </p>
        )}

        <p className="mt-2 text-xs text-zinc-500">
          <span className="font-medium text-zinc-600">Почему в центре внимания:</span>{" "}
          {item.priority_reason}
        </p>

        <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-zinc-400">
          <span>Источник: {primary} · {item.source?.model}</span>
          <span className="hidden sm:inline">·</span>
          <span className="font-mono">{item.source?.endpoint}</span>
          {alsoCats.length > 0 && (
            <span className="text-zinc-500">также: {alsoCats.join(", ")}</span>
          )}
        </div>

        <div className="mt-3 flex flex-wrap items-center gap-2">
          <Button size="sm" variant="outline" onClick={() => openSource(item, onNavigate)}>
            Открыть объект <ChevronRight className="ml-1 h-4 w-4" />
          </Button>
          {action && (
            <span className="text-xs text-zinc-500">
              Допустимое действие: {action.label}
              {action.permission
                ? actionAllowed
                  ? ` (право: ${action.permission} — доступно)`
                  : ` (требуется право ${action.permission}; у вас его нет — откройте объект для просмотра)`
                : action.note ? ` (${action.note})` : ""}
            </span>
          )}
        </div>
      </CardContent>
    </Card>
  );
}
