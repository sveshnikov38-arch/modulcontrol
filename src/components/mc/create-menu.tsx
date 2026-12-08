"use client";

/**
 * Меню «+ Создать» в шапке: лид / RFQ / проект / договор / проблема.
 * Пункты видны только при наличии соответствующего права создания (me.permissions + can()).
 * Каждый пункт открывает Dialog с контролируемой формой; сабмит — POST через api().
 */

import { useEffect, useState } from "react";
import type { ViewKey } from "@/components/mc/app-shell";
import { Button } from "@/components/ui/button";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel,
  DropdownMenuSeparator, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { api, apiList, can, type Me } from "@/lib/mc-api";
import { markOnboardingStep } from "@/lib/mc-onboarding";
import { useToast } from "@/hooks/use-toast";
import {
  Building2, FileInput, FileSpreadsheet, FileText, FolderPlus, ListChecks, Loader2, PackageSearch,
  Plus, ShieldAlert, ShoppingCart, Upload, UserPlus,
} from "lucide-react";

type CreateKind = "lead" | "rfq" | "project" | "issue" | "contract" | "client" | "quote" | "task";

const NONE = "__none";

interface ClientOption { id: string; name: string }
interface ProjectOption { id: string; name: string; number: string }
interface LeadOption { id: string; name: string }
/** Выигранное КП для заключения договора (Select в ContractDialog / fixed-режим из карточки КП). */
export interface QuoteOption { id: string; number: string; title: string; total: number }

const KIND_TITLES: Record<CreateKind, string> = {
  lead: "Лид", rfq: "RFQ", project: "Проект", issue: "Проблема", contract: "Договор",
  client: "Клиент", quote: "КП", task: "Задача",
};

/** Строку из number-инпута → number | null (пусто/нечисло → null). */
function numOrNull(v: string): number | null {
  const t = v.trim().replace(/\s/g, "").replace(",", ".");
  if (!t) return null;
  const n = Number(t);
  return Number.isFinite(n) ? n : null;
}

/** 12 типов проблем, принимаемых POST /issues (сверено с валидацией эндпоинта). */
const ISSUE_TYPE_OPTIONS: { value: string; label: string }[] = [
  { value: "QUANTITY_MISMATCH", label: "Расхождение количества" },
  { value: "PRICE_DEVIATION", label: "Отклонение цены" },
  { value: "MISSING_ITEM", label: "Отсутствует позиция" },
  { value: "DOCUMENT_MISSING", label: "Отсутствует документ" },
  { value: "UNAUTHORIZED_SUBSTITUTION", label: "Несогласованная замена" },
  { value: "SCHEDULE_DELAY", label: "Задержка срока" },
  { value: "BUDGET_EXCEEDED", label: "Превышение бюджета" },
  { value: "CONTRACT_DEVIATION", label: "Отклонение от договора" },
  { value: "QUALITY", label: "Качество" },
  { value: "PAYMENT", label: "Оплата" },
  { value: "SCOPE_CREEP", label: "Расширение объёма работ" },
  { value: "OTHER", label: "Другое" },
];

/**
 * Номер сущности: для projects/rfqs колонка number NOT NULL, а generic CRUD генерирует
 * номер только при number_field в спецификации — поэтому номер формирует клиент
 * (формат как в seed: PRJ-2026-0003) из максимального существующего номера за год.
 * Коллизии с софт-удалёнными номерами ловит retry на бэкенде (crud.py create_item).
 */
export async function nextNumber(resource: string, prefix: string): Promise<string> {
  const year = new Date().getFullYear();
  try {
    const { rows } = await apiList<{ number?: string | null }>(`/${resource}?page_size=100`);
    const re = new RegExp(`^${prefix}-${year}-(\\d+)$`);
    const max = rows.reduce((m, r) => {
      const match = r.number?.match(re);
      return match ? Math.max(m, parseInt(match[1], 10)) : m;
    }, 0);
    return `${prefix}-${year}-${String(max + 1).padStart(4, "0")}`;
  } catch {
    return `${prefix}-${year}-${Date.now().toString().slice(-4)}`;
  }
}

function Field({ label, required, hint, children }: {
  label: string;
  required?: boolean;
  hint?: string;
  children: React.ReactNode;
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

/** Загрузка справочника клиентов (для Select в формах). */
function useClients(enabled: boolean) {
  const [clients, setClients] = useState<ClientOption[] | null>(null);
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    apiList<ClientOption>("/clients?page_size=100")
      .then((r) => { if (alive) setClients(r.rows); })
      .catch(() => { if (alive) setClients([]); });
    return () => { alive = false; };
  }, [enabled]);
  return clients;
}

/** Загрузка лидов (для привязки RFQ к лиду воронки). */
function useLeads(enabled: boolean) {
  const [leads, setLeads] = useState<LeadOption[] | null>(null);
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    apiList<LeadOption>("/leads?page_size=100")
      .then((r) => { if (alive) setLeads(r.rows); })
      .catch(() => { if (alive) setLeads([]); });
    return () => { alive = false; };
  }, [enabled]);
  return leads;
}

/** Загрузка RFQ (для привязки КП к запросу в QuoteDialog, R-06-062). */
function useRfqList(enabled: boolean) {
  const [rfqs, setRfqs] = useState<{ id: string; number: string; title?: string | null }[] | null>(null);
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    apiList<{ id: string; number: string; title?: string | null }>("/rfqs?page_size=100")
      .then((r) => { if (alive) setRfqs(r.rows); })
      .catch(() => { if (alive) setRfqs([]); });
    return () => { alive = false; };
  }, [enabled]);
  return rfqs;
}

/** Загрузка справочника проектов (для Select в форме проблемы). */
function useProjects(enabled: boolean) {
  const [projects, setProjects] = useState<ProjectOption[] | null>(null);
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    apiList<ProjectOption>("/projects?page_size=100")
      .then((r) => { if (alive) setProjects(r.rows); })
      .catch(() => { if (alive) setProjects([]); });
    return () => { alive = false; };
  }, [enabled]);
  return projects;
}

/** Загрузка выигранных КП (для заключения договора / привязки проекта). */
function useWonQuotes(enabled: boolean) {
  const [quotes, setQuotes] = useState<(QuoteOption & { client_id?: string | null })[] | null>(null);
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    apiList<QuoteOption & { title?: string | null; client_id?: string | null }>("/quotes?status=WON&page_size=100")
      .then((r) => { if (alive) setQuotes(r.rows.map((q) => ({ ...q, title: q.title ?? "" }))); })
      .catch(() => { if (alive) setQuotes([]); });
    return () => { alive = false; };
  }, [enabled]);
  return quotes;
}

function ClientSelect({ clients, value, onChange, allowEmpty = true }: {
  clients: ClientOption[] | null;
  value: string;
  onChange: (v: string) => void;
  allowEmpty?: boolean;
}) {
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger aria-label="Клиент">
        <SelectValue placeholder={clients === null ? "Загрузка…" : "Выберите клиента"} />
      </SelectTrigger>
      <SelectContent>
        {clients === null && <SelectItem value="__loading" disabled>Загрузка…</SelectItem>}
        {clients !== null && clients.length === 0 && <SelectItem value="__empty" disabled>Нет клиентов в справочнике</SelectItem>}
        {allowEmpty && <SelectItem value={NONE}>— Без привязки —</SelectItem>}
        {(clients ?? []).map((c) => (
          <SelectItem key={c.id} value={c.id}>{c.name}</SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

/* ---------------- Лид ---------------- */

/* C-2 (GAP-007 кр.1): повторный лид помечается дубль-кандидатом — серверная
   проверка /leads/duplicates-check по нормализованному имени; политика
   WARN_NOT_BLOCK — создание не блокируется. */
interface LeadDupCandidate {
  id: string; name: string; status: string; client_id: string | null;
}

function LeadDialog({ open, onOpenChange, onCreated }: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onCreated: (id: string) => void;
}) {
  const clients = useClients(open);
  const [name, setName] = useState("");
  const [clientId, setClientId] = useState(NONE);
  const [source, setSource] = useState("");
  const [estimatedValue, setEstimatedValue] = useState("");
  const [description, setDescription] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [dupCandidates, setDupCandidates] = useState<LeadDupCandidate[]>([]);

  // Отложенная дедуп-проверка по названию (только своя организация; ошибка
  // проверки не мешает созданию).
  useEffect(() => {
    const trimmed = name.trim();
    if (!open || trimmed.length < 3) { setDupCandidates([]); return; }
    const t = setTimeout(async () => {
      try {
        const res = await api<{ candidates: LeadDupCandidate[] }>("/leads/duplicates-check", {
          method: "POST",
          body: { name: trimmed },
        });
        setDupCandidates(res.candidates ?? []);
      } catch {
        setDupCandidates([]);
      }
    }, 500);
    return () => clearTimeout(t);
  }, [open, name]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!name.trim()) { setErr("Укажите название лида (клиент/потребность)"); return; }
    setBusy(true);
    setErr(null);
    try {
      const created = await api<{ id: string }>("/leads", {
        method: "POST",
        body: {
          name: name.trim(),
          client_id: clientId !== NONE ? clientId : null,
          source: source.trim() || null,
          status: "NEW",
          estimated_value: numOrNull(estimatedValue),
          description: description.trim() || null,
        },
      });
      onCreated(created.id);
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось создать лид");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!busy) onOpenChange(o); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Новый лид</DialogTitle>
          <DialogDescription>Первичный контакт или потребность клиента</DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <Field label="Название лида / клиент" required>
            <Input
              autoFocus
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="ПАО «Северный завод» — модернизация КИПиА"
            />
          </Field>
          <Field label="Существующий клиент" hint="Необязательно: привяжите лид к карточке клиента из справочника">
            <ClientSelect clients={clients} value={clientId} onChange={setClientId} />
          </Field>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Field label="Источник">
              <Input value={source} onChange={(e) => setSource(e.target.value)} placeholder="Сайт, звонок, выставка…" />
            </Field>
            <Field label="Оценка, ₽">
              <Input
                type="number" min="0" step="any"
                value={estimatedValue}
                onChange={(e) => setEstimatedValue(e.target.value)}
                placeholder="0"
              />
            </Field>
          </div>
          <Field label="Описание потребности">
            <Textarea
              rows={3}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Что требуется клиенту, объём, сроки…"
            />
          </Field>
          {dupCandidates.length > 0 && (
            <div className="rounded-lg border border-amber-200 bg-amber-50 p-3" role="alert">
              <p className="text-sm font-medium text-amber-800">
                Похожие лиды уже есть ({dupCandidates.length})
              </p>
              <p className="mt-1 text-xs text-amber-700">
                Возможно, это повторное обращение — создание не блокируется. Если это тот же
                заказчик, привяжите существующего клиента выше.
              </p>
              <ul className="mt-2 space-y-1 text-xs text-amber-900">
                {dupCandidates.slice(0, 5).map((c) => (
                  <li key={c.id}>
                    <span className="font-medium">{c.name}</span>
                    <span className="ml-1 text-amber-700">({c.status})</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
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

/* ---------------- RFQ ---------------- */

function RfqDialog({ open, onOpenChange, onCreated }: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onCreated: (id: string) => void;
}) {
  const clients = useClients(open);
  const leads = useLeads(open);
  const [title, setTitle] = useState("");
  const [clientId, setClientId] = useState(NONE);
  const [leadId, setLeadId] = useState(NONE);
  const [priority, setPriority] = useState("NORMAL");
  const [deadline, setDeadline] = useState("");
  const [description, setDescription] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!title.trim()) { setErr("Укажите предмет запроса (title)"); return; }
    setBusy(true);
    setErr(null);
    try {
      const created = await api<{ id: string }>("/rfqs", {
        method: "POST",
        body: {
          number: await nextNumber("rfqs", "RFQ"),
          title: title.trim(),
          client_id: clientId !== NONE ? clientId : null,
          lead_id: leadId !== NONE ? leadId : null,
          priority,
          deadline: deadline || null,
          status: "NEW",
          source_channel: "MANUAL",
          description: description.trim() || null,
        },
      });
      onCreated(created.id);
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось создать RFQ");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!busy) onOpenChange(o); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Новый RFQ</DialogTitle>
          <DialogDescription>Запрос коммерческого предложения от клиента</DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <Field label="Предмет запроса" required>
            <Input
              autoFocus
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="Поставка щитового оборудования и КИПиА"
            />
          </Field>
          <Field label="Клиент">
            <ClientSelect clients={clients} value={clientId} onChange={setClientId} />
          </Field>
          <Field label="Лид" hint="Необязательно: свяжите RFQ с лидом воронки — отслеживание сделки от первого контакта">
            <Select value={leadId} onValueChange={setLeadId}>
              <SelectTrigger aria-label="Лид">
                <SelectValue placeholder={leads === null ? "Загрузка…" : "Без лида"} />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value={NONE}>— Без лида —</SelectItem>
                {(leads ?? []).map((l) => (
                  <SelectItem key={l.id} value={l.id}>{l.name}</SelectItem>
                ))}
              </SelectContent>
            </Select>
          </Field>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Field label="Приоритет">
              <Select value={priority} onValueChange={setPriority}>
                <SelectTrigger aria-label="Приоритет"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="LOW">Низкий</SelectItem>
                  <SelectItem value="NORMAL">Обычный</SelectItem>
                  <SelectItem value="HIGH">Высокий</SelectItem>
                </SelectContent>
              </Select>
            </Field>
            <Field label="Срок ответа">
              <Input type="date" value={deadline} onChange={(e) => setDeadline(e.target.value)} />
            </Field>
          </div>
          <Field label="Описание">
            <Textarea
              rows={3}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Состав оборудования, условия поставки, особенности проекта…"
            />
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

/* ---------------- Проект ---------------- */

function ProjectDialog({ open, onOpenChange, onCreated }: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onCreated: (id: string) => void;
}) {
  const clients = useClients(open);
  const wonQuotes = useWonQuotes(open);
  const [name, setName] = useState("");
  const [clientId, setClientId] = useState(NONE);
  const [quoteId, setQuoteId] = useState(NONE);
  const [plannedRevenue, setPlannedRevenue] = useState("");
  const [plannedCost, setPlannedCost] = useState("");
  const [plannedStart, setPlannedStart] = useState("");
  const [plannedEnd, setPlannedEnd] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const selectedQuote = (wonQuotes ?? []).find((q) => q.id === quoteId) ?? null;

  // Выбрано КП → подтягиваем клиента и плановую выручку (если не заполнены вручную)
  useEffect(() => {
    if (!selectedQuote) return;
    if (selectedQuote.client_id) setClientId(selectedQuote.client_id);
    if (selectedQuote.total != null && !plannedRevenue) setPlannedRevenue(String(selectedQuote.total));
  }, [quoteId]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!name.trim()) { setErr("Укажите название проекта"); return; }
    setBusy(true);
    setErr(null);
    try {
      const created = await api<{ id: string }>("/projects", {
        method: "POST",
        body: {
          number: await nextNumber("projects", "PRJ"),
          name: name.trim(),
          client_id: clientId !== NONE ? clientId : null,
          quote_id: quoteId !== NONE ? quoteId : null,
          status: "PLANNING",
          planned_revenue: numOrNull(plannedRevenue),
          planned_cost: numOrNull(plannedCost),
          planned_start_date: plannedStart || null,
          planned_end_date: plannedEnd || null,
        },
      });
      onCreated(created.id);
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось создать проект");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!busy) onOpenChange(o); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Новый проект</DialogTitle>
          <DialogDescription>Карточка проекта со сквозным контролем RFQ → поставка → сдача</DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <Field label="Название проекта" required>
            <Input
              autoFocus
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Модернизация КИПиА установки подготовки воды"
            />
          </Field>
          <Field label="Клиент">
            <ClientSelect clients={clients} value={clientId} onChange={setClientId} />
          </Field>
          <Field label="Привязать выигранное КП" hint="Необязательно: клиент и выручка подтянутся из КП; договор позже можно заключить из карточки проекта">
            <Select value={quoteId} onValueChange={setQuoteId}>
              <SelectTrigger aria-label="Выигранное КП">
                <SelectValue placeholder={wonQuotes === null ? "Загрузка…" : "Без привязки к КП"} />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value={NONE}>— Без привязки —</SelectItem>
                {wonQuotes !== null && wonQuotes.length === 0 && (
                  <SelectItem value="__empty" disabled>Нет КП в статусе «Выиграно»</SelectItem>
                )}
                {(wonQuotes ?? []).map((q) => (
                  <SelectItem key={q.id} value={q.id}>{q.number}{q.title ? ` · ${q.title}` : ""}</SelectItem>
                ))}
              </SelectContent>
            </Select>
          </Field>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Field label="Плановая выручка, ₽">
              <Input type="number" min="0" step="any" value={plannedRevenue}
                     onChange={(e) => setPlannedRevenue(e.target.value)} placeholder="0" />
            </Field>
            <Field label="Плановые затраты, ₽">
              <Input type="number" min="0" step="any" value={plannedCost}
                     onChange={(e) => setPlannedCost(e.target.value)} placeholder="0" />
            </Field>
            <Field label="План начала">
              <Input type="date" value={plannedStart} onChange={(e) => setPlannedStart(e.target.value)} />
            </Field>
            <Field label="План окончания">
              <Input type="date" value={plannedEnd} onChange={(e) => setPlannedEnd(e.target.value)} />
            </Field>
          </div>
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

/* ---------------- Договор (из выигранного КП, номер по шаблону) ---------------- */

/**
 * Заключение договора по выигранному КП: клиент и сумма подтягиваются автоматически,
 * номер — превью от бэкенда (шаблон организации, напр. «02-ПО/2026»), можно отредактировать.
 * initialQuote — когда КП зафиксировано заранее (кнопка «Создать договор» в карточке КП).
 */
export function ContractDialog({ open, onOpenChange, onCreated, initialQuote }: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onCreated: (result: { id: string; number: string; projectId: string | null }) => void;
  initialQuote?: QuoteOption | null;
}) {
  const wonQuotes = useWonQuotes(open && !initialQuote);
  const [quoteId, setQuoteId] = useState(NONE);
  const [number, setNumber] = useState("");
  const [name, setName] = useState("");
  const [contractType, setContractType] = useState("SUPPLY");
  const [contractDate, setContractDate] = useState("");
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [value, setValue] = useState("");
  const [createProject, setCreateProject] = useState(true);
  const [projectName, setProjectName] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const selectedQuote: QuoteOption | null = initialQuote
    ?? (wonQuotes ?? []).find((q) => q.id === quoteId) ?? null;

  // Превью номера по шаблону организации + дата договора по умолчанию — сегодня
  useEffect(() => {
    if (!open) return;
    setNumber("");
    setErr(null);
    setContractDate(new Date().toISOString().slice(0, 10));
    api<{ number: string }>("/contracts/next-number")
      .then((r) => setNumber(r.number))
      .catch(() => {});
  }, [open]);

  // Автозаполнение названия/суммы по выбранному КП
  useEffect(() => {
    if (!selectedQuote) return;
    setName((prev) => prev || `Договор по КП ${selectedQuote.number}${selectedQuote.title ? ` — ${selectedQuote.title}` : ""}`);
    setValue(selectedQuote.total != null ? String(selectedQuote.total) : "");
  }, [selectedQuote]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedQuote) { setErr("Выберите выигранное КП"); return; }
    setBusy(true);
    setErr(null);
    try {
      const created = await api<{ id: string; number: string; project: { id: string } | null }>("/contracts/from-quote", {
        method: "POST",
        body: {
          quote_id: selectedQuote.id,
          number: number.trim() || null,
          name: name.trim() || null,
          contract_type: contractType,
          contract_date: contractDate || null,
          start_date: startDate || null,
          end_date: endDate || null,
          contract_value: numOrNull(value),
          create_project: createProject,
          project_name: projectName.trim() || null,
        },
      });
      onCreated({ id: created.id, number: created.number, projectId: created.project?.id ?? null });
      onOpenChange(false);
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось создать договор");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!busy) onOpenChange(o); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Заключить договор</DialogTitle>
          <DialogDescription>
            Договор по выигранному КП: клиент, сумма и валюта подтягиваются автоматически. Номер — по шаблону организации (можно изменить).
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          {initialQuote ? (
            <div className="rounded-lg border bg-zinc-50 p-3 text-sm">
              <span className="font-medium">{initialQuote.number}</span>
              {initialQuote.title ? <span className="text-zinc-500"> · {initialQuote.title}</span> : null}
              <span className="text-zinc-500"> · {initialQuote.total?.toLocaleString("ru-RU")} ₽</span>
            </div>
          ) : (
            <Field label="Выигранное КП" required hint="Договор заключается по КП в статусе «Выиграно»">
              <Select value={quoteId} onValueChange={setQuoteId}>
                <SelectTrigger aria-label="Выигранное КП">
                  <SelectValue placeholder={wonQuotes === null ? "Загрузка…" : "Выберите КП"} />
                </SelectTrigger>
                <SelectContent>
                  {wonQuotes === null && <SelectItem value="__loading" disabled>Загрузка…</SelectItem>}
                  {wonQuotes !== null && wonQuotes.length === 0 && <SelectItem value="__empty" disabled>Нет КП в статусе «Выиграно»</SelectItem>}
                  {(wonQuotes ?? []).map((q) => (
                    <SelectItem key={q.id} value={q.id}>{q.number}{q.title ? ` · ${q.title}` : ""}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
          )}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Field label="Номер договора" hint="По шаблону организации — можно изменить">
              <Input value={number} onChange={(e) => setNumber(e.target.value)} placeholder="02-ПО/2026" />
            </Field>
            <Field label="Тип договора">
              <Select value={contractType} onValueChange={setContractType}>
                <SelectTrigger aria-label="Тип договора"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="SUPPLY">Поставка оборудования</SelectItem>
                  <SelectItem value="SUPPLY_INSTALL">Поставка и монтаж</SelectItem>
                  <SelectItem value="SERVICE">Услуги / работы</SelectItem>
                  <SelectItem value="OTHER">Прочее</SelectItem>
                </SelectContent>
              </Select>
            </Field>
          </div>
          <Field label="Название договора">
            <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Заполнится из КП" />
          </Field>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            <Field label="Дата договора">
              <Input type="date" value={contractDate} onChange={(e) => setContractDate(e.target.value)} />
            </Field>
            <Field label="Начало">
              <Input type="date" value={startDate} onChange={(e) => setStartDate(e.target.value)} />
            </Field>
            <Field label="Окончание">
              <Input type="date" value={endDate} onChange={(e) => setEndDate(e.target.value)} />
            </Field>
          </div>
          <Field label="Стоимость договора, ₽" hint="По умолчанию — итог КП">
            <Input type="number" min="0" step="any" value={value} onChange={(e) => setValue(e.target.value)} placeholder="0" />
          </Field>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={createProject} onChange={(e) => setCreateProject(e.target.checked)}
                   className="h-4 w-4 accent-zinc-900" aria-label="Создать проект" />
            Создать проект и привязать к договору и КП (сквозная цепочка)
          </label>
          {createProject && (
            <Field label="Название проекта">
              <Input value={projectName} onChange={(e) => setProjectName(e.target.value)}
                     placeholder={`Проект по договору ${number || "…"}`} />
            </Field>
          )}
          <ErrorText message={err} />
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy}>
              {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Создать договор
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/* ---------------- Проблема ---------------- */

const SEVERITY_OPTIONS = [
  { value: "CRITICAL", label: "Критичная" },
  { value: "HIGH", label: "Высокая" },
  { value: "MEDIUM", label: "Средняя" },
  { value: "LOW", label: "Низкая" },
];

function IssueDialog({ open, onOpenChange, onCreated }: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onCreated: (id: string) => void;
}) {
  const projects = useProjects(open);
  const [projectId, setProjectId] = useState(NONE);
  const [type, setType] = useState(ISSUE_TYPE_OPTIONS[0].value);
  const [severity, setSeverity] = useState("MEDIUM");
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [financialImpact, setFinancialImpact] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!title.trim()) { setErr("Укажите заголовок проблемы"); return; }
    setBusy(true);
    setErr(null);
    try {
      const created = await api<{ id: string }>("/issues", {
        method: "POST",
        body: {
          project_id: projectId !== NONE ? projectId : null,
          type,
          severity,
          title: title.trim(),
          description: description.trim() || null,
          financial_impact: numOrNull(financialImpact),
        },
      });
      onCreated(created.id);
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось создать проблему");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!busy) onOpenChange(o); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Новая проблема</DialogTitle>
          <DialogDescription>Расхождение, зафиксированное вручную (попадёт в центр контроля)</DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <Field label="Проект" hint="Необязательно: проблема может не относиться к проекту">
            <Select value={projectId} onValueChange={setProjectId}>
              <SelectTrigger aria-label="Проект">
                <SelectValue placeholder={projects === null ? "Загрузка…" : "Выберите проект"} />
              </SelectTrigger>
              <SelectContent>
                {projects === null && <SelectItem value="__loading" disabled>Загрузка…</SelectItem>}
                <SelectItem value={NONE}>— Без проекта —</SelectItem>
                {(projects ?? []).map((p) => (
                  <SelectItem key={p.id} value={p.id}>{p.number} · {p.name}</SelectItem>
                ))}
              </SelectContent>
            </Select>
          </Field>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Field label="Тип" required>
              <Select value={type} onValueChange={setType}>
                <SelectTrigger aria-label="Тип проблемы"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {ISSUE_TYPE_OPTIONS.map((t) => (
                    <SelectItem key={t.value} value={t.value}>{t.label}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
            <Field label="Критичность" required>
              <Select value={severity} onValueChange={setSeverity}>
                <SelectTrigger aria-label="Критичность"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {SEVERITY_OPTIONS.map((s) => (
                    <SelectItem key={s.value} value={s.value}>{s.label}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
          </div>
          <Field label="Заголовок" required>
            <Input
              autoFocus
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="Недопоставка по позиции №3 спецификации"
            />
          </Field>
          <Field label="Описание">
            <Textarea
              rows={3}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Детали расхождения, затронутые документы и позиции…"
            />
          </Field>
          <Field label="Финансовое влияние, ₽">
            <Input
              type="number" step="any"
              value={financialImpact}
              onChange={(e) => setFinancialImpact(e.target.value)}
              placeholder="0"
            />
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

/* ---------------- Меню ---------------- */

/** КП (R-06-062: 11 сущностей ТЗ 6.61): POST /quotes — тот же контракт, что
 *  CreateQuoteDialog в commercial.tsx (дублировать импорт нельзя: цикл модулей).
 *  Позиции добавляются версиями в разделе КП. */
function QuoteDialog({ open, onOpenChange, onCreated }: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onCreated: (id: string) => void;
}) {
  const clients = useClients(open);
  const rfqs = useRfqList(open);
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
      const created = await api<{ id: string }>("/quotes", { method: "POST", body });
      onCreated(created.id);
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось создать КП");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!busy) onOpenChange(o); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Новое КП</DialogTitle>
          <DialogDescription>
            Черновик КП; позиции добавляются версиями в разделе «Коммерческий → КП» (любое изменение — новая версия, ТЗ 19 ч.2).
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <Field label="Название" required>
            <Input autoFocus value={title} onChange={(e) => setTitle(e.target.value)}
                   placeholder="Поставка оборудования НС-2" aria-label="Название КП" />
          </Field>
          <Field label="Клиент">
            <ClientSelect clients={clients} value={clientId} onChange={setClientId} />
          </Field>
          <Field label="RFQ" hint="Необязательно: КП можно создать и без запроса">
            <Select value={rfqId} onValueChange={setRfqId}>
              <SelectTrigger aria-label="RFQ">
                <SelectValue placeholder={rfqs === null ? "Загрузка…" : "Без RFQ"} />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value={NONE}>— Без RFQ —</SelectItem>
                {(rfqs ?? []).map((r) => (
                  <SelectItem key={r.id} value={r.id}>{r.number}{r.title ? ` — ${r.title}` : ""}</SelectItem>
                ))}
              </SelectContent>
            </Select>
          </Field>
          <Field label="Действует до">
            <Input type="date" value={validUntil} onChange={(e) => setValidUntil(e.target.value)} />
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

/** Задача (R-06-062: 11 сущностей ТЗ 6.61): POST /tasks — required title,
 *  проект/приоритет/срок опциональны (write_fields ресурса tasks). Задачи живут
 *  в разделе «Исполнение»; статус-машина TASK — серверная. */
function TaskDialog({ open, onOpenChange, onCreated }: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onCreated: (id: string) => void;
}) {
  const projects = useProjects(open);
  const [title, setTitle] = useState("");
  const [projectId, setProjectId] = useState(NONE);
  const [priority, setPriority] = useState("NORMAL");
  const [dueDate, setDueDate] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!title.trim()) { setErr("Укажите название задачи"); return; }
    setBusy(true);
    setErr(null);
    try {
      const body: Record<string, unknown> = { title: title.trim(), status: "NEW", priority };
      if (projectId !== NONE) body.project_id = projectId;
      if (dueDate) body.due_date = dueDate;
      const created = await api<{ id: string }>("/tasks", { method: "POST", body });
      onCreated(created.id);
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось создать задачу");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!busy) onOpenChange(o); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Новая задача</DialogTitle>
          <DialogDescription>
            Задача появится в разделе «Исполнение»; статусы ведёт машина TASK (NEW → IN_PROGRESS → DONE/CANCELLED).
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <Field label="Название" required>
            <Input autoFocus value={title} onChange={(e) => setTitle(e.target.value)}
                   placeholder="Монтаж щитовой на 2 этаже" aria-label="Название задачи" />
          </Field>
          <Field label="Проект" hint="Необязательно">
            <Select value={projectId} onValueChange={setProjectId}>
              <SelectTrigger aria-label="Проект задачи">
                <SelectValue placeholder={projects === null ? "Загрузка…" : "Без проекта"} />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value={NONE}>— Без проекта —</SelectItem>
                {(projects ?? []).map((p) => (
                  <SelectItem key={p.id} value={p.id}>{p.number} · {p.name}</SelectItem>
                ))}
              </SelectContent>
            </Select>
          </Field>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Field label="Приоритет">
              <Select value={priority} onValueChange={setPriority}>
                <SelectTrigger aria-label="Приоритет задачи"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="LOW">Низкий</SelectItem>
                  <SelectItem value="NORMAL">Обычный</SelectItem>
                  <SelectItem value="HIGH">Высокий</SelectItem>
                </SelectContent>
              </Select>
            </Field>
            <Field label="Срок">
              <Input type="date" value={dueDate} onChange={(e) => setDueDate(e.target.value)} aria-label="Срок задачи" />
            </Field>
          </div>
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

/** Клиент (R-06-062: 11 сущностей ТЗ 6.61): POST /clients — те же поля,
 *  что в карточке клиентов каталога (catalog.tsx). Дедуп по ИНН — на бэкенде. */
function ClientDialog({ open, onOpenChange, onCreated }: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onCreated: (id: string) => void;
}) {
  const [draft, setDraft] = useState({ name: "", legal_name: "", inn: "", industry: "", source: "" });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!draft.name.trim()) { setErr("Укажите название клиента"); return; }
    setBusy(true);
    setErr(null);
    try {
      const created = await api<{ id: string }>("/clients", {
        method: "POST",
        body: {
          name: draft.name.trim(),
          legal_name: draft.legal_name.trim() || null,
          inn: draft.inn.trim() || null,
          industry: draft.industry.trim() || null,
          status: "ACTIVE",
          source: draft.source.trim() || null,
        },
      });
      onCreated(created.id);
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось сохранить клиента");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Новый клиент</DialogTitle>
          <DialogDescription>
            Клиент появится в Каталоге → Клиенты; дубликаты по названию/ИНН ловит дедупликация.
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-3">
          <Field label="Название" required>
            <Input value={draft.name} onChange={(e) => setDraft((d) => ({ ...d, name: e.target.value }))}
                   placeholder="Например: ООО Ромашка" autoFocus aria-label="Название клиента" />
          </Field>
          <Field label="Юридическое наименование">
            <Input value={draft.legal_name} onChange={(e) => setDraft((d) => ({ ...d, legal_name: e.target.value }))}
                   placeholder="Полное юр. имя, если отличается" aria-label="Юридическое наименование" />
          </Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="ИНН">
              <Input value={draft.inn} onChange={(e) => setDraft((d) => ({ ...d, inn: e.target.value }))}
                     placeholder="10 или 12 цифр" aria-label="ИНН" />
            </Field>
            <Field label="Отрасль">
              <Input value={draft.industry} onChange={(e) => setDraft((d) => ({ ...d, industry: e.target.value }))}
                     placeholder="Например: Строительство" aria-label="Отрасль" />
            </Field>
          </div>
          <Field label="Источник">
            <Input value={draft.source} onChange={(e) => setDraft((d) => ({ ...d, source: e.target.value }))}
                   placeholder="Откуда клиент: тендер, рекомендация…" aria-label="Источник клиента" />
          </Field>
          <ErrorText message={err} />
          <DialogFooter>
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

export function CreateMenu({ me, onNavigate, onCreateIntent }: {
  me: Me;
  onNavigate: (v: ViewKey) => void;
  /** R-06-062: контекстные сущности без диалога в меню — page.tsx уводит в раздел
   *  и передаёт намерение (ProcurementView сам откроет диалог/подсказку). */
  onCreateIntent?: (kind: "pr" | "po") => void;
}) {
  const { toast } = useToast();
  const [kind, setKind] = useState<CreateKind | null>(null);

  const canLead = can(me.permissions, "lead.create");
  const canRfq = can(me.permissions, "rfq.create");
  const canProject = can(me.permissions, "project.create");
  const canIssue = can(me.permissions, "issue.create");
  const canContract = can(me.permissions, "contract.create");
  const canClient = can(me.permissions, "client.create");
  const canQuote = can(me.permissions, "quote.create");
  const canProcurementCreate = can(me.permissions, "procurement.create");
  const canTask = can(me.permissions, "execution.create");
  // R-06-062: «Документ» в меню — переход к загрузке (upload в разделе Документы);
  // сам multipart-upload контекстен (версии/привязка) — диалог живёт в documents.tsx.
  const canUploadDoc = can(me.permissions, "document.upload");

  // Command Palette / клавиша «n» (R-06-005/051): открытие тех же диалогов создания
  // по событию mc:create. Эффект до условного return — слушатель ставится всегда.
  useEffect(() => {
    const handler = (e: Event) => {
      const k = (e as CustomEvent<CreateKind>).detail;
      setKind((prev) => prev ?? k); // не перебивать уже открытый диалог
    };
    window.addEventListener("mc:create", handler);
    return () => window.removeEventListener("mc:create", handler);
  }, []);

  // Меню показываем тем, у кого есть хоть одно доступное действие (создание или переход)
  if (!canLead && !canRfq && !canProject && !canIssue && !canContract && !canClient
    && !canQuote && !canProcurementCreate && !canTask && !canUploadDoc) return null;

  async function handleCreated(k: CreateKind, id: string, projectId?: string | null) {
    setKind(null);
    toast({ title: "Создано", description: `${KIND_TITLES[k]} — запись добавлена` });
    markOnboardingStep("create");
    // сообщить открытым разделам, что нужно обновить список
    window.dispatchEvent(new CustomEvent("mc:entity-created", { detail: k }));
    if (k === "lead" || k === "rfq" || k === "quote") {
      onNavigate("commercial");
    } else if (k === "project") {
      onNavigate("projects");
      // открыть карточку созданного проекта (через hash #/projects/<id>)
      window.dispatchEvent(new CustomEvent("mc:open-project", { detail: { id } }));
    } else if (k === "contract") {
      onNavigate("projects");
      if (projectId) window.dispatchEvent(new CustomEvent("mc:open-project", { detail: { id: projectId } }));
    } else if (k === "client") {
      // Клиенты живут в Каталоге (вкладка «Клиенты»)
      onNavigate("catalog");
    } else if (k === "task") {
      // Задачи живут в разделе «Исполнение»; переход перемонтирует список
      onNavigate("execution");
    } else {
      onNavigate("control");
    }
  }

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button size="icon" variant="outline" aria-label="Создать" title="Создать" className="shrink-0" data-tour="create">
            <Plus className="h-5 w-5" />
          </Button>
        </DropdownMenuTrigger>
        {/* R-06-062 (ТЗ 6.61): 11 сущностей; длинный список — max-h + overflow-y-auto */}
        <DropdownMenuContent align="start" className="max-h-[80vh] w-56 overflow-y-auto">
          <DropdownMenuLabel>Создать</DropdownMenuLabel>
          <DropdownMenuSeparator />
          {canLead && (
            <DropdownMenuItem onClick={() => setKind("lead")}>
              <UserPlus className="mr-2 h-4 w-4" /> Лид
            </DropdownMenuItem>
          )}
          {canClient && (
            <DropdownMenuItem onClick={() => setKind("client")}>
              <Building2 className="mr-2 h-4 w-4" /> Клиент
            </DropdownMenuItem>
          )}
          {canRfq && (
            <DropdownMenuItem onClick={() => setKind("rfq")}>
              <FileInput className="mr-2 h-4 w-4" /> RFQ
            </DropdownMenuItem>
          )}
          {canQuote && (
            <DropdownMenuItem onClick={() => setKind("quote")}>
              <FileSpreadsheet className="mr-2 h-4 w-4" /> КП (Quote)
            </DropdownMenuItem>
          )}
          {canProject && (
            <DropdownMenuItem onClick={() => setKind("project")}>
              <FolderPlus className="mr-2 h-4 w-4" /> Проект
            </DropdownMenuItem>
          )}
          {canContract && (
            <DropdownMenuItem onClick={() => setKind("contract")}>
              <FileText className="mr-2 h-4 w-4" /> Договор
            </DropdownMenuItem>
          )}
          {canProcurementCreate && (
            <DropdownMenuItem onClick={() => { setKind(null); onCreateIntent?.("pr"); }}>
              <PackageSearch className="mr-2 h-4 w-4" /> Заявка на закупку
            </DropdownMenuItem>
          )}
          {canProcurementCreate && (
            <DropdownMenuItem onClick={() => { setKind(null); onCreateIntent?.("po"); }}
                              title="Заказ создаётся из согласованной заявки («Разместить заказ»)">
              <ShoppingCart className="mr-2 h-4 w-4" /> Заказ поставщику (из заявки)
            </DropdownMenuItem>
          )}
          {canIssue && (
            <DropdownMenuItem onClick={() => setKind("issue")}>
              <ShieldAlert className="mr-2 h-4 w-4" /> Проблема
            </DropdownMenuItem>
          )}
          {canTask && (
            <DropdownMenuItem onClick={() => setKind("task")}>
              <ListChecks className="mr-2 h-4 w-4" /> Задача
            </DropdownMenuItem>
          )}
          {canUploadDoc && (
            <DropdownMenuItem onClick={() => { setKind(null); onNavigate("documents"); }}>
              <Upload className="mr-2 h-4 w-4" /> Документ (загрузка)
            </DropdownMenuItem>
          )}
        </DropdownMenuContent>
      </DropdownMenu>

      {kind === "lead" && (
        <LeadDialog open onOpenChange={(o) => { if (!o) setKind(null); }} onCreated={(id) => handleCreated("lead", id)} />
      )}
      {kind === "rfq" && (
        <RfqDialog open onOpenChange={(o) => { if (!o) setKind(null); }} onCreated={(id) => handleCreated("rfq", id)} />
      )}
      {kind === "project" && (
        <ProjectDialog open onOpenChange={(o) => { if (!o) setKind(null); }} onCreated={(id) => handleCreated("project", id)} />
      )}
      {kind === "issue" && (
        <IssueDialog open onOpenChange={(o) => { if (!o) setKind(null); }} onCreated={(id) => handleCreated("issue", id)} />
      )}
      {kind === "contract" && (
        <ContractDialog open onOpenChange={(o) => { if (!o) setKind(null); }}
          onCreated={(r) => handleCreated("contract", r.id, r.projectId)} />
      )}
      {kind === "client" && (
        <ClientDialog open onOpenChange={(o) => { if (!o) setKind(null); }} onCreated={(id) => handleCreated("client", id)} />
      )}
      {kind === "quote" && (
        <QuoteDialog open onOpenChange={(o) => { if (!o) setKind(null); }} onCreated={(id) => handleCreated("quote", id)} />
      )}
      {kind === "task" && (
        <TaskDialog open onOpenChange={(o) => { if (!o) setKind(null); }} onCreated={(id) => handleCreated("task", id)} />
      )}
    </>
  );
}
