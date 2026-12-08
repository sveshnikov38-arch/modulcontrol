"use client";

/**
 * AI Assistant (ТЗ 6.35-6.37, R-06-036/037/038):
 * - чат с WHY → EVIDENCE → IMPACT → ACTION (бэкенд-контракт /assistant/chat);
 * - Sources: блок evidence-цитат (entity_type/label) + кнопка [Открыть Project Truth];
 * - контекст текущего экрана: project_id открытой карточки проекта передаётся
 *   в /assistant/chat (context.project_id) — R-06-037;
 * - AI Action UI: NAVIGATE-действия исполняются переходом, CREATE_TASK — только
 *   через [Создать] (POST /assistant/action, право ai.approve_action) с [Отмена]
 *   и подтверждением результата — R-06-038 (Human-in-the-loop).
 */

import { useEffect, useRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Skeleton } from "@/components/ui/skeleton";
import { api, apiList } from "@/lib/mc-api";
import { fmtDateTime, fmtNum } from "@/lib/mc-format";
import { aiSourceLabel, useAiProvider } from "@/hooks/use-ai-provider";
import { cn } from "@/lib/utils";
import { Brain, Check, ExternalLink, FileText, Send, Sparkles, User, X } from "lucide-react";
import { useToast } from "@/hooks/use-toast";

/** Бэкенд-контракт (app/ai/assistant.py): evidence и actions с requires_confirmation. */
interface Citation { entity_type: string; entity_id: string; label: string; url?: string | null }
interface AssistantAction {
  type: string;
  requires_confirmation?: boolean;
  payload?: Record<string, unknown>;
}
interface ChatMessage {
  role: "user" | "assistant";
  text: string;
  why?: string | null;
  impact?: string | null;
  evidence?: Citation[];
  recommended_action?: string | null;
  confidence_level?: string | null;
  actions?: AssistantAction[];
  /** Состояние confirmed-действий (R-06-038): idle → confirmed ("Задача создана") / dismissed. */
  actionResults?: Record<number, { ok: boolean; text: string }>;
}

interface AgentRow {
  id: string; code: string; name: string; description: string; agent_type: string;
  autonomy_level: number; status: string;
}
interface FindingRow {
  id: string; title: string; finding_type: string; severity: string; status: string;
  description?: string | null; confidence?: number | null; confidence_level?: string | null;
  evidence_count?: number; created_at?: string | null; entity_type?: string; entity_id?: string;
}

const SUGGESTIONS = [
  "Что требует моего внимания сейчас?",
  "Почему маржа проекта ниже плана?",
  "Какие риски по срокам?",
];

const ENTITY_LABELS: Record<string, string> = {
  issue: "Issue", project: "Проект", document: "Документ", knowledge: "Знание",
  equipment: "Оборудование", task: "Задача", delivery: "Поставка", quote: "КП",
};

/** /projects/{id} → id (для NAVIGATE-действий бэкенда). */
function projectIdFromUrl(url?: string | null): string | null {
  if (!url) return null;
  const m = /\/projects\/([^/?#]+)/.exec(url);
  return m ? decodeURIComponent(m[1]) : null;
}

export function AssistantView({ projectId }: { projectId?: string | null }) {
  const provider = useAiProvider();
  const { toast } = useToast();
  const [messages, setMessages] = useState<ChatMessage[]>([
    {
      role: "assistant",
      text: "Здравствуйте! Я AI-ассистент MODULCONTROL. Отвечаю по схеме WHY → EVIDENCE → IMPACT → ACTION, "
          + "ссылаюсь на документы и данные проекта. Спросите о марже, рисках, недопоставках — или выберите вопрос ниже.",
    },
  ]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [actionBusy, setActionBusy] = useState<number | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);

  async function send(text?: string) {
    const message = (text ?? input).trim();
    if (!message || busy) return;
    setInput("");
    setMessages((m) => [...m, { role: "user", text: message }]);
    setBusy(true);
    try {
      // R-06-037: контекст текущего экрана — открытый проект (context.project_id)
      const res = await api<{
        answer: string; why?: string | null; impact?: string | null;
        evidence?: Citation[]; recommended_action?: string | null;
        confidence_level?: string | null; actions?: AssistantAction[];
      }>("/assistant/chat", {
        method: "POST",
        body: { message, context: projectId ? { project_id: projectId, view: "assistant" } : { view: "assistant" } },
      });
      setMessages((m) => [...m, {
        role: "assistant",
        text: res.answer,
        why: res.why,
        impact: res.impact,
        evidence: res.evidence ?? [],
        recommended_action: res.recommended_action,
        confidence_level: res.confidence_level,
        actions: res.actions ?? [],
      }]);
    } catch (e) {
      setMessages((m) => [...m, { role: "assistant", text: e instanceof Error ? e.message : "Ошибка запроса" }]);
    } finally {
      setBusy(false);
      setTimeout(() => bottomRef.current?.scrollIntoView({ behavior: "smooth" }), 100);
    }
  }

  /** R-06-038: NAVIGATE — переход без подтверждения; подтверждаемые — POST /assistant/action. */
  async function runAction(msgIndex: number, actionIndex: number, a: AssistantAction) {
    if (a.type === "NAVIGATE") {
      const pid = projectIdFromUrl(a.payload?.url as string | undefined);
      if (pid) window.dispatchEvent(new CustomEvent("mc:open-project", { detail: { id: pid, tab: "truth" } }));
      return;
    }
    setActionBusy(actionIndex);
    try {
      const res = await api<{ created: string | null; id?: string; note?: string }>(
        "/assistant/action",
        { method: "POST", body: { action_type: a.type, payload: a.payload ?? {} } },
      );
      const okText = res.created
        ? `Создано: ${res.created}${res.id ? ` (${res.id.slice(0, 8)}…)` : ""}`
        : (res.note ?? "Действие выполнено");
      setMessages((m) => m.map((msg, i) => i === msgIndex
        ? { ...msg, actionResults: { ...(msg.actionResults ?? {}), [actionIndex]: { ok: true, text: okText } } }
        : msg));
      toast({ title: "Действие подтверждено", description: okText });
    } catch (e) {
      const errText = e instanceof Error ? e.message : "Не удалось выполнить действие";
      // 403 ai.approve_action — честная причина в чате
      setMessages((m) => m.map((msg, i) => i === msgIndex
        ? { ...msg, actionResults: { ...(msg.actionResults ?? {}), [actionIndex]: { ok: false, text: errText } } }
        : msg));
    } finally {
      setActionBusy(null);
    }
  }

  function dismissAction(msgIndex: number, actionIndex: number) {
    setMessages((m) => m.map((msg, i) => i === msgIndex
      ? { ...msg, actionResults: { ...(msg.actionResults ?? {}), [actionIndex]: { ok: false, text: "Действие отменено" } } }
      : msg));
  }

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-bold tracking-tight">
          <Sparkles className="h-6 w-6 text-violet-500" /> AI-ассистент
        </h1>
        <p className="text-sm text-zinc-500">
          Human-in-the-loop: действия выполняются только после подтверждения. Источник — {aiSourceLabel(provider)}.
          {projectId && (
            <Badge variant="outline" className="ml-2 border-emerald-200 text-emerald-700" title="context.project_id текущего экрана">
              контекст: открытый проект
            </Badge>
          )}
        </p>
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="flex flex-col lg:col-span-2">
          <CardContent className="flex min-h-[28rem] flex-1 flex-col p-0">
            <ScrollArea className="flex-1 px-4 py-4">
              <div className="space-y-4">
                {messages.map((m, i) => (
                  <div key={i} className={cn("flex gap-3", m.role === "user" && "flex-row-reverse")}>
                    <div className={cn("flex h-8 w-8 shrink-0 items-center justify-center rounded-full",
                      m.role === "user" ? "bg-zinc-900 text-white" : "bg-violet-100 text-violet-600")}>
                      {m.role === "user" ? <User className="h-4 w-4" /> : <Brain className="h-4 w-4" />}
                    </div>
                    <div className={cn("max-w-[80%] rounded-2xl px-4 py-3 text-sm leading-relaxed",
                      m.role === "user" ? "bg-zinc-900 text-white" : "bg-zinc-100 text-zinc-800")}>
                      <div className="whitespace-pre-wrap">{m.text}</div>
                      {m.why && (
                        <div className="mt-2 rounded-lg bg-white/70 px-3 py-2 text-xs text-zinc-600">
                          <span className="font-semibold">WHY:</span> {m.why}
                        </div>
                      )}
                      {m.impact && (
                        <div className="mt-1 rounded-lg bg-white/70 px-3 py-2 text-xs text-zinc-600">
                          <span className="font-semibold">IMPACT:</span> {m.impact}
                        </div>
                      )}

                      {/* R-06-036: Sources — evidence-цитаты ответа */}
                      {m.evidence && m.evidence.length > 0 && (
                        <div className="mt-3 space-y-1.5">
                          <div className="text-xs font-semibold text-zinc-500">Sources — источники ответа:</div>
                          {m.evidence.map((c, j) => (
                            <div key={`${c.entity_type}-${c.entity_id}-${j}`}
                                 className="flex items-center gap-2 rounded-lg border bg-white px-2.5 py-1.5 text-xs">
                              <FileText className="h-3.5 w-3.5 shrink-0 text-zinc-400" />
                              <span className="min-w-0 flex-1 truncate">{c.label || c.entity_id}</span>
                              <Badge variant="outline" className="shrink-0 text-[10px]">
                                {ENTITY_LABELS[c.entity_type] ?? c.entity_type}
                              </Badge>
                            </div>
                          ))}
                        </div>
                      )}
                      {m.confidence_level && (
                        <div className="mt-2 text-[11px] text-zinc-400">Уверенность: {m.confidence_level}</div>
                      )}

                      {/* R-06-038: AI Action UI — [Создать]/[Отмена] + подтверждение */}
                      {m.actions && m.actions.length > 0 && (
                        <div className="mt-3 space-y-2">
                          <div className="text-xs font-semibold text-zinc-500">Действия (требуют подтверждения):</div>
                          {m.actions.map((a, j) => {
                            const result = m.actionResults?.[j];
                            return (
                              <div key={j} className="rounded-lg border bg-white px-3 py-2 text-xs">
                                <div className="flex flex-wrap items-center gap-2">
                                  <Badge variant="outline" className="text-[10px]">{a.type}</Badge>
                                  <span className="min-w-0 flex-1 text-zinc-700">
                                    {a.type === "NAVIGATE"
                                      ? (a.payload?.label as string ?? "Открыть Project Truth")
                                      : String(a.payload?.title ?? a.type)}
                                  </span>
                                  {!result && (
                                    <>
                                      {a.type === "NAVIGATE" ? (
                                        <Button size="sm" variant="outline" className="h-7 text-xs"
                                                onClick={() => void runAction(i, j, a)}>
                                          <ExternalLink className="mr-1 h-3 w-3" /> Открыть Project Truth
                                        </Button>
                                      ) : a.requires_confirmation !== false ? (
                                        <>
                                          <Button size="sm" className="h-7 text-xs" disabled={actionBusy === j}
                                                  onClick={() => void runAction(i, j, a)}>
                                            <Check className="mr-1 h-3 w-3" /> Создать
                                          </Button>
                                          <Button size="sm" variant="ghost" className="h-7 text-xs"
                                                  onClick={() => dismissAction(i, j)}>
                                            <X className="mr-1 h-3 w-3" /> Отмена
                                          </Button>
                                        </>
                                      ) : null}
                                    </>
                                  )}
                                  {result && (
                                    <span className={cn("font-medium", result.ok ? "text-emerald-700" : "text-zinc-500")}>
                                      {result.ok ? "✔ " : "✕ "}{result.text}
                                    </span>
                                  )}
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  </div>
                ))}
                {busy && (
                  <div className="flex gap-3">
                    <div className="flex h-8 w-8 items-center justify-center rounded-full bg-violet-100 text-violet-600">
                      <Brain className="h-4 w-4 animate-pulse" />
                    </div>
                    <div className="rounded-2xl bg-zinc-100 px-4 py-3">
                      <Skeleton className="h-4 w-40" />
                    </div>
                  </div>
                )}
                <div ref={bottomRef} />
              </div>
            </ScrollArea>
            <div className="border-t p-3">
              <div className="mb-2 flex flex-wrap gap-2">
                {SUGGESTIONS.map((s) => (
                  <button key={s} onClick={() => send(s)}
                          className="rounded-full border bg-zinc-50 px-3 py-1 text-xs text-zinc-600 transition-colors hover:bg-zinc-100">
                    {s}
                  </button>
                ))}
              </div>
              <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); send(); }}>
                <Input value={input} onChange={(e) => setInput(e.target.value)} placeholder="Задайте вопрос о проекте…" disabled={busy} />
                <Button type="submit" disabled={busy || !input.trim()}>
                  <Send className="h-4 w-4" />
                </Button>
              </form>
            </div>
          </CardContent>
        </Card>

        <div className="space-y-4">
          <AgentsCard />
          <FindingsMiniCard />
        </div>
      </div>
    </div>
  );
}

function AgentsCard() {
  const [agents, setAgents] = useState<AgentRow[] | null>(null);
  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const res = await apiList<AgentRow>("/ai/agents");
        if (alive) setAgents(res.rows);
      } catch {
        if (alive) setAgents([]);
      }
    })();
    return () => {
      alive = false;
    };
  }, []);
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Реестр агентов</CardTitle>
        <CardDescription>Уровни автономии 0–4; у каждого — свои права и инструменты</CardDescription>
      </CardHeader>
      <CardContent>
        {!agents && <Skeleton className="h-40" />}
        {agents && (
          <div className="space-y-2">
            {agents.map((a) => (
              <div key={a.id} className="rounded-lg border px-3 py-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-sm font-medium">{a.name}</span>
                  <Badge variant="outline" className="text-[10px]">автономия {fmtNum(a.autonomy_level)}/4</Badge>
                </div>
                <div className="text-xs text-zinc-500">{a.description}</div>
              </div>
            ))}
            {agents.length === 0 && <div className="text-sm text-zinc-400">Реестр недоступен</div>}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

/**
 * Последние AI-выводы (R-06-042): каждый вывод — с данными (описание),
 * периодом (created_at), выборкой (evidence_count) и уверенностью (методика).
 */
function FindingsMiniCard() {
  const [findings, setFindings] = useState<FindingRow[] | null>(null);
  useEffect(() => {
    apiList<FindingRow>("/ai-findings?page_size=5").then((r) => setFindings(r.rows)).catch(() => setFindings([]));
  }, []);
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Последние AI-выводы</CardTitle>
        <CardDescription>Каждый вывод: данные · период · выборка · уверенность</CardDescription>
      </CardHeader>
      <CardContent className="space-y-2">
        {!findings && <Skeleton className="h-24" />}
        {findings?.map((f) => (
          <div key={f.id} className="rounded-lg border px-3 py-2 text-sm">
            <div className="flex items-center gap-2">
              <span className="min-w-0 flex-1 truncate font-medium">{f.title}</span>
              <Badge variant="outline" className={cn("shrink-0 text-[10px]", f.severity === "CRITICAL" && "border-red-200 text-red-700")}>
                {f.severity}
              </Badge>
            </div>
            {f.description && <div className="mt-1 line-clamp-3 text-xs text-zinc-600">{f.description}</div>}
            <dl className="mt-1.5 grid grid-cols-2 gap-x-3 gap-y-0.5 text-[11px] text-zinc-400">
              <div><dt className="inline">Данные: </dt><dd className="inline">{f.finding_type}</dd></div>
              <div><dt className="inline">Период: </dt><dd className="inline">{f.created_at ? fmtDateTime(f.created_at) : "—"}</dd></div>
              <div><dt className="inline">Выборка: </dt><dd className="inline">evidence ×{f.evidence_count ?? 0}</dd></div>
              <div><dt className="inline">Методика: </dt><dd className="inline">уверенность {f.confidence_level ?? (f.confidence != null ? `${Math.round(f.confidence * 100)}%` : "—")}</dd></div>
            </dl>
          </div>
        ))}
        {findings && findings.length === 0 && <div className="text-sm text-zinc-400">Выводов нет</div>}
      </CardContent>
    </Card>
  );
}
