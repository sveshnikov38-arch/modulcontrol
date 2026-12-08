"use client";

/**
 * Каталог и контрагенты. Вкладка «Оборудование» — полноценный CRUD (запрос 14):
 * пользователь ведёт СВОЮ базу оборудования и услуг с ценами закупки — это источник
 * для автоподбора в RFQ и расчёта КП (cost_price). Услуги/работы — позиции с ед. «услуга».
 * Карточки клиента/поставщика (контакты, проекты/заказы, прайс, аналитика) и аналоги
 * оборудования (AI предлагает, человек подтверждает — ТЗ 4.14, 5.16) — задача 22-f.
 */

import { useCallback, useEffect, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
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
import { api, apiList, apiUpload, can, type Me } from "@/lib/mc-api";
import { fmtDate, fmtMoney, fmtNum, fmtPercent, statusLabel } from "@/lib/mc-format";
import { useToast } from "@/hooks/use-toast";
import {
  Boxes, Building2, Check, Eye, FileSpreadsheet, GitCompareArrows, History, Mail, Pencil, Phone, Plus, Search, Trash2, Truck,
} from "lucide-react";
import { severityBadge, toneBadge } from "./dashboard";
import { ConfirmDeleteDialog } from "./commercial";

interface EquipmentRow {
  id: string; name: string; part_number: string | null; model: string | null;
  default_price: number | null; default_currency: string | null; unit: string | null;
  description: string | null; status: string;
  category_id: string | null; manufacturer_id: string | null;
  technical_attributes: Record<string, string>;
}
interface ClientRow {
  id: string; name: string; legal_name: string | null; inn: string | null;
  kpp: string | null; ogrn: string | null; website: string | null;
  industry: string | null; status: string; source: string | null; notes: string | null;
}
interface SupplierRow {
  id: string; name: string; legal_name: string | null; inn: string | null;
  country: string | null; website: string | null; rating: number | null;
  payment_terms: string | null; default_currency: string | null;
  status: string; notes: string | null;
}
interface RefOption { id: string; name: string }

/* --- C-2 (GAP-007/GAP-040): дедупликация контрагентов — кандидаты и предупреждение ---
   Серверная политика: WARN_NOT_BLOCK — предупреждение не блокирует создание,
   слияние карточек не выполняется (открытое решение владельца). */
interface DedupCandidate {
  id: string; name: string; inn: string | null; status: string;
  match_types: string[];
  matched: {
    inn?: string; name?: string; basis?: string;
    contacts?: { field: string; value: string; contact_name: string }[];
  };
}
interface DupCheckResponse {
  candidates: DedupCandidate[];
  policy: string;
  policy_note: string;
  checked_fields: Record<string, boolean>;
}

const MATCH_TYPE_LABELS: Record<string, string> = {
  EXACT_INN: "Совпадение ИНН",
  NAME_MATCH: "Сходство названия",
  CONTACT_MATCH: "Совпадение контакта",
};

function matchTypeLabel(t: string): string {
  return MATCH_TYPE_LABELS[t] ?? t;
}

/** Прозрачное предупреждение: кто совпал, по какому полю и почему это только кандидат. */
function DedupWarningBlock({ candidates }: { candidates: DedupCandidate[] }) {
  if (candidates.length === 0) return null;
  return (
    <div className="rounded-lg border border-amber-200 bg-amber-50 p-3" role="alert">
      <p className="text-sm font-medium text-amber-800">
        Возможные дубли: {candidates.length} совпадени{candidates.length === 1 ? "е" : "я"}
      </p>
      <p className="mt-1 text-xs text-amber-700">
        Создание не блокируется — проверьте карточки: возможно, контрагент уже заведён
        (филиалы и разные компании могут совпадать по названию). Карточки не объединяются автоматически.
      </p>
      <ul className="mt-2 space-y-1.5">
        {candidates.slice(0, 5).map((c) => (
          <li key={c.id} className="text-xs text-amber-900">
            <span className="font-medium">{c.name}</span>
            {c.inn ? <span className="ml-1 font-mono">ИНН {c.inn}</span> : null}
            <span className="ml-1 text-amber-700">
              ({c.match_types.map(matchTypeLabel).join(", ")})
            </span>
            {(c.matched.contacts ?? []).slice(0, 2).map((ct, i) => (
              <span key={i} className="ml-1 text-amber-700">
                {ct.field === "email" ? "email" : "тел."}: {ct.value}
                {ct.contact_name ? ` (${ct.contact_name})` : ""}
              </span>
            ))}
          </li>
        ))}
        {candidates.length > 5 && (
          <li className="text-xs text-amber-700">…и ещё {candidates.length - 5}</li>
        )}
      </ul>
    </div>
  );
}

/** Общая логика дедуп-проверки форм контрагентов (клиент и поставщик). */
function useDupCheck(endpoint: "clients" | "suppliers") {
  const [dup, setDup] = useState<DupCheckResponse | null>(null);
  const [dupBusy, setDupBusy] = useState(false);
  const clear = useCallback(() => { setDup(null); setDupBusy(false); }, []);
  const run = useCallback(async (body: {
    name?: string; inn?: string; email?: string; phone?: string;
  }) => {
    if (!body.name?.trim() && !body.inn?.trim() && !body.email?.trim() && !body.phone?.trim()) {
      setDup(null);
      return;
    }
    setDupBusy(true);
    try {
      const res = await api<DupCheckResponse>(`/${endpoint}/duplicates-check`, {
        method: "POST",
        body: {
          name: body.name?.trim() || null,
          inn: body.inn?.trim() || null,
          email: body.email?.trim() || null,
          phone: body.phone?.trim() || null,
        },
      });
      setDup(res);
    } catch {
      setDup(null); // проверка недоступна — создание работает как раньше
    } finally {
      setDupBusy(false);
    }
  }, []);
  return { dup, dupBusy, run, clear };
}

/* --- Формы ответов бэкенда (app/api/v1/clients.py, suppliers.py, equipment.py) --- */

interface ClientContactRow {
  id: string; name: string; position: string | null; email: string | null; phone: string | null; is_primary: boolean;
}
interface ClientProjectRow { id: string; number: string; name: string; status: string; health: string | null; }
interface ClientQuoteRow { id: string; number: string; title: string | null; status: string; total: number | null; }
interface ClientIssueRow { id: string; number: string; title: string; severity: string; status: string; }
interface ClientAnalytics {
  projects_total: number; projects_completed: number; total_revenue: number; avg_margin_percent: number | null;
}
interface SupplierContactRow { id: string; name: string; email: string | null; phone: string | null; }
interface SupplierOfferRow {
  id: string; equipment_id: string; external_article: string | null; price: number | null;
  currency: string | null; availability: string | null; lead_time_days: number | null;
}
interface SupplierOrderRow {
  id: string; number: string; status: string; total: number | null; expected_delivery_date: string | null;
}
interface SupplierAnalytics {
  orders_total: number; orders_total_amount: number; deliveries_total: number;
  deliveries_with_deviations: number; supplier_quotes_total: number; reliability_note: string;
}

/* --- W2-3 (roadmap C-5): история цен поставщика (ТЗ 9.26, 12.30 — append-only) --- */
interface SupplierPriceHistoryRow {
  id: string; equipment_id: string; equipment_name: string | null;
  price: number; currency: string; recorded_at: string | null;
  source: string; supplier_quote_id: string | null;
}
interface SupplierPriceAverageRow {
  equipment_id: string; currency: string; avg_price: number; points: number;
}
interface SupplierPriceHistoryData {
  supplier_id: string;
  history: SupplierPriceHistoryRow[];
  averages: SupplierPriceAverageRow[];
}
interface AlternativeRow {
  id: string; alternative_equipment_id: string; classification: string;
  compatibility_score: number | null; reason: string | null; approved: boolean;
}
/** Облегчённая строка каталога — для имён аналогов/прайс-предложений по id. */
interface EquipmentLite { id: string; name: string; part_number: string | null; }

/** Классификации аналогов (ТЗ 5.16): AI предлагает, человек подтверждает. */
const CLASSIFICATION_LABELS: Record<string, string> = {
  ORIGINAL: "Оригинал",
  APPROVED_ALTERNATIVE: "Подтверждённый аналог",
  POTENTIAL_ALTERNATIVE: "Потенциальный аналог",
  INCOMPATIBLE: "Несовместимо",
  UNKNOWN: "Неизвестно",
};

function classificationBadge(cls: unknown): string {
  const c = String(cls).toUpperCase();
  if (c === "APPROVED_ALTERNATIVE") return "border-emerald-200 bg-emerald-50 text-emerald-700";
  if (c === "POTENTIAL_ALTERNATIVE") return "border-amber-200 bg-amber-50 text-amber-700";
  if (c === "INCOMPATIBLE") return "border-red-200 bg-red-50 text-red-700";
  return "border-zinc-200 bg-zinc-50 text-zinc-600";
}

const UNIT_OPTIONS = ["шт", "компл", "услуга", "ч", "м", "кг", "л", "упак"];
const STATUS_OPTIONS = ["ACTIVE", "INACTIVE"];

export function CatalogView({ me }: { me: Me }) {
  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Каталог и контрагенты</h1>
        <p className="text-sm text-zinc-500">Ваша база оборудования и услуг с ценами, клиенты, поставщики</p>
      </div>
      <Tabs defaultValue="equipment" className="space-y-4">
        <TabsList className="h-auto w-full flex-wrap justify-start">
          <TabsTrigger value="equipment">Оборудование и услуги</TabsTrigger>
          <TabsTrigger value="clients">Клиенты</TabsTrigger>
          <TabsTrigger value="suppliers">Поставщики</TabsTrigger>
        </TabsList>
        <TabsContent value="equipment"><EquipmentTab me={me} /></TabsContent>
        <TabsContent value="clients"><ClientsTab me={me} /></TabsContent>
        <TabsContent value="suppliers"><SuppliersTab me={me} /></TabsContent>
      </Tabs>
    </div>
  );
}

/* ---------------- Импорт каталога из Excel/CSV с распознаванием полей ---------------- */

interface ImportStaging {
  id: string;
  columns: string[];
  rows_count: number;
  preview: string[][];
  suggested_mapping: Record<string, string | null>;
}
interface ImportResult {
  stats: { valid: number; errors: number; duplicates: number };
  errors: { line: number; error: string }[];
}

const IMPORT_FIELDS: { key: string; label: string; required: boolean }[] = [
  { key: "name", label: "Наименование", required: true },
  { key: "article", label: "Артикул", required: false },
  { key: "model", label: "Модель", required: false },
  { key: "unit", label: "Единица измерения", required: false },
  { key: "price", label: "Цена закупки", required: false },
  { key: "description", label: "Описание", required: false },
];

export function ImportEquipmentDialog({ open, onOpenChange, onImported }: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  onImported: () => void | Promise<void>;
}) {
  const { toast } = useToast();
  const [staging, setStaging] = useState<ImportStaging | null>(null);
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [result, setResult] = useState<ImportResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [fileName, setFileName] = useState("");

  const reset = () => {
    setStaging(null);
    setMapping({});
    setResult(null);
    setErr(null);
    setFileName("");
  };

  const handleFile = async (file: File) => {
    setBusy(true);
    setErr(null);
    setResult(null);
    try {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("import_type", "EQUIPMENT");
      const res = await apiUpload<ImportStaging>("/imports?import_type=EQUIPMENT", fd);
      setStaging(res);
      setFileName(file.name);
      // Автоподстановка распознанных колонок
      const auto: Record<string, string> = {};
      for (const [k, v] of Object.entries(res.suggested_mapping ?? {})) {
        if (v) auto[k] = v;
      }
      setMapping(auto);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Не удалось разобрать файл");
    } finally {
      setBusy(false);
    }
  };

  const confirm = async () => {
    if (!staging) return;
    if (!mapping.name) {
      setErr("Укажите колонку с наименованием — обязательное поле");
      return;
    }
    setBusy(true);
    setErr(null);
    try {
      const res = await api<ImportResult>(`/imports/${staging.id}/confirm`, {
        method: "POST",
        body: { mapping },
      });
      setResult(res);
      if (res.stats.valid > 0) {
        toast({ title: "Импорт завершён", description: `Добавлено позиций: ${res.stats.valid}` });
        await onImported();
      }
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Ошибка импорта");
    } finally {
      setBusy(false);
    }
  };

  const colValue = (row: string[], col: string | undefined) => {
    if (!col) return "";
    const i = staging?.columns.indexOf(col) ?? -1;
    return i >= 0 ? row[i] ?? "" : "";
  };

  return (
    <Dialog open={open} onOpenChange={(v) => { if (!v) reset(); onOpenChange(v); }}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Импорт каталога из Excel/CSV</DialogTitle>
          <DialogDescription>
            Загрузите файл — система сама распознает колонки (наименование, артикул, цена…).
            Затем проверьте соответствие полей и импортируйте.
          </DialogDescription>
        </DialogHeader>

        {!staging ? (
          <div className="space-y-3">
            <label
              className="flex cursor-pointer flex-col items-center gap-2 rounded-lg border border-dashed p-8 text-center hover:bg-zinc-50"
            >
              <FileSpreadsheet className="h-8 w-8 text-zinc-400" />
              <span className="text-sm font-medium">
                {busy ? "Разбираем файл…" : "Выберите файл .xlsx или .csv"}
              </span>
              <span className="text-xs text-zinc-500">
                Первая строка — заголовки колонок. До 2000 строк.
              </span>
              <input
                type="file"
                accept=".xlsx,.xls,.csv"
                className="sr-only"
                disabled={busy}
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) void handleFile(f);
                  e.target.value = "";
                }}
              />
            </label>
            {fileName && <p className="text-center text-xs text-zinc-500">Файл: {fileName}</p>}
            {err && <div className="rounded-lg border border-red-200 bg-red-50 p-3 text-xs text-red-700">{err}</div>}
          </div>
        ) : result ? (
          <div className="space-y-3">
            <div className="grid grid-cols-3 gap-2 text-center">
              <div className="rounded-lg bg-emerald-50 p-3">
                <div className="text-2xl font-bold text-emerald-700">{result.stats.valid}</div>
                <div className="text-xs text-emerald-600">добавлено</div>
              </div>
              <div className="rounded-lg bg-amber-50 p-3">
                <div className="text-2xl font-bold text-amber-700">{result.stats.duplicates}</div>
                <div className="text-xs text-amber-600">дубликаты пропущены</div>
              </div>
              <div className="rounded-lg bg-red-50 p-3">
                <div className="text-2xl font-bold text-red-700">{result.stats.errors}</div>
                <div className="text-xs text-red-600">ошибки</div>
              </div>
            </div>
            {result.errors.length > 0 && (
              <div className="max-h-40 space-y-1 overflow-y-auto rounded-lg border p-3 text-xs text-red-700">
                {result.errors.slice(0, 10).map((e, i) => (
                  <div key={i}>Строка {e.line}: {e.error}</div>
                ))}
              </div>
            )}
            <DialogFooter>
              <Button onClick={() => { reset(); onOpenChange(false); }}>Готово</Button>
            </DialogFooter>
          </div>
        ) : (
          <div className="space-y-4">
            <div className="flex items-center justify-between text-sm">
              <span className="font-medium">Файл: {staging.columns.join(", ")}</span>
              <Badge variant="secondary">строк: {staging.rows_count}</Badge>
            </div>

            {/* Соответствие полей */}
            <div className="grid gap-3 sm:grid-cols-2">
              {IMPORT_FIELDS.map((f) => (
                <div key={f.key} className="space-y-1">
                  <Label>
                    {f.label}{f.required && <span className="text-red-500"> *</span>}
                  </Label>
                  <Select
                    value={mapping[f.key] ?? "__none"}
                    onValueChange={(v) => setMapping((m) => ({ ...m, [f.key]: v === "__none" ? "" : v }))}
                  >
                    <SelectTrigger aria-label={f.label}><SelectValue /></SelectTrigger>
                    <SelectContent>
                      <SelectItem value="__none">— не импортировать —</SelectItem>
                      {staging.columns.filter((c) => c.trim()).map((c) => (
                        <SelectItem key={c} value={c}>{c}</SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  {mapping[f.key] && (
                    <p className="text-xs text-zinc-400">
                      распознано: «{colValue(staging.preview[0] ?? [], mapping[f.key]) || "—"}»
                    </p>
                  )}
                </div>
              ))}
            </div>

            {/* Предпросмотр первых строк */}
            <div className="max-h-48 overflow-auto rounded-lg border">
              <Table>
                <TableHeader>
                  <TableRow>
                    {staging.columns.map((c, i) => (
                      <TableHead key={i} className="whitespace-nowrap">{c || `Колонка ${i + 1}`}</TableHead>
                    ))}
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {staging.preview.map((row, ri) => (
                    <TableRow key={ri}>
                      {staging.columns.map((_, ci) => (
                        <TableCell key={ci} className="whitespace-nowrap text-xs">{row[ci] ?? ""}</TableCell>
                      ))}
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>

            {err && <div className="rounded-lg border border-red-200 bg-red-50 p-3 text-xs text-red-700">{err}</div>}

            <DialogFooter>
              <Button variant="outline" onClick={reset} disabled={busy}>Другой файл</Button>
              <Button onClick={confirm} disabled={busy || !mapping.name}>
                {busy ? "Импортируем…" : `Импортировать (${staging.rows_count} строк)`}
              </Button>
            </DialogFooter>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

interface EquipmentDraft {
  name: string; part_number: string; model: string; unit: string;
  default_price: string; status: string; description: string;
  category_id: string; manufacturer_id: string;
}

const EMPTY_DRAFT: EquipmentDraft = {
  name: "", part_number: "", model: "", unit: "шт",
  default_price: "", status: "ACTIVE", description: "",
  category_id: "__none", manufacturer_id: "__none",
};

function EquipmentTab({ me }: { me: Me }) {
  const { toast } = useToast();
  const [rows, setRows] = useState<EquipmentRow[] | null>(null);
  const [manufacturers, setManufacturers] = useState<RefOption[]>([]);
  const [categories, setCategories] = useState<RefOption[]>([]);
  const [q, setQ] = useState("");
  const [dialogOpen, setDialogOpen] = useState(false);
  const [editing, setEditing] = useState<EquipmentRow | null>(null);
  const [draft, setDraft] = useState<EquipmentDraft>(EMPTY_DRAFT);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [importOpen, setImportOpen] = useState(false);
  const [altsFor, setAltsFor] = useState<EquipmentRow | null>(null);

  const canCreate = can(me.permissions, "equipment.create");
  const canUpdate = can(me.permissions, "equipment.update");

  const load = useCallback(async (term = "") => {
    try {
      if (term.trim()) {
        const res = await api<EquipmentRow[]>(`/equipment/search?q=${encodeURIComponent(term.trim())}&limit=20`);
        setRows(res);
      } else {
        const res = await apiList<EquipmentRow>("/equipment?page_size=100");
        setRows(res.rows);
      }
    } catch {
      setRows([]);
    }
  }, []);

  useEffect(() => {
    load();
    apiList<RefOption>("/manufacturers?page_size=100").then((r) => setManufacturers(r.rows)).catch(() => {});
    apiList<RefOption>("/equipment-categories?page_size=100").then((r) => setCategories(r.rows)).catch(() => {});
  }, [load]);

  /** Отложенный поиск: запрашиваем не на каждый символ. */
  useEffect(() => {
    const t = setTimeout(() => { if (q.trim()) load(q); }, 350);
    return () => clearTimeout(t);
  }, [q, load]);

  function openCreate(prefill?: string) {
    setEditing(null);
    setDraft({ ...EMPTY_DRAFT, name: prefill ?? "" });
    setErr(null);
    setDialogOpen(true);
  }

  function openEdit(e: EquipmentRow) {
    setEditing(e);
    setDraft({
      name: e.name, part_number: e.part_number ?? "", model: e.model ?? "",
      unit: e.unit || "шт", default_price: e.default_price != null ? String(e.default_price) : "",
      status: e.status || "ACTIVE", description: e.description ?? "",
      category_id: e.category_id ?? "__none", manufacturer_id: e.manufacturer_id ?? "__none",
    });
    setErr(null);
    setDialogOpen(true);
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!draft.name.trim()) { setErr("Укажите наименование"); return; }
    const price = draft.default_price.trim().replace(/\s/g, "").replace(",", ".");
    const priceNum = price ? Number(price) : NaN;
    if (!Number.isFinite(priceNum)) { setErr("Укажите цену закупки числом"); return; }
    setBusy(true);
    setErr(null);
    try {
      const body: Record<string, unknown> = {
        name: draft.name.trim(),
        part_number: draft.part_number.trim() || null,
        model: draft.model.trim() || null,
        unit: draft.unit,
        default_price: priceNum,
        default_currency: "RUB",
        status: draft.status,
        description: draft.description.trim() || null,
      };
      if (draft.category_id !== "__none") body.category_id = draft.category_id;
      if (draft.manufacturer_id !== "__none") body.manufacturer_id = draft.manufacturer_id;
      if (editing) {
        await api(`/equipment/${editing.id}`, { method: "PATCH", body });
        toast({ title: "Позиция обновлена", description: draft.name.trim() });
      } else {
        await api("/equipment", { method: "POST", body });
        toast({ title: "Позиция добавлена в каталог", description: `${draft.name.trim()} — теперь доступна автоподбору в RFQ` });
      }
      setDialogOpen(false);
      await load(q);
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось сохранить позицию");
    } finally {
      setBusy(false);
    }
  }

  async function remove(e: EquipmentRow) {
    try {
      await api(`/equipment/${e.id}`, { method: "DELETE" });
      toast({ title: "Позиция удалена", description: e.name });
      await load(q);
    } catch (e2) {
      toast({ title: "Удаление не удалось", description: e2 instanceof Error ? e2.message : "Ошибка", variant: "destructive" });
    }
  }

  const refName = (list: RefOption[], id: string | null) => list.find((x) => x.id === id)?.name ?? null;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative max-w-md flex-1">
          <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-zinc-400" />
          {/* R-02-014: серверный поиск /equipment/search — артикул/название/модель/производитель
              (в т.ч. естественная строка «контроллер Siemens» — слово производителя сработает).
              Параметрический подбор по характеристикам — отдельно, в подборе требований RFQ. */}
          <Input className="pl-9" placeholder="Поиск: название, артикул, модель, производитель…" value={q}
                 onChange={(e) => setQ(e.target.value)}
                 aria-label="Поиск оборудования" />
        </div>
        {canCreate && (
          <Button variant="outline" onClick={() => setImportOpen(true)}>
            <FileSpreadsheet className="mr-2 h-4 w-4" /> Импорт из Excel/CSV
          </Button>
        )}
        {canCreate && (
          <Button onClick={() => openCreate()}>
            <Plus className="mr-2 h-4 w-4" /> Добавить позицию
          </Button>
        )}
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base"><Boxes className="h-4 w-4" /> Оборудование и услуги</CardTitle>
          <CardDescription>
            Ваша база позиций с ценами закупки — источник автоподбора в RFQ и расчёта КП. Услуги и работы добавляйте как позиции с единицей «услуга».
          </CardDescription>
        </CardHeader>
        <CardContent className="p-0">
          {!rows ? <Skeleton className="m-4 h-64" /> : rows.length === 0 ? (
            <div className="flex flex-col items-center gap-3 p-10 text-center">
              <Boxes className="h-10 w-10 text-zinc-300" />
              <div>
                <p className="font-medium">{q.trim() ? "Ничего не найдено" : "Каталог пуст"}</p>
                <p className="mt-1 max-w-md text-sm text-zinc-500">
                  {q.trim()
                    ? "Измените поисковый запрос или очистите его, чтобы увидеть все позиции."
                    : "Добавьте оборудование и услуги с ценами закупки — после этого автоподбор в RFQ начнёт находить кандидатов, а КП будет считаться автоматически."}
                </p>
              </div>
              {canCreate && !q.trim() && (
                <div className="flex flex-wrap justify-center gap-2">
                  <Button onClick={() => openCreate()}>
                    <Plus className="mr-2 h-4 w-4" /> Добавить первую позицию
                  </Button>
                  <Button variant="outline" onClick={() => setImportOpen(true)}>
                    <FileSpreadsheet className="mr-2 h-4 w-4" /> Импортировать из Excel/CSV
                  </Button>
                </div>
              )}
            </div>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Наименование</TableHead>
                  <TableHead>Артикул / модель</TableHead>
                  <TableHead>Ед.</TableHead>
                  <TableHead className="text-right">Цена закупки</TableHead>
                  <TableHead>Статус</TableHead>
                  <TableHead className="w-24 text-right">Действия</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((e) => (
                  <TableRow key={e.id}>
                    <TableCell>
                      <div className="font-medium">{e.name}</div>
                      {(refName(categories, e.category_id) || refName(manufacturers, e.manufacturer_id)) && (
                        <div className="text-xs text-zinc-500">
                          {[refName(manufacturers, e.manufacturer_id), refName(categories, e.category_id)].filter(Boolean).join(" · ")}
                        </div>
                      )}
                    </TableCell>
                    <TableCell className="font-mono text-xs">{[e.part_number, e.model].filter(Boolean).join(" / ") || "—"}</TableCell>
                    <TableCell className="text-zinc-500">{e.unit || "—"}</TableCell>
                    <TableCell className="text-right">{fmtMoney(e.default_price)}</TableCell>
                    <TableCell><Badge variant="outline" className={toneBadge(e.status)}>{statusLabel(e.status)}</Badge></TableCell>
                    <TableCell className="text-right">
                      <div className="flex items-center justify-end gap-0.5">
                        <Button size="icon" variant="ghost" className="h-8 w-8" title="Аналоги"
                                aria-label={`Аналоги: ${e.name}`} onClick={() => setAltsFor(e)}>
                          <GitCompareArrows className="h-3.5 w-3.5" />
                        </Button>
                        {canUpdate && (
                          <>
                            <Button size="icon" variant="ghost" className="h-8 w-8" title="Редактировать" aria-label={`Редактировать ${e.name}`} onClick={() => openEdit(e)}>
                              <Pencil className="h-3.5 w-3.5" />
                            </Button>
                            <ConfirmDeleteDialog
                              trigger={
                                <Button size="icon" variant="ghost" className="h-8 w-8 text-red-600 hover:bg-red-50" title="Удалить" aria-label={`Удалить ${e.name}`}>
                                  <Trash2 className="h-3.5 w-3.5" />
                                </Button>
                              }
                              title="Удалить позицию каталога?"
                              description={`«${e.name}» будет удалена из каталога. Уже привязанные к требованиям ссылки сохранятся, но позиция перестанет находиться автоподбором.`}
                              confirmLabel="Удалить позицию"
                              onConfirm={() => remove(e)}
                            />
                          </>
                        )}
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>

      <Dialog open={dialogOpen} onOpenChange={(o) => { if (!busy) setDialogOpen(o); }}>
        <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>{editing ? "Редактирование позиции" : "Новая позиция каталога"}</DialogTitle>
            <DialogDescription>
              Оборудование или услуга с ценой закупки. Позиции используются автоподбором в RFQ и считаются себестоимостью в КП.
            </DialogDescription>
          </DialogHeader>
          <form onSubmit={submit} className="space-y-4">
            <div className="space-y-1.5">
              <Label className="text-sm">Наименование <span className="text-red-500">*</span></Label>
              <Input autoFocus value={draft.name} onChange={(e) => setDraft((d) => ({ ...d, name: e.target.value }))}
                     placeholder="Например: Насос консольный 15 кВт или Монтаж щита (услуга)" />
            </div>
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div className="space-y-1.5">
                <Label className="text-sm">Артикул</Label>
                <Input value={draft.part_number} onChange={(e) => setDraft((d) => ({ ...d, part_number: e.target.value }))}
                       placeholder="Если есть" />
              </div>
              <div className="space-y-1.5">
                <Label className="text-sm">Модель</Label>
                <Input value={draft.model} onChange={(e) => setDraft((d) => ({ ...d, model: e.target.value }))} />
              </div>
            </div>
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
              <div className="space-y-1.5">
                <Label className="text-sm">Единица</Label>
                <Select value={draft.unit} onValueChange={(v) => setDraft((d) => ({ ...d, unit: v }))}>
                  <SelectTrigger aria-label="Единица"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    {UNIT_OPTIONS.map((u) => <SelectItem key={u} value={u}>{u}</SelectItem>)}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1.5 sm:col-span-2">
                <Label className="text-sm">Цена закупки, ₽ <span className="text-red-500">*</span></Label>
                <Input type="number" min="0" step="any" value={draft.default_price}
                       onChange={(e) => setDraft((d) => ({ ...d, default_price: e.target.value }))} placeholder="0" />
              </div>
            </div>
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div className="space-y-1.5">
                <Label className="text-sm">Статус</Label>
                <Select value={draft.status} onValueChange={(v) => setDraft((d) => ({ ...d, status: v }))}>
                  <SelectTrigger aria-label="Статус"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    {STATUS_OPTIONS.map((s) => <SelectItem key={s} value={s}>{statusLabel(s)}</SelectItem>)}
                  </SelectContent>
                </Select>
              </div>
              {categories.length > 0 && (
                <div className="space-y-1.5">
                  <Label className="text-sm">Категория</Label>
                  <Select value={draft.category_id} onValueChange={(v) => setDraft((d) => ({ ...d, category_id: v }))}>
                    <SelectTrigger aria-label="Категория"><SelectValue /></SelectTrigger>
                    <SelectContent>
                      <SelectItem value="__none">— Не указана —</SelectItem>
                      {categories.map((c) => <SelectItem key={c.id} value={c.id}>{c.name}</SelectItem>)}
                    </SelectContent>
                  </Select>
                </div>
              )}
              {manufacturers.length > 0 && (
                <div className="space-y-1.5">
                  <Label className="text-sm">Производитель</Label>
                  <Select value={draft.manufacturer_id} onValueChange={(v) => setDraft((d) => ({ ...d, manufacturer_id: v }))}>
                    <SelectTrigger aria-label="Производитель"><SelectValue /></SelectTrigger>
                    <SelectContent>
                      <SelectItem value="__none">— Не указан —</SelectItem>
                      {manufacturers.map((m) => <SelectItem key={m.id} value={m.id}>{m.name}</SelectItem>)}
                    </SelectContent>
                  </Select>
                </div>
              )}
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">Описание</Label>
              <Textarea rows={2} value={draft.description} onChange={(e) => setDraft((d) => ({ ...d, description: e.target.value }))}
                        placeholder="Характеристики, примечания…" />
            </div>
            {err && <p className="text-sm font-medium text-red-600" role="alert">{err}</p>}
            <DialogFooter className="gap-2">
              <Button type="button" variant="outline" onClick={() => setDialogOpen(false)} disabled={busy}>Отмена</Button>
              <Button type="submit" disabled={busy}>{editing ? "Сохранить" : "Добавить"}</Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      <ImportEquipmentDialog
        open={importOpen}
        onOpenChange={setImportOpen}
        onImported={async () => { await load(q); }}
      />

      {altsFor && (
        <EquipmentAlternativesDialog equipment={altsFor} me={me} onClose={() => setAltsFor(null)} />
      )}
    </div>
  );
}

/* ---------------- Аналоги оборудования (ТЗ 5.16, 4.14) ---------------- */

function EquipmentAlternativesDialog({ equipment, me, onClose }: {
  equipment: EquipmentRow;
  me: Me;
  onClose: () => void;
}) {
  const { toast } = useToast();
  const [alts, setAlts] = useState<AlternativeRow[] | null>(null);
  const [eqList, setEqList] = useState<EquipmentLite[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [approvingId, setApprovingId] = useState<string | null>(null);
  const [altId, setAltId] = useState("__none");
  const [classification, setClassification] = useState("POTENTIAL_ALTERNATIVE");
  const [score, setScore] = useState("");
  const [reason, setReason] = useState("");
  const [err, setErr] = useState<string | null>(null);

  // Подтверждение аналога — только человек с правом approve (ТЗ 4.14: AI не может POTENTIAL → APPROVED)
  const canApprove = can(me.permissions, "equipment.approve_alternative");
  const canAdd = can(me.permissions, "equipment.create");

  const eqName = (id: string) => eqList?.find((x) => x.id === id)?.name ?? null;

  const loadAlts = useCallback(async (id: string) => {
    try {
      setAlts(await api<AlternativeRow[]>(`/equipment/${id}/alternatives`));
    } catch {
      setAlts([]);
    }
  }, []);

  // Диалог монтируется только на открытую позицию: загружаем аналоги и каталог (для имён/выбора аналога)
  useEffect(() => {
    void loadAlts(equipment.id);
    apiList<EquipmentLite>("/equipment?page_size=100").then((r) => setEqList(r.rows)).catch(() => setEqList([]));
  }, [equipment.id, loadAlts]);

  async function approve(a: AlternativeRow) {
    setApprovingId(a.id);
    try {
      await api(`/equipment-alternatives/${a.id}/approve`, { method: "POST" });
      toast({
        title: "Аналог подтверждён",
        description: `${eqName(a.alternative_equipment_id) ?? "Позиция"} — теперь учитывается автоподбором как аналог «${equipment.name}»`,
      });
      await loadAlts(equipment.id);
    } catch (e2) {
      toast({
        title: "Не удалось подтвердить аналог",
        description: e2 instanceof Error ? e2.message : "Ошибка",
        variant: "destructive",
      });
    } finally {
      setApprovingId(null);
    }
  }

  async function submitAlt(e: React.FormEvent) {
    e.preventDefault();
    if (altId === "__none") { setErr("Выберите позицию-аналог из каталога"); return; }
    if (altId === equipment.id) { setErr("Аналог не может совпадать с исходной позицией"); return; }
    let scoreVal: number | null = null;
    if (score.trim()) {
      const n = Number(score.trim().replace(",", "."));
      if (!Number.isFinite(n) || n < 0 || n > 100) { setErr("Совпадение укажите числом от 0 до 100 (проценты)"); return; }
      scoreVal = Math.round(n * 100) / 10000; // в БД хранится доля 0..1 (92% → 0.92)
    }
    setBusy(true);
    setErr(null);
    try {
      await api(`/equipment/${equipment.id}/alternatives`, {
        method: "POST",
        body: {
          alternative_equipment_id: altId,
          classification,
          compatibility_score: scoreVal,
          reason: reason.trim() || null,
        },
      });
      toast({
        title: "Аналог добавлен",
        description: classification === "APPROVED_ALTERNATIVE"
          ? "Добавлен сразу как подтверждённый аналог"
          : "Добавлен как потенциальный — подтвердите его после проверки",
      });
      await loadAlts(equipment.id);
      setAltId("__none");
      setClassification("POTENTIAL_ALTERNATIVE");
      setScore("");
      setReason("");
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось добавить аналог");
    } finally {
      setBusy(false);
    }
  }

  const classOptions = [
    { value: "POTENTIAL_ALTERNATIVE", label: "Потенциальный аналог" },
    { value: "INCOMPATIBLE", label: "Несовместимо" },
    { value: "UNKNOWN", label: "Неизвестно" },
    ...(canApprove ? [{ value: "APPROVED_ALTERNATIVE", label: "Подтверждённый (сразу)" }] : []),
  ];

  return (
    <Dialog open onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <GitCompareArrows className="h-4 w-4" /> Аналоги: {equipment.name}
          </DialogTitle>
          <DialogDescription>
            Аналоги подсказывает AI, но подтверждает человек. Подтверждённые аналоги учитываются автоподбором
            в RFQ, когда исходной позиции не хватает.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4">
          <div className="max-h-72 overflow-y-auto rounded-lg border">
            {!alts ? (
              <Skeleton className="h-32 w-full rounded-none" />
            ) : alts.length === 0 ? (
              <p className="p-6 text-center text-sm text-zinc-500">
                Аналогов пока нет — добавьте первый ниже или дождитесь предложений AI.
              </p>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Аналог</TableHead>
                    <TableHead>Классификация</TableHead>
                    <TableHead className="text-right">Совпадение</TableHead>
                    <TableHead className="w-32 text-right">Статус</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {alts.map((a) => (
                    <TableRow key={a.id}>
                      <TableCell>
                        <div className="font-medium">{eqName(a.alternative_equipment_id) ?? "Позиция каталога"}</div>
                        {a.reason && <div className="mt-0.5 text-xs text-zinc-500">{a.reason}</div>}
                      </TableCell>
                      <TableCell>
                        <Badge variant="outline" className={classificationBadge(a.classification)}>
                          {CLASSIFICATION_LABELS[a.classification] ?? a.classification}
                        </Badge>
                      </TableCell>
                      <TableCell className="text-right">
                        {a.compatibility_score != null ? fmtPercent(Number(a.compatibility_score) * 100, 0) : "—"}
                      </TableCell>
                      <TableCell className="text-right">
                        {a.approved ? (
                          <Badge variant="outline" className="border-emerald-200 bg-emerald-50 text-emerald-700">Подтверждён</Badge>
                        ) : canApprove ? (
                          <Button
                            size="sm" variant="outline" className="h-8"
                            disabled={approvingId === a.id}
                            onClick={() => void approve(a)}
                            aria-label={`Подтвердить аналог ${eqName(a.alternative_equipment_id) ?? ""}`}
                          >
                            <Check className="mr-1 h-3.5 w-3.5" />
                            {approvingId === a.id ? "Подтверждаем…" : "Подтвердить"}
                          </Button>
                        ) : (
                          <span className="text-xs text-zinc-400">Ждёт подтверждения</span>
                        )}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </div>

          {canAdd && (
            <form onSubmit={submitAlt} className="space-y-3 rounded-lg border p-4">
              <div className="text-sm font-medium">Добавить аналог</div>
              <div className="grid gap-3 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <Label className="text-sm">Позиция-аналог <span className="text-red-500">*</span></Label>
                  <Select value={altId} onValueChange={setAltId}>
                    <SelectTrigger aria-label="Позиция-аналог"><SelectValue /></SelectTrigger>
                    <SelectContent className="max-h-64">
                      <SelectItem value="__none">— Выберите из каталога —</SelectItem>
                      {(eqList ?? []).filter((x) => x.id !== equipment.id).map((x) => (
                        <SelectItem key={x.id} value={x.id}>{x.name}</SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-1.5">
                  <Label className="text-sm">Классификация</Label>
                  <Select value={classification} onValueChange={setClassification}>
                    <SelectTrigger aria-label="Классификация аналога"><SelectValue /></SelectTrigger>
                    <SelectContent>
                      {classOptions.map((o) => <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>)}
                    </SelectContent>
                  </Select>
                </div>
              </div>
              <div className="grid gap-3 sm:grid-cols-3">
                <div className="space-y-1.5">
                  <Label className="text-sm">Совпадение, %</Label>
                  <Input type="number" min="0" max="100" step="any" value={score} placeholder="напр. 90"
                         aria-label="Совпадение, процент"
                         onChange={(e) => setScore(e.target.value)} />
                </div>
                <div className="space-y-1.5 sm:col-span-2">
                  <Label className="text-sm">Основание</Label>
                  <Input value={reason} placeholder="Почему подходит: мощность, протоколы, габариты…"
                         aria-label="Основание"
                         onChange={(e) => setReason(e.target.value)} />
                </div>
              </div>
              {err && <p className="text-sm font-medium text-red-600" role="alert">{err}</p>}
              <div className="flex justify-end">
                <Button type="submit" disabled={busy}>{busy ? "Добавляем…" : "Добавить аналог"}</Button>
              </div>
            </form>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}

/* ---------------- Клиенты ---------------- */

function ClientsTab({ me }: { me: Me }) {
  const [rows, setRows] = useState<ClientRow[] | null>(null);
  const [active, setActive] = useState<ClientRow | null>(null);
  const [q, setQ] = useState("");
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<ClientRow | null>(null);

  const canCreate = can(me.permissions, "client.create");

  const load = useCallback(async (term = "") => {
    try {
      const suffix = term.trim() ? `&q=${encodeURIComponent(term.trim())}` : "";
      const res = await apiList<ClientRow>(`/clients?page_size=50${suffix}`);
      setRows(res.rows);
    } catch {
      setRows([]);
    }
  }, []);

  /** Начальная загрузка и отложенный поиск: серверный фильтр q (name/legal_name/inn). */
  useEffect(() => {
    const t = setTimeout(() => { void load(q); }, q ? 350 : 0);
    return () => clearTimeout(t);
  }, [q, load]);

  if (!rows) return <Skeleton className="h-64" />;
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base"><Building2 className="h-4 w-4" /> Клиенты</CardTitle>
        <CardDescription>
          Нажмите на строку, чтобы открыть карточку: контакты, проекты, КП, проблемы и аналитика (Client Intelligence)
        </CardDescription>
      </CardHeader>
      <CardContent className="p-0">
        <div className="flex flex-wrap items-center gap-2 p-4">
          <div className="relative max-w-md flex-1">
            <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-zinc-400" />
            <Input className="pl-9" placeholder="Поиск по названию, юр. имени, ИНН…" value={q}
                   aria-label="Поиск клиентов"
                   onChange={(e) => setQ(e.target.value)} />
          </div>
          {canCreate && (
            <Button onClick={() => { setEditing(null); setFormOpen(true); }}>
              <Plus className="mr-2 h-4 w-4" /> Добавить клиента
            </Button>
          )}
        </div>
        {rows.length === 0 ? (
          <div className="flex flex-col items-center gap-2 p-10 text-center">
            <Building2 className="h-10 w-10 text-zinc-300" />
            <p className="font-medium">{q.trim() ? "Ничего не найдено" : "Клиентов пока нет"}</p>
            <p className="max-w-md text-sm text-zinc-500">
              {q.trim()
                ? "Измените поисковый запрос или очистите его."
                : "Клиенты появляются из лидов (конверсия при WIN) или создаются вручную."}
            </p>
            {canCreate && !q.trim() && (
              <Button onClick={() => { setEditing(null); setFormOpen(true); }}>
                <Plus className="mr-2 h-4 w-4" /> Добавить первого клиента
              </Button>
            )}
          </div>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Название</TableHead>
                <TableHead>ИНН</TableHead>
                <TableHead>Отрасль</TableHead>
                <TableHead>Статус</TableHead>
                <TableHead className="w-16 text-right">Карточка</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((c) => (
                <TableRow key={c.id} className="cursor-pointer" onClick={() => setActive(c)}>
                  <TableCell className="font-medium">{c.name}</TableCell>
                  <TableCell className="font-mono text-xs">{c.inn}</TableCell>
                  <TableCell>{c.industry}</TableCell>
                  <TableCell><Badge variant="outline" className={toneBadge(c.status)}>{statusLabel(c.status)}</Badge></TableCell>
                  <TableCell className="text-right">
                    <Button size="icon" variant="ghost" className="h-8 w-8" title="Открыть карточку"
                            aria-label={`Карточка клиента ${c.name}`}
                            onClick={(ev) => { ev.stopPropagation(); setActive(c); }}>
                      <Eye className="h-3.5 w-3.5" />
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </CardContent>
      {active && (
        <ClientCardDialog client={active} me={me}
                          onClose={() => setActive(null)}
                          onEdited={(updated) => { setActive(updated); void load(q); }} />
      )}
      {formOpen && (
        <ClientFormDialog me={me} client={editing} onClose={() => setFormOpen(false)} onSaved={() => { setFormOpen(false); void load(q); }} />
      )}
    </Card>
  );
}

/* ---------------- C-2 (GAP-040): форма создания/редактирования клиента ---------------- */

interface ClientDraft {
  name: string; legal_name: string; inn: string; kpp: string; ogrn: string;
  website: string; industry: string; status: string; source: string; notes: string;
}

const EMPTY_CLIENT_DRAFT: ClientDraft = {
  name: "", legal_name: "", inn: "", kpp: "", ogrn: "",
  website: "", industry: "", status: "ACTIVE", source: "", notes: "",
};

function ClientFormDialog({ me, client, onClose, onSaved }: {
  me: Me;
  client: ClientRow | null;          // null — создание, иначе редактирование
  onClose: () => void;
  onSaved: () => void | Promise<void>;
}) {
  const { toast } = useToast();
  const [draft, setDraft] = useState<ClientDraft>(client ? {
    name: client.name, legal_name: client.legal_name ?? "", inn: client.inn ?? "",
    kpp: client.kpp ?? "", ogrn: client.ogrn ?? "", website: client.website ?? "",
    industry: client.industry ?? "", status: client.status || "ACTIVE",
    source: client.source ?? "", notes: client.notes ?? "",
  } : EMPTY_CLIENT_DRAFT);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const { dup, dupBusy, run: runDup } = useDupCheck("clients");
  const editing = client !== null;

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!draft.name.trim()) { setErr("Укажите название клиента"); return; }
    setBusy(true);
    setErr(null);
    try {
      const body: Record<string, unknown> = {
        name: draft.name.trim(),
        legal_name: draft.legal_name.trim() || null,
        inn: draft.inn.trim() || null,
        kpp: draft.kpp.trim() || null,
        ogrn: draft.ogrn.trim() || null,
        website: draft.website.trim() || null,
        industry: draft.industry.trim() || null,
        status: draft.status,
        source: draft.source.trim() || null,
        notes: draft.notes.trim() || null,
      };
      if (editing) {
        await api(`/clients/${client.id}`, { method: "PATCH", body });
        toast({ title: "Клиент обновлён", description: draft.name.trim() });
      } else {
        await api("/clients", { method: "POST", body });
        toast({ title: "Клиент создан", description: draft.name.trim() });
      }
      await onSaved();
      onClose();
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось сохранить клиента");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>{editing ? "Редактирование клиента" : "Новый клиент"}</DialogTitle>
          <DialogDescription>
            Реквизиты карточки клиента. Контакты, проекты и КП доступны в карточке клиента.
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div className="space-y-1.5 sm:col-span-2">
              <Label className="text-sm">Название <span className="text-red-500">*</span></Label>
              <Input autoFocus value={draft.name} aria-label="Название клиента"
                     onChange={(e) => setDraft((d) => ({ ...d, name: e.target.value }))}
                     placeholder="Например: ООО Ромашка" />
            </div>
            <div className="space-y-1.5 sm:col-span-2">
              <Label className="text-sm">Юридическое наименование</Label>
              <Input value={draft.legal_name} aria-label="Юридическое наименование"
                     onChange={(e) => setDraft((d) => ({ ...d, legal_name: e.target.value }))}
                     placeholder="Полное юр. имя, если отличается" />
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">ИНН</Label>
              <Input value={draft.inn} aria-label="ИНН" inputMode="numeric"
                     onChange={(e) => setDraft((d) => ({ ...d, inn: e.target.value }))}
                     placeholder="10 или 12 цифр" />
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">КПП</Label>
              <Input value={draft.kpp} aria-label="КПП" inputMode="numeric"
                     onChange={(e) => setDraft((d) => ({ ...d, kpp: e.target.value }))} />
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">ОГРН</Label>
              <Input value={draft.ogrn} aria-label="ОГРН" inputMode="numeric"
                     onChange={(e) => setDraft((d) => ({ ...d, ogrn: e.target.value }))} />
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">Отрасль</Label>
              <Input value={draft.industry} aria-label="Отрасль"
                     onChange={(e) => setDraft((d) => ({ ...d, industry: e.target.value }))}
                     placeholder="Например: Строительство" />
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">Сайт</Label>
              <Input value={draft.website} aria-label="Сайт"
                     onChange={(e) => setDraft((d) => ({ ...d, website: e.target.value }))} />
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">Источник</Label>
              <Input value={draft.source} aria-label="Источник"
                     onChange={(e) => setDraft((d) => ({ ...d, source: e.target.value }))}
                     placeholder="Откуда клиент: тендер, рекомендация…" />
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">Статус</Label>
              <Select value={draft.status} onValueChange={(v) => setDraft((d) => ({ ...d, status: v }))}>
                <SelectTrigger aria-label="Статус клиента"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {STATUS_OPTIONS.map((s) => <SelectItem key={s} value={s}>{statusLabel(s)}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1.5 sm:col-span-2">
              <Label className="text-sm">Заметки</Label>
              <Textarea rows={2} value={draft.notes} aria-label="Заметки"
                        onChange={(e) => setDraft((d) => ({ ...d, notes: e.target.value }))} />
            </div>
          </div>

          {!editing && (
            <div className="space-y-2">
              <div className="flex flex-wrap items-center gap-2">
                <Button type="button" variant="outline" size="sm" disabled={dupBusy}
                        onClick={() => void runDup({ name: draft.name, inn: draft.inn })}>
                  {dupBusy ? "Проверяем…" : "Проверить на дубли"}
                </Button>
                {dup && <span className="text-xs text-zinc-500">Проверка по названию и ИНН (только ваша организация)</span>}
              </div>
              {dup && <DedupWarningBlock candidates={dup.candidates} />}
            </div>
          )}

          {err && <p className="text-sm font-medium text-red-600" role="alert">{err}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy}>{busy ? "Сохраняем…" : editing ? "Сохранить" : "Создать клиента"}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/* ---------------- Карточка клиента: контакты, проекты, КП, проблемы, аналитика ---------------- */

function ClientCardDialog({ client, me, onClose, onEdited }: {
  client: ClientRow;
  me: Me;
  onClose: () => void;
  /** C-2: после редактирования карточка обновляется фактическим ответом API. */
  onEdited?: (updated: ClientRow) => void;
}) {
  const [tab, setTab] = useState("contacts");
  const [contacts, setContacts] = useState<ClientContactRow[] | null>(null);
  const [projects, setProjects] = useState<ClientProjectRow[] | null>(null);
  const [quotes, setQuotes] = useState<ClientQuoteRow[] | null>(null);
  const [issues, setIssues] = useState<ClientIssueRow[] | null>(null);
  const [analytics, setAnalytics] = useState<ClientAnalytics | null>(null);
  const [editOpen, setEditOpen] = useState(false);

  const canProjects = can(me.permissions, "project.read");
  const canQuotes = can(me.permissions, "quote.read");
  const canIssues = can(me.permissions, "issue.read");
  const canAnalytics = can(me.permissions, "analytics.read");
  const canUpdate = can(me.permissions, "client.update");

  const cid = client.id;

  // Диалог монтируется только на открытого клиента; вкладки грузятся лениво при первом показе
  useEffect(() => {
    if (tab === "contacts" && contacts === null)
      api<ClientContactRow[]>(`/clients/${cid}/contacts`).then(setContacts).catch(() => setContacts([]));
    else if (tab === "projects" && canProjects && projects === null)
      api<ClientProjectRow[]>(`/clients/${cid}/projects`).then(setProjects).catch(() => setProjects([]));
    else if (tab === "quotes" && canQuotes && quotes === null)
      api<ClientQuoteRow[]>(`/clients/${cid}/quotes`).then(setQuotes).catch(() => setQuotes([]));
    else if (tab === "issues" && canIssues && issues === null)
      api<ClientIssueRow[]>(`/clients/${cid}/issues`).then(setIssues).catch(() => setIssues([]));
    else if (tab === "analytics" && canAnalytics && analytics === null)
      api<ClientAnalytics>(`/clients/${cid}/analytics`).then(setAnalytics).catch(() => setAnalytics(null));
  }, [cid, tab, contacts, projects, quotes, issues, analytics, canProjects, canQuotes, canIssues, canAnalytics]);

  return (
    <Dialog open onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle className="flex flex-wrap items-center gap-2">
            <Building2 className="h-4 w-4" /> {client.name}
            {client.status && (
              <Badge variant="outline" className={toneBadge(client.status)}>{statusLabel(client.status)}</Badge>
            )}
          </DialogTitle>
          <DialogDescription>
            {[client.legal_name, client.inn ? `ИНН ${client.inn}` : null, client.industry]
              .filter(Boolean).join(" · ") || "Карточка клиента"}
          </DialogDescription>
        </DialogHeader>

        {canUpdate && (
          <div className="flex justify-end">
            <Button size="sm" variant="outline" onClick={() => setEditOpen(true)}>
              <Pencil className="mr-2 h-3.5 w-3.5" /> Редактировать
            </Button>
          </div>
        )}

        <Tabs value={tab} onValueChange={setTab} className="space-y-4">
          <TabsList className="h-auto flex-wrap">
            <TabsTrigger value="contacts">Контакты</TabsTrigger>
            {canProjects && <TabsTrigger value="projects">Проекты</TabsTrigger>}
            {canQuotes && <TabsTrigger value="quotes">КП</TabsTrigger>}
            {canIssues && <TabsTrigger value="issues">Проблемы</TabsTrigger>}
            {canAnalytics && <TabsTrigger value="analytics">Аналитика</TabsTrigger>}
          </TabsList>

          <TabsContent value="contacts">
            {!contacts ? <Skeleton className="h-32" /> : contacts.length === 0 ? (
              <p className="py-8 text-center text-sm text-zinc-500">Контакты не заведены</p>
            ) : (
              <div className="max-h-80 overflow-y-auto rounded-lg border">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Имя</TableHead>
                      <TableHead>Должность</TableHead>
                      <TableHead>Email</TableHead>
                      <TableHead>Телефон</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {contacts.map((c) => (
                      <TableRow key={c.id}>
                        <TableCell>
                          <div className="flex items-center gap-2 font-medium">
                            {c.name}
                            {c.is_primary && <Badge variant="secondary" className="text-xs">Основной</Badge>}
                          </div>
                        </TableCell>
                        <TableCell className="text-zinc-500">{c.position || "—"}</TableCell>
                        <TableCell>
                          {c.email ? (
                            <span className="flex items-center gap-1.5 text-xs">
                              <Mail className="h-3.5 w-3.5 shrink-0 text-zinc-400" />{c.email}
                            </span>
                          ) : "—"}
                        </TableCell>
                        <TableCell>
                          {c.phone ? (
                            <span className="flex items-center gap-1.5 text-xs">
                              <Phone className="h-3.5 w-3.5 shrink-0 text-zinc-400" />{c.phone}
                            </span>
                          ) : "—"}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
          </TabsContent>

          <TabsContent value="projects">
            {!projects ? <Skeleton className="h-32" /> : projects.length === 0 ? (
              <p className="py-8 text-center text-sm text-zinc-500">
                Проектов по этому клиенту пока нет — они появляются после выигрыша КП и создания договора
              </p>
            ) : (
              <div className="max-h-80 overflow-y-auto rounded-lg border">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Номер</TableHead>
                      <TableHead>Название</TableHead>
                      <TableHead>Статус</TableHead>
                      <TableHead>Здоровье</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {projects.map((p) => (
                      <TableRow key={p.id}>
                        <TableCell className="font-mono text-xs">{p.number}</TableCell>
                        <TableCell className="font-medium">{p.name}</TableCell>
                        <TableCell><Badge variant="outline" className={toneBadge(p.status)}>{statusLabel(p.status)}</Badge></TableCell>
                        <TableCell>
                          {p.health
                            ? <Badge variant="outline" className={toneBadge(p.health)}>{statusLabel(p.health)}</Badge>
                            : "—"}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
          </TabsContent>

          <TabsContent value="quotes">
            {!quotes ? <Skeleton className="h-32" /> : quotes.length === 0 ? (
              <p className="py-8 text-center text-sm text-zinc-500">КП для этого клиента ещё не создавались</p>
            ) : (
              <div className="max-h-80 overflow-y-auto rounded-lg border">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Номер</TableHead>
                      <TableHead>Название</TableHead>
                      <TableHead>Статус</TableHead>
                      <TableHead className="text-right">Сумма</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {quotes.map((qq) => (
                      <TableRow key={qq.id}>
                        <TableCell className="font-mono text-xs">{qq.number}</TableCell>
                        <TableCell className="font-medium">{qq.title || "—"}</TableCell>
                        <TableCell><Badge variant="outline" className={toneBadge(qq.status)}>{statusLabel(qq.status)}</Badge></TableCell>
                        <TableCell className="text-right">{fmtMoney(qq.total)}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
          </TabsContent>

          <TabsContent value="issues">
            {!issues ? <Skeleton className="h-32" /> : issues.length === 0 ? (
              <p className="py-8 text-center text-sm text-zinc-500">Открытых проблем по проектам клиента нет</p>
            ) : (
              <div className="max-h-80 overflow-y-auto rounded-lg border">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Номер</TableHead>
                      <TableHead>Название</TableHead>
                      <TableHead>Серьёзность</TableHead>
                      <TableHead>Статус</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {issues.map((i) => (
                      <TableRow key={i.id}>
                        <TableCell className="font-mono text-xs">{i.number}</TableCell>
                        <TableCell className="font-medium">{i.title}</TableCell>
                        <TableCell>
                          <Badge variant="outline" className={severityBadge(i.severity)}>{statusLabel(i.severity)}</Badge>
                        </TableCell>
                        <TableCell><Badge variant="outline" className={toneBadge(i.status)}>{statusLabel(i.status)}</Badge></TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
          </TabsContent>

          <TabsContent value="analytics">
            {!analytics ? <Skeleton className="h-40" /> : (
              <div className="space-y-4">
                <div className="grid gap-4 sm:grid-cols-2">
                  <div className="rounded-lg border p-4">
                    <div className="text-xs text-zinc-500">Проектов всего</div>
                    <div className="mt-1 text-2xl font-semibold">{fmtNum(analytics.projects_total)}</div>
                  </div>
                  <div className="rounded-lg border p-4">
                    <div className="text-xs text-zinc-500">Из них завершено</div>
                    <div className="mt-1 text-2xl font-semibold">{fmtNum(analytics.projects_completed)}</div>
                  </div>
                  <div className="rounded-lg border p-4">
                    <div className="text-xs text-zinc-500">Выручка (план или факт)</div>
                    <div className="mt-1 text-2xl font-semibold">{fmtMoney(analytics.total_revenue)}</div>
                  </div>
                  <div className="rounded-lg border p-4">
                    <div className="text-xs text-zinc-500">Средняя маржа по проектам</div>
                    <div className="mt-1 text-2xl font-semibold">
                      {analytics.avg_margin_percent == null ? "—" : fmtPercent(analytics.avg_margin_percent)}
                    </div>
                  </div>
                </div>
                <p className="text-xs text-zinc-500">
                  Client Intelligence: сводка по проектам клиента — история отношений и повторные продажи.
                </p>
              </div>
            )}
          </TabsContent>
        </Tabs>

        {editOpen && (
          <ClientFormDialog me={me} client={client} onClose={() => setEditOpen(false)}
                            onSaved={async () => {
                              try {
                                const fresh = await api<ClientRow>(`/clients/${cid}`);
                                onEdited?.(fresh);
                              } catch { /* карточка остаётся как есть */ }
                            }} />
        )}
      </DialogContent>
    </Dialog>
  );
}

/* ---------------- Поставщики ---------------- */

function SuppliersTab({ me }: { me: Me }) {
  const [rows, setRows] = useState<SupplierRow[] | null>(null);
  const [active, setActive] = useState<SupplierRow | null>(null);
  const [q, setQ] = useState("");
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<SupplierRow | null>(null);

  const canCreate = can(me.permissions, "supplier.create");

  const load = useCallback(async (term = "") => {
    try {
      const suffix = term.trim() ? `&q=${encodeURIComponent(term.trim())}` : "";
      const res = await apiList<SupplierRow>(`/suppliers?page_size=50${suffix}`);
      setRows(res.rows);
    } catch {
      setRows([]);
    }
  }, []);

  /** Начальная загрузка и отложенный поиск: серверный фильтр q (name/legal_name/inn). */
  useEffect(() => {
    const t = setTimeout(() => { void load(q); }, q ? 350 : 0);
    return () => clearTimeout(t);
  }, [q, load]);

  if (!rows) return <Skeleton className="h-64" />;
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base"><Truck className="h-4 w-4" /> Поставщики</CardTitle>
        <CardDescription>
          Нажмите на строку, чтобы открыть карточку: контакты, прайс-предложения, заказы и надёжность (Supplier Intelligence)
        </CardDescription>
      </CardHeader>
      <CardContent className="p-0">
        <div className="flex flex-wrap items-center gap-2 p-4">
          <div className="relative max-w-md flex-1">
            <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-zinc-400" />
            <Input className="pl-9" placeholder="Поиск по названию, юр. имени, ИНН…" value={q}
                   aria-label="Поиск поставщиков"
                   onChange={(e) => setQ(e.target.value)} />
          </div>
          {canCreate && (
            <Button onClick={() => { setEditing(null); setFormOpen(true); }}>
              <Plus className="mr-2 h-4 w-4" /> Добавить поставщика
            </Button>
          )}
        </div>
        {rows.length === 0 ? (
          <div className="flex flex-col items-center gap-2 p-10 text-center">
            <Truck className="h-10 w-10 text-zinc-300" />
            <p className="font-medium">{q.trim() ? "Ничего не найдено" : "Поставщиков пока нет"}</p>
            <p className="max-w-md text-sm text-zinc-500">
              {q.trim()
                ? "Измените поисковый запрос или очистите его."
                : "Поставщики привязываются к заказам закупки; создайте карточку, чтобы выбирать поставщика в закупках."}
            </p>
            {canCreate && !q.trim() && (
              <Button onClick={() => { setEditing(null); setFormOpen(true); }}>
                <Plus className="mr-2 h-4 w-4" /> Добавить первого поставщика
              </Button>
            )}
          </div>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Название</TableHead>
                <TableHead>Страна</TableHead>
                <TableHead>Условия оплаты</TableHead>
                <TableHead className="text-right">Рейтинг</TableHead>
                <TableHead>Статус</TableHead>
                <TableHead className="w-16 text-right">Карточка</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((s) => (
                <TableRow key={s.id} className="cursor-pointer" onClick={() => setActive(s)}>
                  <TableCell className="font-medium">{s.name}</TableCell>
                  <TableCell>{s.country}</TableCell>
                  <TableCell className="text-zinc-500">{s.payment_terms}</TableCell>
                  <TableCell className="text-right">{s.rating ? fmtNum(s.rating) : "—"}</TableCell>
                  <TableCell><Badge variant="outline" className={toneBadge(s.status)}>{statusLabel(s.status)}</Badge></TableCell>
                  <TableCell className="text-right">
                    <Button size="icon" variant="ghost" className="h-8 w-8" title="Открыть карточку"
                            aria-label={`Карточка поставщика ${s.name}`}
                            onClick={(ev) => { ev.stopPropagation(); setActive(s); }}>
                      <Eye className="h-3.5 w-3.5" />
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </CardContent>
      {active && (
        <SupplierCardDialog supplier={active} me={me}
                            onClose={() => setActive(null)}
                            onEdited={(updated) => { setActive(updated); void load(q); }} />
      )}
      {formOpen && (
        <SupplierFormDialog me={me} supplier={editing} onClose={() => setFormOpen(false)} onSaved={() => { setFormOpen(false); void load(q); }} />
      )}
    </Card>
  );
}

/* ---------------- C-2 (GAP-040): форма создания/редактирования поставщика ---------------- */

interface SupplierDraft {
  name: string; legal_name: string; inn: string; country: string; website: string;
  status: string; rating: string; payment_terms: string; default_currency: string; notes: string;
}

const EMPTY_SUPPLIER_DRAFT: SupplierDraft = {
  name: "", legal_name: "", inn: "", country: "", website: "",
  status: "ACTIVE", rating: "", payment_terms: "", default_currency: "RUB", notes: "",
};

function SupplierFormDialog({ me, supplier, onClose, onSaved }: {
  me: Me;
  supplier: SupplierRow | null;      // null — создание, иначе редактирование
  onClose: () => void;
  onSaved: () => void | Promise<void>;
}) {
  const { toast } = useToast();
  const [draft, setDraft] = useState<SupplierDraft>(supplier ? {
    name: supplier.name, legal_name: supplier.legal_name ?? "", inn: supplier.inn ?? "",
    country: supplier.country ?? "", website: supplier.website ?? "",
    status: supplier.status || "ACTIVE",
    rating: supplier.rating != null ? String(supplier.rating) : "",
    payment_terms: supplier.payment_terms ?? "",
    default_currency: supplier.default_currency || "RUB", notes: supplier.notes ?? "",
  } : EMPTY_SUPPLIER_DRAFT);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const { dup, dupBusy, run: runDup } = useDupCheck("suppliers");
  const editing = supplier !== null;

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!draft.name.trim()) { setErr("Укажите название поставщика"); return; }
    const ratingTrim = draft.rating.trim().replace(",", ".");
    const ratingNum = ratingTrim ? Number(ratingTrim) : null;
    if (ratingNum !== null && (!Number.isFinite(ratingNum) || ratingNum < 0 || ratingNum > 5)) {
      setErr("Рейтинг — число от 0 до 5"); return;
    }
    setBusy(true);
    setErr(null);
    try {
      const body: Record<string, unknown> = {
        name: draft.name.trim(),
        legal_name: draft.legal_name.trim() || null,
        inn: draft.inn.trim() || null,
        country: draft.country.trim() || null,
        website: draft.website.trim() || null,
        status: draft.status,
        rating: ratingNum,
        payment_terms: draft.payment_terms.trim() || null,
        default_currency: draft.default_currency || "RUB",
        notes: draft.notes.trim() || null,
      };
      if (editing) {
        await api(`/suppliers/${supplier.id}`, { method: "PATCH", body });
        toast({ title: "Поставщик обновлён", description: draft.name.trim() });
      } else {
        await api("/suppliers", { method: "POST", body });
        toast({ title: "Поставщик создан", description: draft.name.trim() });
      }
      await onSaved();
      onClose();
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось сохранить поставщика");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>{editing ? "Редактирование поставщика" : "Новый поставщик"}</DialogTitle>
          <DialogDescription>
            Реквизиты карточки поставщика. Контакты, прайс-предложения и заказы доступны в карточке.
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div className="space-y-1.5 sm:col-span-2">
              <Label className="text-sm">Название <span className="text-red-500">*</span></Label>
              <Input autoFocus value={draft.name} aria-label="Название поставщика"
                     onChange={(e) => setDraft((d) => ({ ...d, name: e.target.value }))}
                     placeholder="Например: ООО Поставка" />
            </div>
            <div className="space-y-1.5 sm:col-span-2">
              <Label className="text-sm">Юридическое наименование</Label>
              <Input value={draft.legal_name} aria-label="Юридическое наименование"
                     onChange={(e) => setDraft((d) => ({ ...d, legal_name: e.target.value }))} />
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">ИНН</Label>
              <Input value={draft.inn} aria-label="ИНН" inputMode="numeric"
                     onChange={(e) => setDraft((d) => ({ ...d, inn: e.target.value }))} />
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">Страна</Label>
              <Input value={draft.country} aria-label="Страна"
                     onChange={(e) => setDraft((d) => ({ ...d, country: e.target.value }))}
                     placeholder="Например: Россия" />
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">Сайт</Label>
              <Input value={draft.website} aria-label="Сайт"
                     onChange={(e) => setDraft((d) => ({ ...d, website: e.target.value }))} />
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">Статус</Label>
              <Select value={draft.status} onValueChange={(v) => setDraft((d) => ({ ...d, status: v }))}>
                <SelectTrigger aria-label="Статус поставщика"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {STATUS_OPTIONS.map((s) => <SelectItem key={s} value={s}>{statusLabel(s)}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">Рейтинг (0–5)</Label>
              <Input value={draft.rating} aria-label="Рейтинг" inputMode="decimal"
                     onChange={(e) => setDraft((d) => ({ ...d, rating: e.target.value }))}
                     placeholder="Например: 4.5" />
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">Условия оплаты</Label>
              <Input value={draft.payment_terms} aria-label="Условия оплаты"
                     onChange={(e) => setDraft((d) => ({ ...d, payment_terms: e.target.value }))}
                     placeholder="Например: предоплата 50%" />
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">Валюта по умолчанию</Label>
              <Select value={draft.default_currency} onValueChange={(v) => setDraft((d) => ({ ...d, default_currency: v }))}>
                <SelectTrigger aria-label="Валюта по умолчанию"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {["RUB", "CNY", "USD", "EUR"].map((cur) => <SelectItem key={cur} value={cur}>{cur}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1.5 sm:col-span-2">
              <Label className="text-sm">Заметки</Label>
              <Textarea rows={2} value={draft.notes} aria-label="Заметки"
                        onChange={(e) => setDraft((d) => ({ ...d, notes: e.target.value }))} />
            </div>
          </div>

          {!editing && (
            <div className="space-y-2">
              <div className="flex flex-wrap items-center gap-2">
                <Button type="button" variant="outline" size="sm" disabled={dupBusy}
                        onClick={() => void runDup({ name: draft.name, inn: draft.inn })}>
                  {dupBusy ? "Проверяем…" : "Проверить на дубли"}
                </Button>
                {dup && <span className="text-xs text-zinc-500">Проверка по названию и ИНН (только ваша организация)</span>}
              </div>
              {dup && <DedupWarningBlock candidates={dup.candidates} />}
            </div>
          )}

          {err && <p className="text-sm font-medium text-red-600" role="alert">{err}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy}>{busy ? "Сохраняем…" : editing ? "Сохранить" : "Создать поставщика"}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/* ---------------- Карточка поставщика: контакты, прайс-предложения, заказы, надёжность ---------------- */

function SupplierCardDialog({ supplier, me, onClose, onEdited }: {
  supplier: SupplierRow;
  me: Me;
  onClose: () => void;
  /** C-2: после редактирования карточка обновляется фактическим ответом API. */
  onEdited?: (updated: SupplierRow) => void;
}) {
  const [tab, setTab] = useState("contacts");
  const [contacts, setContacts] = useState<SupplierContactRow[] | null>(null);
  const [offers, setOffers] = useState<SupplierOfferRow[] | null>(null);
  const [orders, setOrders] = useState<SupplierOrderRow[] | null>(null);
  const [analytics, setAnalytics] = useState<SupplierAnalytics | null>(null);
  const [priceHistory, setPriceHistory] = useState<SupplierPriceHistoryData | null>(null);
  const [eqList, setEqList] = useState<EquipmentLite[] | null>(null);
  const [editOpen, setEditOpen] = useState(false);

  const canOrders = can(me.permissions, "procurement.read");
  const canAnalytics = can(me.permissions, "analytics.read");
  const canUpdate = can(me.permissions, "supplier.update");

  const sid = supplier.id;
  const eqName = (id: string) => eqList?.find((x) => x.id === id)?.name ?? null;

  // Диалог монтируется только на открытого поставщика; каталог — для имён позиций прайса,
  // вкладки грузятся лениво при первом показе
  useEffect(() => {
    apiList<EquipmentLite>("/equipment?page_size=100").then((r) => setEqList(r.rows)).catch(() => setEqList([]));
  }, []);

  useEffect(() => {
    if (tab === "contacts" && contacts === null)
      api<SupplierContactRow[]>(`/suppliers/${sid}/contacts`).then(setContacts).catch(() => setContacts([]));
    else if (tab === "offers" && offers === null)
      api<SupplierOfferRow[]>(`/suppliers/${sid}/equipment`).then(setOffers).catch(() => setOffers([]));
    else if (tab === "orders" && canOrders && orders === null)
      api<SupplierOrderRow[]>(`/suppliers/${sid}/orders`).then(setOrders).catch(() => setOrders([]));
    else if (tab === "analytics" && canAnalytics && analytics === null)
      api<SupplierAnalytics>(`/suppliers/${sid}/analytics`).then(setAnalytics).catch(() => setAnalytics(null));
    else if (tab === "price-history" && priceHistory === null)
      // W2-3 (C-5): история цен — базлайн закупочного правила ценовой аномалии
      api<SupplierPriceHistoryData>(`/suppliers/${sid}/price-history`).then(setPriceHistory).catch(() => setPriceHistory({ supplier_id: sid, history: [], averages: [] }));
  }, [sid, tab, contacts, offers, orders, analytics, priceHistory, canOrders, canAnalytics]);

  return (
    <Dialog open onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle className="flex flex-wrap items-center gap-2">
            <Truck className="h-4 w-4" /> {supplier.name}
            {supplier.status && (
              <Badge variant="outline" className={toneBadge(supplier.status)}>{statusLabel(supplier.status)}</Badge>
            )}
          </DialogTitle>
          <DialogDescription>
            {[supplier.legal_name, supplier.country,
              supplier.payment_terms ? `Оплата: ${supplier.payment_terms}` : null,
              supplier.rating ? `Рейтинг ${fmtNum(supplier.rating)}` : null]
              .filter(Boolean).join(" · ") || "Карточка поставщика"}
          </DialogDescription>
        </DialogHeader>

        {canUpdate && (
          <div className="flex justify-end">
            <Button size="sm" variant="outline" onClick={() => setEditOpen(true)}>
              <Pencil className="mr-2 h-3.5 w-3.5" /> Редактировать
            </Button>
          </div>
        )}

        <Tabs value={tab} onValueChange={setTab} className="space-y-4">
          <TabsList className="h-auto flex-wrap">
            <TabsTrigger value="contacts">Контакты</TabsTrigger>
            <TabsTrigger value="offers">Прайс-предложения</TabsTrigger>
            {canOrders && <TabsTrigger value="orders">Заказы</TabsTrigger>}
            {canAnalytics && <TabsTrigger value="analytics">Аналитика</TabsTrigger>}
            <TabsTrigger value="price-history" className="gap-1.5"><History className="h-3.5 w-3.5" /> История цен</TabsTrigger>
          </TabsList>

          <TabsContent value="contacts">
            {!contacts ? <Skeleton className="h-32" /> : contacts.length === 0 ? (
              <p className="py-8 text-center text-sm text-zinc-500">Контакты не заведены</p>
            ) : (
              <div className="max-h-80 overflow-y-auto rounded-lg border">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Имя</TableHead>
                      <TableHead>Email</TableHead>
                      <TableHead>Телефон</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {contacts.map((c) => (
                      <TableRow key={c.id}>
                        <TableCell className="font-medium">{c.name}</TableCell>
                        <TableCell>
                          {c.email ? (
                            <span className="flex items-center gap-1.5 text-xs">
                              <Mail className="h-3.5 w-3.5 shrink-0 text-zinc-400" />{c.email}
                            </span>
                          ) : "—"}
                        </TableCell>
                        <TableCell>
                          {c.phone ? (
                            <span className="flex items-center gap-1.5 text-xs">
                              <Phone className="h-3.5 w-3.5 shrink-0 text-zinc-400" />{c.phone}
                            </span>
                          ) : "—"}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
          </TabsContent>

          <TabsContent value="offers">
            {!offers ? <Skeleton className="h-32" /> : offers.length === 0 ? (
              <p className="py-8 text-center text-sm text-zinc-500">
                Прайс-предложений нет — они появляются из коммерческих предложений поставщиков (RFQ) и импорта прайсов
              </p>
            ) : (
              <div className="max-h-80 overflow-y-auto rounded-lg border">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Позиция каталога</TableHead>
                      <TableHead>Артикул поставщика</TableHead>
                      <TableHead className="text-right">Цена</TableHead>
                      <TableHead>Наличие</TableHead>
                      <TableHead className="text-right">Срок</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {offers.map((o) => (
                      <TableRow key={o.id}>
                        <TableCell className="font-medium">{eqName(o.equipment_id) ?? "—"}</TableCell>
                        <TableCell className="font-mono text-xs">{o.external_article || "—"}</TableCell>
                        <TableCell className="text-right">
                          {o.price != null ? fmtMoney(o.price, o.currency || "RUB") : "—"}
                        </TableCell>
                        <TableCell>
                          {o.availability
                            ? <Badge variant="outline" className={toneBadge(o.availability)}>{statusLabel(o.availability)}</Badge>
                            : "—"}
                        </TableCell>
                        <TableCell className="text-right">
                          {o.lead_time_days != null ? `${fmtNum(o.lead_time_days)} дн.` : "—"}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
          </TabsContent>

          <TabsContent value="price-history">
            {!priceHistory ? <Skeleton className="h-32" /> : priceHistory.history.length === 0 ? (
              <p className="py-8 text-center text-sm text-zinc-500">
                Истории цен ещё нет — она формируется из принятых КП поставщика (append-only, ТЗ 9.26) и служит базлайном закупочного правила ценовой аномалии
              </p>
            ) : (
              <div className="space-y-4">
                {priceHistory.averages.length > 0 && (
                  <div>
                    <p className="mb-2 text-xs font-medium text-zinc-500">Средняя цена по позициям (базлайн аномалии)</p>
                    <div className="flex flex-wrap gap-2">
                      {priceHistory.averages.map((a) => (
                        <Badge key={`${a.equipment_id}-${a.currency}`} variant="outline" className="font-normal">
                          {eqName(a.equipment_id) ?? "—"}: <span className="ml-1 font-medium">{fmtMoney(a.avg_price, a.currency)}</span>
                          <span className="ml-1 text-zinc-400">· {a.points} точ.</span>
                        </Badge>
                      ))}
                    </div>
                  </div>
                )}
                <div className="max-h-64 overflow-auto rounded-lg border">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Позиция каталога</TableHead>
                        <TableHead className="text-right">Цена</TableHead>
                        <TableHead>Зафиксирована</TableHead>
                        <TableHead>Источник</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {priceHistory.history.slice(0, 50).map((h) => (
                        <TableRow key={h.id}>
                          <TableCell className="font-medium">{h.equipment_name ?? "—"}</TableCell>
                          <TableCell className="text-right">{fmtMoney(h.price, h.currency)}</TableCell>
                          <TableCell>{h.recorded_at ? fmtDate(h.recorded_at) : "—"}</TableCell>
                          <TableCell className="text-xs text-zinc-500">
                            {h.supplier_quote_id ? "принятое КП" : statusLabel(h.source) || h.source}
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>
              </div>
            )}
          </TabsContent>

          <TabsContent value="orders">
            {!orders ? <Skeleton className="h-32" /> : orders.length === 0 ? (
              <p className="py-8 text-center text-sm text-zinc-500">
                Заказов этому поставщику ещё не было — они создаются в разделе «Закупки»
              </p>
            ) : (
              <div className="max-h-80 overflow-y-auto rounded-lg border">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Номер</TableHead>
                      <TableHead>Статус</TableHead>
                      <TableHead className="text-right">Сумма</TableHead>
                      <TableHead>Ожидаемая поставка</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {orders.map((o) => (
                      <TableRow key={o.id}>
                        <TableCell className="font-mono text-xs">{o.number}</TableCell>
                        <TableCell><Badge variant="outline" className={toneBadge(o.status)}>{statusLabel(o.status)}</Badge></TableCell>
                        <TableCell className="text-right">{fmtMoney(o.total)}</TableCell>
                        <TableCell>{fmtDate(o.expected_delivery_date)}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
          </TabsContent>

          <TabsContent value="analytics">
            {!analytics ? <Skeleton className="h-40" /> : (
              <div className="space-y-4">
                <div className="grid gap-4 sm:grid-cols-2">
                  <div className="rounded-lg border p-4">
                    <div className="text-xs text-zinc-500">Заказов всего</div>
                    <div className="mt-1 text-2xl font-semibold">{fmtNum(analytics.orders_total)}</div>
                  </div>
                  <div className="rounded-lg border p-4">
                    <div className="text-xs text-zinc-500">Сумма заказов (документная)</div>
                    <div className="mt-1 text-2xl font-semibold">{fmtMoney(analytics.orders_total_amount)}</div>
                    <div className="mt-1 text-[11px] leading-snug text-zinc-400">
                      Сумма заголовков заказов — метрика поставщика, не канонические
                      обязательства (те считаются по позициям заказов)
                    </div>
                  </div>
                  <div className="rounded-lg border p-4">
                    <div className="text-xs text-zinc-500">Поставок</div>
                    <div className="mt-1 text-2xl font-semibold">{fmtNum(analytics.deliveries_total)}</div>
                  </div>
                  <div className="rounded-lg border p-4">
                    <div className="text-xs text-zinc-500">Поставок с отклонениями</div>
                    <div className={`mt-1 text-2xl font-semibold ${analytics.deliveries_with_deviations > 0 ? "text-red-600" : ""}`}>
                      {fmtNum(analytics.deliveries_with_deviations)}
                    </div>
                  </div>
                </div>
                <div className="rounded-lg border p-4">
                  <div className="text-xs text-zinc-500">Коммерческих предложений по RFQ</div>
                  <div className="mt-1 text-2xl font-semibold">{fmtNum(analytics.supplier_quotes_total)}</div>
                </div>
                <p className="text-xs text-zinc-500">
                  Supplier Intelligence: {analytics.reliability_note}
                </p>
              </div>
            )}
          </TabsContent>
        </Tabs>

        {editOpen && (
          <SupplierFormDialog me={me} supplier={supplier} onClose={() => setEditOpen(false)}
                              onSaved={async () => {
                                try {
                                  const fresh = await api<SupplierRow>(`/suppliers/${sid}`);
                                  onEdited?.(fresh);
                                } catch { /* карточка остаётся как есть */ }
                              }} />
        )}
      </DialogContent>
    </Dialog>
  );
}
