"use client";

import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent,
  AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Progress } from "@/components/ui/progress";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, apiList, can, type Me } from "@/lib/mc-api";
import { fmtDate, fmtDateTime, fmtMoney, fmtNum, fmtPercent, ISSUE_TYPE_LABELS, marginKindTitle, statusLabel } from "@/lib/mc-format";
import { cn } from "@/lib/utils";
import {
  Archive, Boxes, CalendarRange, ChevronDown, ClipboardCheck, Download, Factory, FileCheck2, FileSignature, Link2, Loader2, PackageSearch, PackageX,
  Plus, RefreshCw, ShieldCheck, ShoppingCart, Trash2, Truck, Warehouse as WarehouseIcon,
} from "lucide-react";
import { severityBadge, toneBadge } from "./dashboard";
import { ExportButton } from "@/components/mc/export-button";
import { periodDisplayLabel, useAnalyticsPeriod } from "@/components/mc/period-picker";
import { useToast } from "@/hooks/use-toast";
import { LOSS_REASONS_TZ47 } from "@/lib/mc-loss-reasons";
// R-06-048: тулбар таблиц (поиск/колонки/выбор/bulk); R-06-058: hash-синк и CopyLink
import {
  DataTableToolbar, PaginationBar, SelectionCellCheckbox, SelectionHeaderCheckbox,
  exportRowsCsv, useRowSelection, useVisibleColumns,
  type BulkAction, type ColumnDef,
} from "@/components/mc/data-table-toolbar";
import { CopyLinkButton } from "@/components/mc/copy-link-button";
import { replaceObjectHash } from "@/lib/mc-hash";

/* ================= ЗАКУПКИ ================= */
interface PoRow {
  id: string; number: string; status: string; total: number; currency: string;
  order_date: string | null; expected_delivery_date: string | null; supplier_id: string;
  project_id: string | null;
  procurement_request_id: string | null;
}

/** R-06-048: колонки CSV-экспорта выбранных заказов (безопасный bulk —
 *  серверный whitelist /bulk-action не включает purchase-orders). */
const PO_CSV_COLUMNS: ColumnDef<PoRow>[] = [
  { key: "number", label: "Номер", value: (r) => r.number },
  { key: "status", label: "Статус", value: (r) => r.status },
  { key: "total", label: "Сумма", value: (r) => r.total },
  { key: "order_date", label: "Дата заказа", value: (r) => r.order_date ?? "" },
  { key: "expected_delivery_date", label: "Ожидание", value: (r) => r.expected_delivery_date ?? "" },
];

/* ---------- PO Lifecycle (roadmap §18): карточка заказа и переходы статуса ---------- */

/** Зеркало машины PURCHASE_ORDER (app/domain/workflows.py) — только подсказка UI.
 *  Валидация ВСЕГДА серверная: незаконный переход → 422 WORKFLOW_ERROR.
 *  Self-loop PARTIALLY_RECEIVED→PARTIALLY_RECEIVED в UI не предлагается (no-op);
 *  статусы получения (PARTIALLY_RECEIVED / RECEIVED) устанавливаются автоматически
 *  при регистрации и приёмке поставок (supply.py receive-sync). */
const PO_TRANSITIONS: Record<string, string[]> = {
  DRAFT: ["REVIEW"],
  REVIEW: ["APPROVAL", "DRAFT"],
  APPROVAL: ["SENT", "DRAFT"],
  SENT: ["CONFIRMED", "CANCELLED"],
  CONFIRMED: [],
  PARTIALLY_RECEIVED: [],
  RECEIVED: ["CLOSED"],
  CLOSED: [],
  CANCELLED: [],
};
const PO_TERMINAL = new Set(["CLOSED", "CANCELLED"]);
/** Единственный переход с отдельным правом поверх procurement.update (workflows.py:110). */
const PO_APPROVE_REQUIRED = new Set(["SENT"]);
const PO_TRANSITION_LABELS: Record<string, string> = {
  REVIEW: "На проверку",
  APPROVAL: "На согласование",
  SENT: "Отправить поставщику",
  DRAFT: "Вернуть в черновик",
  CONFIRMED: "Подтвердить (поставщик подтвердил)",
  CANCELLED: "Отменить заказ",
  CLOSED: "Закрыть заказ",
};

function poTransitionConsequence(to: string, poTotal: string): string {
  switch (to) {
    case "REVIEW": return "Заказ будет переведён на проверку (DRAFT → REVIEW).";
    case "APPROVAL": return "Заказ будет передан на согласование (REVIEW → APPROVAL).";
    case "SENT": return `Заказ будет отправлен поставщику (APPROVAL → SENT). В проекте появится производное обязательство (COMMITTED) на сумму ${poTotal}. Требуется право procurement.approve.`;
    case "DRAFT": return "Заказ будет возвращён в черновик; производное обязательство будет снято сервером.";
    case "CONFIRMED": return "Заказ будет помечен как подтверждённый поставщиком (SENT → CONFIRMED). Дальнейшие статусы получения устанавливаются поставками.";
    case "CANCELLED": return "Заказ будет отменён (SENT → CANCELLED). Производное обязательство (COMMITTED) будет снято сервером. Статус терминальный — восстановление не предусмотрено.";
    case "CLOSED": return "Заказ будет закрыт (RECEIVED → CLOSED). Статус терминальный — дальнейшие переходы станут недоступны.";
    default: return `Переход заказа в статус «${statusLabel(to)}».`;
  }
}

interface PoItemRow {
  id: string; name: string; part_number: string | null; quantity: number;
  received_quantity: number; remaining: number; unit_price: number;
  expected_date: string | null; specification_item_id: string | null;
}
interface PoTotalCheck {
  po_total: number; items_total: number; items_count: number;
  total_mismatch: boolean; total_difference: number;
}
interface PoCard {
  id: string; number: string; status: string; total: number; currency: string;
  project_id: string | null; procurement_request_id: string | null; supplier_id: string;
  order_date: string | null; expected_delivery_date: string | null;
}
interface PoPrCard { number: string | null; status: string }
interface PrRow {
  id: string; number: string; status: string; required_date: string | null; priority: string;
}
interface CompareRow {
  supplier?: string; supplier_name?: string; supplier_id?: string; total?: number; delivery_days?: number;
  payment_terms?: string | null; status?: string; ai_comment?: string | null;
  is_cheapest?: boolean; is_fastest?: boolean; coverage_percent?: number;
}

/* ---------- Demand Engine (P0-5): полный цикл покрытия ---------- */

/** Риск-флаг строки потребности (считает backend): датный риск или открытая недопоставка. */
interface DemandRiskFlag {
  code: "ETA_AFTER_REQUIRED" | "ETA_MISSING" | "INSUFFICIENT_EXPECTED" | "OPEN_SHORTAGE";
  message: string;
  days_late?: number;
}
interface DemandSourceSpecItem { specification_item_id: string; name: string; quantity: number; line_number: number | null }
interface DemandSourcePrItem { procurement_request_id: string; pr_number: string; pr_status: string; quantity: number; required_date: string | null }
type DemandSourceDemandItem = DemandSourceSpecItem | DemandSourcePrItem;
interface DemandSourceStock { warehouse_id: string; warehouse: string; quantity: number; reserved: number }
interface DemandSourceOrder {
  po_id: string; po_number: string; po_status: string; supplier_id: string; supplier_name: string;
  quantity: number; received_quantity: number; expected_date: string | null;
}
interface DemandSourceDelivery {
  delivery_id: string; delivery_number: string; delivery_status: string; delivery_date: string | null;
  quantity: number; waybill_number: string | null; document_id: string | null; purchase_order_id: string | null;
}
interface DemandSourceShortage {
  shortage_id: string; status: string; ordered_quantity: number; delivered_quantity: number;
  shortage_quantity: number; expected_delivery_date: string | null; issue_id: string | null;
}
interface DemandSourceIssue { issue_id: string; number: string; type: string; severity: string; status: string; title: string }
interface DemandSources {
  demand: DemandSourceDemandItem[];
  stock: DemandSourceStock[];
  orders: DemandSourceOrder[];
  received: DemandSourceDelivery[];
  pending: DemandSourceDelivery[];
  shortages: DemandSourceShortage[];
  issues: DemandSourceIssue[];
}

/** Строка Demand Engine (P0-5): REQUIRED → STOCK → ORDERED → CONFIRMED → EXPECTED → RECEIVED → GAP
 *  (GET/POST /projects/{id}/demand[/recalculate]). Прежние поля сохранены (backward compat). */
interface DemandRow {
  equipment_id: string; name: string; part_number: string | null;
  required: number; stock: number; reserved: number; available: number;
  ordered: number; net_need: number;
  // --- P0-5: покрытие жизненного цикла ---
  confirmed: number; expected: number; received: number; received_pending: number; installed: number;
  effective_coverage: number; gap: number;
  required_date: string | null; expected_date: string | null;
  row_status: "COVERED" | "PARTIAL" | "OPEN" | "RISK";
  risk_flags: DemandRiskFlag[];
  sources: DemandSources;
}
interface ProjectLite { id: string; number: string | null; name: string }
/** КП поставщика по заявке (GET /procurement-requests/{id}/supplier-quotes). */
interface SupplierQuoteRow {
  id: string; supplier_id: string; status: string; total: number; currency: string;
  delivery_days: number | null; payment_terms: string | null; ai_comment: string | null;
}

/** R-06-024: верхняя строка счётчиков закупок — Open Requests / Waiting Quotes /
 *  Orders / Delayed / Critical. Заказы/просрочка/дефициты/КП — из /analytics/procurement
 *  (серверная выборка), открытые заявки — из загруженного реестра (статусы машины). */
function ProcurementCounters({ prs, pos }: { prs: PrRow[] | null; pos: PoRow[] | null }) {
  const [analytics, setAnalytics] = useState<{
    orders_total: number; orders_delayed: number; supplier_quotes_total: number;
    open_shortages: number; orders_total_amount: number;
  } | null>(null);
  useEffect(() => {
    let alive = true;
    api<Record<string, number>>("/analytics/procurement")
      .then((r) => { if (alive) setAnalytics(r as typeof analytics); })
      .catch(() => { if (alive) setAnalytics(null); });
    return () => { alive = false; };
  }, []);
  const openRequests = (prs ?? []).filter((p) => !["ORDERED", "CANCELLED", "CLOSED"].includes(p.status)).length;
  const waitingQuotes = analytics?.supplier_quotes_total
    ?? (prs ?? []).filter((p) => p.status === "APPROVED").length;
  const delayed = analytics?.orders_delayed ?? 0;
  const critical = delayed + (analytics?.open_shortages ?? 0);
  const items: { label: string; value: number | null; accent?: string; hint?: string }[] = [
    { label: "Open Requests", value: prs ? openRequests : null, hint: "Заявки в работе (не ORDERED/CANCELLED)" },
    { label: "Waiting Quotes", value: waitingQuotes, hint: "КП поставщиков / заявки в ожидании предложений" },
    { label: "Orders", value: analytics ? analytics.orders_total : (pos ? pos.length : null), hint: "Заказы поставщикам (всего)" },
    { label: "Delayed", value: analytics ? delayed : null, accent: delayed > 0 ? "text-amber-600" : undefined, hint: "Заказы с просроченной ожидаемой поставкой" },
    { label: "Critical", value: analytics ? critical : null, accent: critical > 0 ? "text-red-600" : undefined, hint: "Просроченные заказы + открытые дефициты" },
  ];
  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5" aria-label="Сводка закупок">
      {items.map((it) => (
        <div key={it.label} className="rounded-lg border bg-white p-3" title={it.hint}>
          <div className="text-xs text-zinc-500">{it.label}</div>
          <div className={cn("mt-0.5 text-xl font-semibold", it.accent)}>
            {it.value === null ? "…" : fmtNum(it.value)}
          </div>
        </div>
      ))}
    </div>
  );
}

/** R-06-062: намерение создания из глобального меню (R-06-058 — deep link заказа). */
export interface ProcurementIntent {
  kind: "pr" | "po";
}

export function ProcurementView({ me, openPoId, createIntent, onIntentHandled }: {
  me?: Me;
  /** R-06-058: deep link #/purchase-orders/<id> — открыть карточку заказа. */
  openPoId?: string | null;
  /** R-06-062: намерение «создать заявку»/«создать заказ» из глобального меню. */
  createIntent?: ProcurementIntent | null;
  onIntentHandled?: () => void;
}) {
  const { toast } = useToast(); // фикс: обработчики transitionPr используют toast (tsc: было Cannot find name)
  const [pos, setPos] = useState<PoRow[] | null>(null);
  // R-06-048: серверный пейджинг + поиск + выбор строк таблицы заказов
  const [poTotal, setPoTotal] = useState(0);
  const [poPage, setPoPage] = useState(1);
  const [poPageSize, setPoPageSize] = useState(25);
  const [poSearch, setPoSearch] = useState("");
  const [poBulkBusy, setPoBulkBusy] = useState(false);
  const [poColumns, togglePoColumn] = useVisibleColumns(
    "purchase-orders", ["number", "supplier", "order_date", "expected", "status", "total", "delivery"],
  );
  const [prs, setPrs] = useState<PrRow[] | null>(null);
  const [compare, setCompare] = useState<{ pr: PrRow; rows: CompareRow[] } | null>(null);
  const [suppliers, setSuppliers] = useState<Record<string, { name: string }>>({});
  // Потребность проекта
  const [projects, setProjects] = useState<ProjectLite[] | null>(null);
  const [projectId, setProjectId] = useState("");
  const [demand, setDemand] = useState<DemandRow[] | null>(null);
  const [demandLoading, setDemandLoading] = useState(false);
  // Drill-down drawer: детализация строки потребности (P0-5)
  const [demandDetail, setDemandDetail] = useState<DemandRow | null>(null);
  const [detailOpen, setDetailOpen] = useState(false);
  // КП поставщиков по заявке (раскрывашка)
  const [expandedPr, setExpandedPr] = useState<string | null>(null);
  const [quotes, setQuotes] = useState<SupplierQuoteRow[] | null>(null);
  const [quotesLoading, setQuotesLoading] = useState(false);
  // Внесение предложения поставщика (регрессия W13-7 D-3: без формы сравнение недостижимо)
  const [quoteFormFor, setQuoteFormFor] = useState<PrRow | null>(null);
  const [qSupplier, setQSupplier] = useState("");
  const [qDeliveryDays, setQDeliveryDays] = useState("");
  const [qPayment, setQPayment] = useState("");
  const [qItems, setQItems] = useState<{ id: string; name: string; quantity: string; unit_price: string }[]>([]);
  const [qBusy, setQBusy] = useState(false);
  // Создание заявки / размещение заказа (полная закупочная цепочка из UI)
  const [createPrOpen, setCreatePrOpen] = useState(false);
  const [placeFor, setPlaceFor] = useState<PrRow | null>(null);
  const [deliveryFor, setDeliveryFor] = useState<PoRow | null>(null);
  const [detailsFor, setDetailsFor] = useState<PoRow | null>(null);
  const [supplierList, setSupplierList] = useState<{ id: string; name: string }[]>([]);
  // R-06-048: выбор строк таблицы заказов (страница)
  const poSelection = useRowSelection<PoRow>(pos ?? [], (r) => r.id);

  const canProcurement = !!me && can(me.permissions, "procurement.read");
  const canProcurementCreate = !!me && can(me.permissions, "procurement.create");
  const canProcurementUpdate = !!me && can(me.permissions, "procurement.update");
  // P1-2: согласование заявки — отдельное право procurement.approve (gate place-order)
  const canProcurementApprove = !!me && can(me.permissions, "procurement.approve");
  const [prBusy, setPrBusy] = useState<string | null>(null);

  /** R-06-048: загрузка заказов с серверным пейджингом/поиском (page/page_size/q). */
  const loadPos = useCallback(() => {
    const params = new URLSearchParams({ page: String(poPage), page_size: String(poPageSize) });
    if (poSearch.trim()) params.set("q", poSearch.trim());
    apiList<PoRow>(`/purchase-orders?${params.toString()}`)
      .then((r) => {
        setPos(r.rows);
        setPoTotal(r.total);
        poSelection.clear(); // новая страница — старый выбор не мутируем вслепую
      })
      .catch(() => { setPos([]); setPoTotal(0); });
  }, [poPage, poPageSize, poSearch]);

  useEffect(() => {
    const t = setTimeout(loadPos, poSearch ? 300 : 0);
    return () => clearTimeout(t);
  }, [loadPos, poSearch]);

  function reloadOrders() {
    loadPos();
    apiList<PrRow>("/procurement-requests?page_size=50").then((r) => setPrs(r.rows)).catch(() => {});
  }

  /** P1-2: легальный путь заявки DRAFT → IN_REVIEW → APPROVED (state machine PROCUREMENT_REQUEST).
   *  APPROVED — единственный статус, из которого backend разрешает place-order. */
  async function transitionPr(pr: PrRow, toStatus: "IN_REVIEW" | "APPROVED") {
    setPrBusy(pr.id);
    try {
      await api(`/procurement-requests/${pr.id}`, { method: "PATCH", body: { status: toStatus } });
      toast({
        title: toStatus === "APPROVED"
          ? `Заявка ${pr.number} согласована`
          : `Заявка ${pr.number} отправлена на согласование`,
        description: toStatus === "APPROVED"
          ? "Теперь по заявке можно разместить заказ поставщику."
          : "Размещение заказа возможно после согласования (право procurement.approve).",
      });
      reloadOrders();
    } catch (e) {
      toast({
        title: "Не удалось изменить статус заявки",
        description: e instanceof Error ? e.message : undefined,
        variant: "destructive",
      });
    } finally {
      setPrBusy(null);
    }
  }

  useEffect(() => {
    // R-06-048: заказы грузит loadPos (серверный пейджинг/поиск); здесь — справочники
    apiList<PrRow>("/procurement-requests?page_size=50").then((r) => setPrs(r.rows)).catch(() => setPrs([]));
    apiList<{ id: string; name: string }>("/suppliers?page_size=50").then((r) => {
      const map: Record<string, { name: string }> = {};
      r.rows.forEach((s) => (map[s.id] = s));
      setSuppliers(map);
      setSupplierList(r.rows);
    }).catch(() => {});
  }, []);

  // Список проектов для расчёта потребности — только при праве на закупки
  useEffect(() => {
    if (!canProcurement) return;
    apiList<ProjectLite>("/projects?page_size=100").then((r) => setProjects(r.rows)).catch(() => setProjects([]));
  }, [canProcurement]);

  // R-06-058: deep link #/purchase-orders/<id> — открыть карточку, если заказ загружен;
  // иначе точечный GET (PoCard = PoRow по полям) и вставка в список; 404 — честный тост.
  const handledPoRef = useRef<string | null>(null);
  useEffect(() => {
    if (!openPoId) { handledPoRef.current = null; return; }
    if (handledPoRef.current === openPoId) return;
    const inList = pos?.find((p) => p.id === openPoId);
    if (inList) {
      handledPoRef.current = openPoId;
      setDetailsFor(inList);
      return;
    }
    if (pos === null) return; // список ещё грузится — не фейкаем 404
    let alive = true;
    api<PoRow>(`/purchase-orders/${openPoId}`)
      .then((row) => {
        if (!alive) return;
        handledPoRef.current = openPoId;
        setPos((prev) => (prev?.some((p) => p.id === row.id) ? prev : [row, ...(prev ?? [])]));
        setDetailsFor(row);
      })
      .catch(() => {
        if (alive) toast({ title: "Заказ по ссылке не найден", description: "Возможно, он удалён или нет права procurement.read", variant: "destructive" });
      });
    return () => { alive = false; };
  }, [openPoId, pos, toast]);

  // R-06-062: намерение создания из глобального меню. PR — диалог есть; PO честно:
  // заказ создаётся из согласованной заявки («Разместить заказ»), отдельного диалога нет.
  useEffect(() => {
    if (!createIntent) return;
    if (createIntent.kind === "pr") {
      if (canProcurementCreate) setCreatePrOpen(true);
      else toast({ title: "Нет права procurement.create", description: "Создание заявок недоступно вашей роли", variant: "destructive" });
    } else {
      toast({
        title: "Заказ поставщику создаётся из заявки",
        description: "Выберите согласованную заявку (APPROVED) и нажмите «Разместить заказ».",
      });
    }
    onIntentHandled?.();
  }, [createIntent]);

  /** R-06-048: bulk для заказов — безопасный минимум (экспорт выбранных в CSV). */
  const poBulkActions: BulkAction<PoRow>[] = [
    {
      id: "export-selected",
      label: "Экспорт выбранного",
      icon: Download,
      run: (clearSelection) => {
        if (poSelection.count === 0) return;
        exportRowsCsv(poSelection.selectedRows, PO_CSV_COLUMNS, "purchase-orders-selected.csv");
        toast({ title: `Экспортировано строк: ${poSelection.count}`, description: "purchase-orders-selected.csv" });
        clearSelection();
      },
    },
  ];

  async function openCompare(pr: PrRow) {
    try {
      const rows = await api<CompareRow[]>(`/procurement-requests/${pr.id}/compare-suppliers`);
      setCompare({ pr, rows: Array.isArray(rows) ? rows : [] });
    } catch { /* ignore */ }
  }

  async function loadDemand(pid: string) {
    setProjectId(pid);
    setDemand(null);
    setDemandLoading(true);
    try {
      // P0-5: recalculate — полный пересчёт покрытия + синхронизация Issues/Risks на backend
      const res = await api<{ rows: DemandRow[]; issues?: { created?: unknown[]; updated?: unknown[] } }>(
        `/projects/${pid}/demand/recalculate`,
        { method: "POST" },
      );
      setDemand(Array.isArray(res?.rows) ? res.rows : []);
    } catch {
      // Деградация: чистый расчёт без побочных эффектов (старый GET-эндпоинт)
      try {
        const rows = await api<DemandRow[]>(`/projects/${pid}/demand`);
        setDemand(Array.isArray(rows) ? rows : []);
      } catch {
        setDemand([]);
      }
    } finally {
      setDemandLoading(false);
    }
  }

  async function toggleQuotes(pr: PrRow) {
    if (expandedPr === pr.id) {
      setExpandedPr(null);
      setQuotes(null);
      return;
    }
    setExpandedPr(pr.id);
    setQuotes(null);
    setQuotesLoading(true);
    try {
      const rows = await api<SupplierQuoteRow[]>(`/procurement-requests/${pr.id}/supplier-quotes`);
      setQuotes(Array.isArray(rows) ? rows : []);
    } catch {
      setQuotes([]);
    } finally {
      setQuotesLoading(false);
    }
  }

  async function openQuoteForm(pr: PrRow) {
    setQuoteFormFor(pr);
    setQSupplier(""); setQDeliveryDays(""); setQPayment("");
    try {
      const rows = await api<{ id: string; name: string; quantity: number; planned_price: number | null }[]>(`/procurement-requests/${pr.id}/items`);
      setQItems((Array.isArray(rows) ? rows : []).map((r) => ({
        id: r.id, name: r.name, quantity: String(r.quantity),
        unit_price: r.planned_price != null ? String(r.planned_price) : "",
      })));
    } catch {
      setQItems([]);
    }
  }

  async function submitSupplierQuote() {
    if (!quoteFormFor) return;
    if (!qSupplier) { toast({ title: "Выберите поставщика", variant: "destructive" }); return; }
    setQBusy(true);
    try {
      await api(`/procurement-requests/${quoteFormFor.id}/supplier-quotes`, {
        method: "POST",
        body: {
          supplier_id: qSupplier,
          status: "RECEIVED",
          delivery_days: qDeliveryDays.trim() !== "" ? Number(qDeliveryDays) : null,
          payment_terms: qPayment.trim() || null,
          items: qItems
            .filter((it) => it.unit_price.trim() !== "")
            .map((it) => ({
              procurement_request_item_id: it.id,
              description: it.name,
              quantity: Number(it.quantity) > 0 ? Number(it.quantity) : 1,
              unit_price: Number(it.unit_price),
            })),
        },
      });
      toast({ title: "Предложение внесено", description: "Появится в сравнении поставщиков." });
      setQuoteFormFor(null);
      const pr = quoteFormFor;
      const rows = await api<SupplierQuoteRow[]>(`/procurement-requests/${pr.id}/supplier-quotes`);
      setQuotes(Array.isArray(rows) ? rows : []);
    } catch (e) {
      toast({ title: "Не удалось внести предложение", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally { setQBusy(false); }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Закупки</h1>
          <p className="text-sm text-zinc-500">Заявки, заказы поставщикам, сравнение предложений с рекомендацией AI</p>
        </div>
        <ExportButton resource="purchase-orders" me={me} />
      </div>
      <ProcurementCounters prs={prs} pos={pos} />

      {compare && (
        <Card className="border-sky-200">
          <CardHeader>
            <CardTitle className="text-base">Сравнение поставщиков: {compare.pr.number}</CardTitle>
            <CardDescription>Рекомендация AI — не решение: финальный выбор за закупщиком</CardDescription>
          </CardHeader>
          <CardContent>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Поставщик</TableHead>
                  <TableHead className="text-right">Сумма</TableHead>
                  <TableHead className="text-right">Срок, дней</TableHead>
                  <TableHead>Оплата</TableHead>
                  <TableHead>Статус</TableHead>
                  <TableHead>AI-комментарий</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {compare.rows.map((r, i) => (
                  <TableRow key={i}>
                    <TableCell className="font-medium">{suppliers[r.supplier_id ?? ""]?.name ?? r.supplier_name ?? r.supplier ?? "—"}{r.is_cheapest ? <Badge variant="outline" className="ml-1.5">дешевле</Badge> : null}{r.is_fastest ? <Badge variant="outline" className="ml-1">быстрее</Badge> : null}</TableCell>
                    <TableCell className="text-right">{fmtMoney(r.total)}</TableCell>
                    <TableCell className="text-right">{r.delivery_days ?? "—"}</TableCell>
                    <TableCell className="text-xs text-zinc-500">{r.payment_terms ?? "—"}</TableCell>
                    <TableCell><Badge variant="outline" className={toneBadge(r.status)}>{statusLabel(r.status)}</Badge></TableCell>
                    <TableCell className="max-w-xs text-xs text-zinc-500">{r.ai_comment}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      )}

      {/* Потребность проекта (P0-5): полный цикл REQUIRED → STOCK → ORDERED → CONFIRMED → EXPECTED → RECEIVED → GAP */}
      {canProcurement && (
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base"><PackageSearch className="h-4 w-4" /> Потребность проекта</CardTitle>
            <CardDescription>
              Требуется → Склад → Заказано → Подтверждено → В пути → Получено. Дефицит = требуется − (доступный склад + получено + на приёмке + в пути). Статус и риск остановки считает backend. Клик по строке — цепочка покрытия и источники чисел.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            {projects && projects.length === 0 ? (
              <p className="text-sm text-zinc-500">Проектов пока нет — потребность появится после создания проекта и утверждения спецификации.</p>
            ) : (
              <Select value={projectId} onValueChange={loadDemand}>
                <SelectTrigger className="max-w-md" aria-label="Проект для расчёта потребности">
                  <SelectValue placeholder="Выберите проект" />
                </SelectTrigger>
                <SelectContent className="max-h-72">
                  {projects?.map((p) => (
                    <SelectItem key={p.id} value={p.id}>{p.number ? `${p.number} — ${p.name}` : p.name}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            )}
            {projectId && demandLoading && <Skeleton className="h-32" />}
            {projectId && !demandLoading && demand && demand.length === 0 && (
              <p className="text-sm text-zinc-500">В утверждённой спецификации проекта нет позиций оборудования — потребность не рассчитывается.</p>
            )}
            {projectId && !demandLoading && demand && demand.length > 0 && (
              <div className="max-h-96 overflow-y-auto overflow-x-auto rounded-lg border">
                <Table className="min-w-[860px]">
                  <TableHeader>
                    <TableRow>
                      <TableHead>Позиция</TableHead>
                      <TableHead className="text-right">Требуется</TableHead>
                      <TableHead className="text-right">Склад</TableHead>
                      <TableHead className="text-right">Заказано</TableHead>
                      <TableHead className="text-right">Подтв.</TableHead>
                      <TableHead className="text-right">В пути</TableHead>
                      <TableHead className="text-right">Получено</TableHead>
                      <TableHead className="text-right">Дефицит</TableHead>
                      <TableHead>Статус</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {demand.map((d) => {
                      // RISK-флаги перевешивают объёмную классификацию (семантика backend)
                      const st = demandStatusBadge(d.risk_flags?.length ? "RISK" : d.row_status);
                      return (
                        <TableRow
                          key={d.equipment_id}
                          className="cursor-pointer hover:bg-zinc-50"
                          onClick={() => { setDemandDetail(d); setDetailOpen(true); }}
                          aria-label={`Цепочка покрытия: ${d.name}`}
                        >
                          <TableCell>
                            <div className="text-sm font-medium">{d.name}</div>
                            {d.part_number && <div className="text-xs text-zinc-400">{d.part_number}</div>}
                          </TableCell>
                          <TableCell className="text-right">{fmtNum(d.required)}</TableCell>
                          <TableCell className="text-right">
                            {fmtNum(d.available)}
                            {d.reserved > 0 && <div className="text-xs text-zinc-400">резерв {fmtNum(d.reserved)}</div>}
                          </TableCell>
                          <TableCell className="text-right">{fmtNum(d.ordered)}</TableCell>
                          <TableCell className="text-right">{fmtNum(d.confirmed)}</TableCell>
                          <TableCell className="text-right">{fmtNum(d.expected)}</TableCell>
                          <TableCell className="text-right">
                            {fmtNum(d.received)}
                            {d.received_pending > 0 && (
                              <div className="text-xs text-zinc-400">ещё {fmtNum(d.received_pending)} на приёмке</div>
                            )}
                          </TableCell>
                          <TableCell className="text-right">
                            {d.gap > 0 ? (
                              <Badge
                                variant="outline"
                                className={d.gap >= d.required
                                  ? "border-red-200 bg-red-50 text-red-700"
                                  : "border-amber-200 bg-amber-50 text-amber-700"}
                              >
                                {fmtNum(d.gap)}
                              </Badge>
                            ) : (
                              <span className="text-zinc-400">0</span>
                            )}
                          </TableCell>
                          <TableCell>
                            <Badge variant="outline" className={st.cls}>{st.label}</Badge>
                          </TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
              </div>
            )}
            {!projectId && projects && projects.length > 0 && (
              <p className="text-sm text-zinc-400">Выберите проект, чтобы рассчитать потребность по утверждённой спецификации.</p>
            )}
          </CardContent>
        </Card>
      )}

      <Card>
        <CardHeader className="flex flex-row items-center justify-between space-y-0">
          <CardTitle className="text-base">Заявки на закупку</CardTitle>
          {canProcurementCreate && (
            <Button size="sm" onClick={() => setCreatePrOpen(true)} aria-label="Создать заявку на закупку">
              <Plus className="mr-1.5 h-4 w-4" /> Создать заявку
            </Button>
          )}
        </CardHeader>
        <CardContent className="space-y-3">
          {!prs && <Skeleton className="h-24" />}
          {prs?.map((pr) => (
            <div key={pr.id} className="rounded-lg border p-3">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <span className="font-medium">{pr.number}</span>
                  <span className="ml-2 text-xs text-zinc-500">требуется к {fmtDate(pr.required_date)}</span>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  {pr.priority === "HIGH" && <Badge variant="outline" className="border-orange-200 text-orange-700">Высокий</Badge>}
                  <Badge variant="outline" className={toneBadge(pr.status)}>{statusLabel(pr.status)}</Badge>
                  {canProcurement && (
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => toggleQuotes(pr)}
                      aria-label={`Предложения поставщиков по заявке ${pr.number}`}
                    >
                      Предложения поставщиков
                    </Button>
                  )}
                  {canProcurement && (
                    <Button size="sm" variant="secondary" onClick={() => openCompare(pr)}>Сравнить поставщиков</Button>
                  )}
                  {canProcurementUpdate && pr.status === "DRAFT" && (
                    <Button size="sm" variant="secondary" disabled={prBusy === pr.id}
                            onClick={() => transitionPr(pr, "IN_REVIEW")}
                            aria-label={`Отправить заявку ${pr.number} на согласование`}>
                      {prBusy === pr.id ? <Loader2 className="mr-1.5 h-4 w-4 animate-spin" /> : <FileCheck2 className="mr-1.5 h-4 w-4" />}
                      На согласование
                    </Button>
                  )}
                  {canProcurementApprove && pr.status === "IN_REVIEW" && (
                    <Button size="sm" variant="secondary" disabled={prBusy === pr.id}
                            onClick={() => transitionPr(pr, "APPROVED")}
                            aria-label={`Согласовать заявку ${pr.number}`}>
                      {prBusy === pr.id ? <Loader2 className="mr-1.5 h-4 w-4 animate-spin" /> : <ShieldCheck className="mr-1.5 h-4 w-4" />}
                      Согласовать
                    </Button>
                  )}
                  {canProcurementCreate && pr.status === "APPROVED" && (
                    <Button size="sm" onClick={() => setPlaceFor(pr)} aria-label={`Разместить заказ по заявке ${pr.number}`}>
                      <ShoppingCart className="mr-1.5 h-4 w-4" /> Разместить заказ
                    </Button>
                  )}
                </div>
              </div>
              {/* КП поставщиков по заявке (GET /procurement-requests/{id}/supplier-quotes) */}
              {expandedPr === pr.id && (
                <div className="mt-3 rounded-md bg-zinc-50 p-3">
                  {quotesLoading && <Skeleton className="h-16" />}
                  {!quotesLoading && quotes && quotes.length === 0 && (
                    <p className="text-sm text-zinc-500">Предложений нет — внесите предложения поставщиков по этой заявке.</p>
                  )}
                  {!quotesLoading && quotes && quotes.length > 0 && (
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Поставщик</TableHead>
                          <TableHead className="text-right">Сумма</TableHead>
                          <TableHead className="text-right">Срок, дней</TableHead>
                          <TableHead>Оплата</TableHead>
                          <TableHead>Статус</TableHead>
                          <TableHead>AI-комментарий</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {quotes.map((q) => (
                          <TableRow key={q.id}>
                            <TableCell className="font-medium">{suppliers[q.supplier_id]?.name ?? "—"}</TableCell>
                            <TableCell className="text-right">{fmtMoney(q.total, q.currency || "RUB")}</TableCell>
                            <TableCell className="text-right">{q.delivery_days ?? "—"}</TableCell>
                            <TableCell className="text-xs text-zinc-500">{q.payment_terms ?? "—"}</TableCell>
                            <TableCell><Badge variant="outline" className={toneBadge(q.status)}>{statusLabel(q.status)}</Badge></TableCell>
                            <TableCell className="max-w-xs text-xs text-zinc-500">{q.ai_comment ?? "—"}</TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  )}
                  <p className="mt-2 text-xs text-zinc-400">AI-комментарий — рекомендация, финальный выбор за закупщиком. Полное сравнение — кнопка «Сравнить поставщиков».</p>
                  {canProcurementCreate && (
                    <div className="mt-3">
                      <Button type="button" size="sm" variant="outline"
                              aria-label={`Внести предложение поставщика по заявке ${pr.number}`}
                              onClick={() => void openQuoteForm(pr)}>
                        <Plus className="mr-1.5 h-4 w-4" /> Внести предложение поставщика
                      </Button>
                    </div>
                  )}
                  {quoteFormFor?.id === pr.id && (
                    <div className="mt-3 space-y-3 rounded-lg border bg-white p-3">
                      <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                        <div>
                          <Label className="text-xs">Поставщик *</Label>
                          <Select value={qSupplier} onValueChange={setQSupplier}>
                            <SelectTrigger aria-label="Поставщик предложения" className="w-full">
                              <SelectValue placeholder="Выберите поставщика" />
                            </SelectTrigger>
                            <SelectContent>
                              {supplierList.map((s) => (
                                <SelectItem key={s.id} value={s.id}>{s.name}</SelectItem>
                              ))}
                            </SelectContent>
                          </Select>
                        </div>
                        <div>
                          <Label className="text-xs">Срок, дней</Label>
                          <Input value={qDeliveryDays} onChange={(e) => setQDeliveryDays(e.target.value)}
                                 inputMode="numeric" aria-label="Срок поставки, дней" placeholder="например 14" />
                        </div>
                        <div>
                          <Label className="text-xs">Условия оплаты</Label>
                          <Input value={qPayment} onChange={(e) => setQPayment(e.target.value)}
                                 aria-label="Условия оплаты" placeholder="Предоплата 50%" />
                        </div>
                      </div>
                      <div className="space-y-1.5">
                        <Label className="text-xs">Цены по позициям заявки (оставьте пустым — позиция не входит в предложение)</Label>
                        {qItems.map((it, idx) => (
                          <div key={it.id} className="grid grid-cols-6 items-center gap-2 text-sm">
                            <span className="col-span-3 truncate" title={it.name}>{idx + 1}. {it.name}</span>
                            <Input aria-label={`Количество ${it.name}`} value={it.quantity}
                                   onChange={(e) => setQItems((prev) => prev.map((p, pi) => pi === idx ? { ...p, quantity: e.target.value } : p))}
                                   inputMode="decimal" className="h-8" />
                            <Input aria-label={`Цена ${it.name}`} value={it.unit_price}
                                   onChange={(e) => setQItems((prev) => prev.map((p, pi) => pi === idx ? { ...p, unit_price: e.target.value } : p))}
                                   inputMode="decimal" className="h-8" placeholder="Цена" />
                            <span className="text-right text-xs text-zinc-400">₽/ед</span>
                          </div>
                        ))}
                      </div>
                      <div className="flex gap-2">
                        <Button type="button" size="sm" disabled={qBusy}
                                onClick={() => void submitSupplierQuote()}>
                          {qBusy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Сохранить предложение
                        </Button>
                        <Button type="button" size="sm" variant="outline" disabled={qBusy} onClick={() => setQuoteFormFor(null)}>Отмена</Button>
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          ))}
          {prs && prs.length === 0 && (
            <div className="py-4 text-center text-sm text-zinc-400">
              Заявок нет. Нажмите «Создать заявку» — выберите проект и позиции (удобно из расчёта
              «Потребность проекта» выше), затем согласуйте заявку и разместите заказ поставщику.
            </div>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Заказы поставщикам</CardTitle>
          <CardDescription>Дальше по заказу регистрируется поставка — кнопка «Поставка» или раздел «Поставки»</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          {/* R-06-048: тулбар — поиск, выбор колонок, bulk-панель (при выборе строк) */}
          <DataTableToolbar
            columns={[
              { key: "number", label: "Номер" },
              { key: "supplier", label: "Поставщик" },
              { key: "order_date", label: "Заказ" },
              { key: "expected", label: "Ожидание" },
              { key: "status", label: "Статус" },
              { key: "total", label: "Сумма" },
              { key: "delivery", label: "Поставка" },
            ]}
            visible={poColumns}
            onToggleColumn={togglePoColumn}
            searchValue={poSearch}
            onSearchChange={(v) => { setPoSearch(v); setPoPage(1); }}
            searchPlaceholder="Поиск по номеру заказа…"
            searchLabel="Поиск заказов"
            selectedCount={poSelection.count}
            unitLabel="заказов"
            bulkActions={poBulkActions}
            bulkBusy={poBulkBusy}
            onClearSelection={poSelection.clear}
          />
          {/* R-06-045: таблица ≥640px; ниже — карточки заказов на мобильном (без горизонтального скролла на 390px) */}
          <div className="hidden overflow-x-auto sm:block">
            <div className="min-w-[760px]">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-10">
                      <SelectionHeaderCheckbox
                        checked={poSelection.allVisibleSelected}
                        indeterminate={poSelection.someVisibleSelected}
                        onToggle={poSelection.toggleAllVisible}
                        label="Выбрать все заказы на странице"
                      />
                    </TableHead>
                    {poColumns.has("number") && <TableHead>Номер</TableHead>}
                    {poColumns.has("supplier") && <TableHead>Поставщик</TableHead>}
                    {poColumns.has("order_date") && <TableHead>Заказ</TableHead>}
                    {poColumns.has("expected") && <TableHead>Ожидание</TableHead>}
                    {poColumns.has("status") && <TableHead>Статус</TableHead>}
                    {poColumns.has("total") && <TableHead className="text-right">Сумма</TableHead>}
                    {poColumns.has("delivery") && <TableHead className="w-24 text-right">Поставка</TableHead>}
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {pos?.map((po) => (
                    <TableRow key={po.id}>
                      <TableCell>
                        <SelectionCellCheckbox
                          checked={poSelection.isSelected(po.id)}
                          onToggle={() => poSelection.toggle(po.id, !poSelection.isSelected(po.id))}
                          rowLabel={po.number}
                        />
                      </TableCell>
                      {poColumns.has("number") && (
                        <TableCell>
                          <button
                            type="button"
                            className="text-left font-medium underline-offset-2 hover:underline"
                            onClick={() => { setDetailsFor(po); replaceObjectHash("purchase-orders", po.id); }}
                            aria-label={`Открыть карточку заказа ${po.number}`}
                          >
                            {po.number}
                          </button>
                        </TableCell>
                      )}
                      {poColumns.has("supplier") && <TableCell className="text-zinc-500">{suppliers[po.supplier_id]?.name ?? "—"}</TableCell>}
                      {poColumns.has("order_date") && <TableCell>{fmtDate(po.order_date)}</TableCell>}
                      {poColumns.has("expected") && <TableCell>{fmtDate(po.expected_delivery_date)}</TableCell>}
                      {poColumns.has("status") && <TableCell><Badge variant="outline" className={toneBadge(po.status)}>{statusLabel(po.status)}</Badge></TableCell>}
                      {poColumns.has("total") && <TableCell className="text-right font-medium">{fmtMoney(po.total)}</TableCell>}
                      {poColumns.has("delivery") && (
                        <TableCell className="text-right">
                          {canProcurementCreate && !["RECEIVED", "CLOSED", "CANCELLED"].includes(po.status) && (
                            <Button size="sm" variant="secondary" onClick={() => setDeliveryFor(po)} aria-label={`Зарегистрировать поставку по заказу ${po.number}`}>
                              <Truck className="mr-1.5 h-4 w-4" /> Поставка
                            </Button>
                          )}
                        </TableCell>
                      )}
                    </TableRow>
                  ))}
                  {pos && pos.length === 0 && (
                    <TableRow><TableCell colSpan={8} className="py-4 text-center text-sm text-zinc-400">
                      {poSearch ? `По «${poSearch}» ничего не найдено` : "Заказов нет — они создаются кнопкой «Разместить заказ» по заявке"}
                    </TableCell></TableRow>
                  )}
                </TableBody>
              </Table>
            </div>
          </div>
          {/* R-06-045: карточки заказов поставщикам на мобильном (<640px); кнопка ≥44px */}
          <div className="space-y-2 sm:hidden">
            {pos && pos.length === 0 && (
              <p className="py-4 text-center text-sm text-zinc-400">
                {poSearch ? `По «${poSearch}» ничего не найдено` : "Заказов нет — они создаются кнопкой «Разместить заказ» по заявке"}
              </p>
            )}
            {pos?.map((po) => (
              <div key={po.id} className="rounded-lg border p-3">
                <div className="flex items-center gap-2">
                  <button type="button" className="min-w-0 flex-1 text-left font-medium underline-offset-2 hover:underline"
                          onClick={() => { setDetailsFor(po); replaceObjectHash("purchase-orders", po.id); }}
                          aria-label={`Открыть карточку заказа ${po.number}`}>
                    {po.number}
                  </button>
                  <Badge variant="outline" className={toneBadge(po.status)}>{statusLabel(po.status)}</Badge>
                </div>
                <div className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-xs text-zinc-500">
                  <span className="font-medium text-zinc-700">{suppliers[po.supplier_id]?.name ?? "—"}</span>
                  <span>{fmtMoney(po.total)}</span>
                  <span>заказ {fmtDate(po.order_date)}</span>
                  <span>ожидание {fmtDate(po.expected_delivery_date)}</span>
                </div>
                {canProcurementCreate && !["RECEIVED", "CLOSED", "CANCELLED"].includes(po.status) && (
                  <div className="mt-2">
                    <Button size="sm" variant="secondary" className="min-h-11" onClick={() => setDeliveryFor(po)}
                            aria-label={`Зарегистрировать поставку по заказу ${po.number}`}>
                      <Truck className="mr-1.5 h-4 w-4" /> Зарегистрировать поставку
                    </Button>
                  </div>
                )}
              </div>
            ))}
          </div>
          {/* R-06-048: серверный пейджинг (page/page_size) */}
          <PaginationBar
            page={poPage}
            pageSize={poPageSize}
            total={poTotal}
            onPage={(p) => { setPoPage(p); poSelection.clear(); }}
            onPageSize={(s) => { setPoPageSize(s); setPoPage(1); poSelection.clear(); }}
          />
        </CardContent>
      </Card>

      {createPrOpen && (
        <CreateRequestDialog
          projects={projects ?? []}
          defaultProjectId={projectId}
          demand={demand}
          onClose={() => setCreatePrOpen(false)}
          onCreated={() => { setCreatePrOpen(false); reloadOrders(); }}
        />
      )}
      {placeFor && (
        <PlaceOrderDialog
          pr={placeFor}
          suppliers={supplierList}
          onClose={() => setPlaceFor(null)}
          onPlaced={() => { setPlaceFor(null); reloadOrders(); }}
        />
      )}
      {deliveryFor && (
        <RegisterDeliveryDialog
          orders={pos ?? []}
          preselectedOrderId={deliveryFor.id}
          onClose={() => setDeliveryFor(null)}
          onDone={() => { setDeliveryFor(null); reloadOrders(); }}
        />
      )}
      {detailsFor && (
        <PoDetailsDialog
          po={detailsFor}
          suppliers={suppliers}
          projects={projects ?? []}
          canUpdate={canProcurementUpdate}
          canApprove={canProcurementApprove}
          onClose={() => { setDetailsFor(null); replaceObjectHash("purchase-orders", null); }}
          onChanged={reloadOrders}
        />
      )}
      {/* Drill-down строки потребности (P0-5) */}
      <DemandDetailDrawer
        row={demandDetail}
        open={detailOpen}
        onClose={() => setDetailOpen(false)}
      />
    </div>
  );
}

/* ---------- PO Lifecycle (roadmap §18): карточка заказа и переходы статуса ---------- */

/** Карточка заказа: связи (PR/проект — только подтверждённые сервером), позиции с
 *  покрытием поставками, сверка D-10 и переходы статуса через
 *  POST /purchase-orders/{id}/transition (procurement.update; APPROVAL→SENT — ещё
 *  и procurement.approve). Никаких локальных изменений статуса: только сервер. */
function PoDetailsDialog({ po, suppliers, projects, canUpdate, canApprove, onClose, onChanged }: {
  po: PoRow;
  suppliers: Record<string, { name: string }>;
  projects: ProjectLite[];
  canUpdate: boolean;
  canApprove: boolean;
  onClose: () => void;
  onChanged: () => void;
}) {
  const { toast } = useToast();
  const [card, setCard] = useState<PoCard | null>(null);
  const [items, setItems] = useState<PoItemRow[] | null>(null);
  const [tc, setTc] = useState<PoTotalCheck | null>(null);
  const [pr, setPr] = useState<PoPrCard | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [reloadKey, setReloadKey] = useState(0);
  const [confirmTo, setConfirmTo] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    async function load() {
      try {
        const [c, it, chk] = await Promise.all([
          api<PoCard>(`/purchase-orders/${po.id}`),
          api<PoItemRow[]>(`/purchase-orders/${po.id}/items`),
          api<PoTotalCheck>(`/purchase-orders/${po.id}/total-check`),
        ]);
        if (!alive) return;
        setCard(c);
        setItems(it);
        setTc(chk);
        if (c.procurement_request_id) {
          try {
            const prCard = await api<PoPrCard>(`/procurement-requests/${c.procurement_request_id}`);
            if (alive) setPr(prCard);
          } catch {
            if (alive) setPr(null);
          }
        } else if (alive) {
          setPr(null);
        }
      } catch (e) {
        if (alive) setErr(e instanceof Error ? e.message : "Не удалось загрузить данные заказа");
      }
    }
    load();
    return () => { alive = false; };
  }, [po.id, reloadKey]);

  const status = card?.status ?? po.status;
  const targets = PO_TRANSITIONS[status] ?? [];
  const showApproveNote = targets.includes("SENT") && !canApprove;
  const supplierName = suppliers[po.supplier_id]?.name ?? "—";
  const projectName = projects.find((p) => p.id === (card?.project_id ?? po.project_id))?.name;
  const unlinkedSpec = (items ?? []).filter((i) => !i.specification_item_id).length;

  async function doTransition(to: string) {
    setBusy(true);
    setErr("");
    try {
      await api(`/purchase-orders/${po.id}/transition`, { method: "POST", body: { to_status: to } });
      toast({
        title: `Заказ ${card?.number ?? po.number}: ${statusLabel(to).toLowerCase()}`,
        description: "Статус обновлён сервером; производные обязательства (COMMITTED) пересчитаны автоматически.",
      });
      setConfirmTo(null);
      setReloadKey((k) => k + 1);
      onChanged();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Ошибка перехода статуса");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(o) => { if (!busy && o === false) onClose(); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle className="flex flex-wrap items-center gap-2">
            Заказ {card?.number ?? po.number}
            <Badge variant="outline" className={toneBadge(status)}>{statusLabel(status)}</Badge>
            {/* R-06-058: пообъектная ссылка #/purchase-orders/<id> */}
            <CopyLinkButton entity="purchase-orders" id={po.id} label="Заказ" />
          </DialogTitle>
          <DialogDescription>
            Поставщик: {supplierName} · Дата заказа: {fmtDate(card?.order_date ?? po.order_date)} · Ожидание: {fmtDate(card?.expected_delivery_date ?? po.expected_delivery_date)}
          </DialogDescription>
        </DialogHeader>

        {err && <p role="alert" className="text-sm text-red-600">{err}</p>}

        {/* Подтверждённые связи: проект и заявка-источник */}
        <div className="grid gap-1.5 text-sm sm:grid-cols-2">
          <div>
            Проект:{" "}
            <span className="font-medium">
              {projectName ?? (card?.project_id ? `id ${card.project_id.slice(0, 8)}…` : "не указан")}
            </span>
          </div>
          <div>
            Заявка:{" "}
            {card?.procurement_request_id ? (
              pr ? (
                <span className="font-medium">{pr.number} ({statusLabel(pr.status)})</span>
              ) : (
                <span className="text-zinc-500">подтверждена (id {card.procurement_request_id.slice(0, 8)}…)</span>
              )
            ) : (
              "—"
            )}
          </div>
        </div>

        {/* Предупреждение о расхождении сумм (финансовый канон D-10) */}
        {tc?.total_mismatch && (
          <Alert className="border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-200">
            <AlertDescription>
              Расхождение сумм: заголовок {fmtMoney(tc.po_total)} ≠ Σ позиций {fmtMoney(tc.items_total)} (Δ {fmtMoney(tc.total_difference)}).
              Источник истины — решение владельца (D-10); данные не исправляются автоматически.
            </AlertDescription>
          </Alert>
        )}
        {/* Неподтверждённые связи со спецификацией */}
        {items && items.length > 0 && unlinkedSpec > 0 && (
          <p className="text-xs text-amber-700 dark:text-amber-400">
            {unlinkedSpec} из {items.length} позиций без явной связи с позицией спецификации — связь подтверждается при приёмке поставки (карточка поставки, «Подтвердить связь»).
          </p>
        )}

        {/* Позиции и фактическое покрытие поставками */}
        {items === null ? (
          <Skeleton className="h-24 w-full" />
        ) : items.length === 0 ? (
          <p className="text-sm text-zinc-500">У заказа нет позиций — позиции создаются при размещении заказа по заявке.</p>
        ) : (
          <div className="max-h-56 overflow-auto rounded-lg border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Позиция</TableHead>
                  <TableHead className="text-right">Заказано</TableHead>
                  <TableHead className="text-right">Принято</TableHead>
                  <TableHead className="text-right">Осталось</TableHead>
                  <TableHead className="text-right">Цена</TableHead>
                  <TableHead className="text-right">Сумма</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {items.map((i) => (
                  <TableRow key={i.id}>
                    <TableCell className="max-w-44 truncate" title={i.name}>
                      {i.name}
                      {i.part_number ? <span className="block text-xs text-zinc-400">{i.part_number}</span> : null}
                    </TableCell>
                    <TableCell className="text-right">{fmtNum(i.quantity)}</TableCell>
                    <TableCell className="text-right">{fmtNum(i.received_quantity)}</TableCell>
                    <TableCell className="text-right">{fmtNum(i.remaining)}</TableCell>
                    <TableCell className="text-right">{fmtMoney(i.unit_price)}</TableCell>
                    <TableCell className="text-right">{fmtMoney(i.quantity * i.unit_price)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        )}
        {tc && (
          <p className="text-xs text-zinc-500">
            Σ позиций: {fmtMoney(tc.items_total)} · Заголовок заказа: {fmtMoney(tc.po_total)}
            {items && items.length === 0 ? " · заказ без позиций не проверяется (канон)" : ""}
          </p>
        )}

        {/* Действия по статусу: только разрешённые сервером переходы */}
        <div className="space-y-2 border-t pt-3">
          <p className="text-sm font-medium">Действия по заказу</p>
          {!canUpdate ? (
            <p className="text-xs text-zinc-500">
              Доступен просмотр; для смены статуса требуется право procurement.update (владелец, администратор или менеджер закупок).
            </p>
          ) : PO_TERMINAL.has(status) ? (
            <p className="text-xs text-zinc-500">Терминальный статус ({statusLabel(status)}) — переходы недоступны.</p>
          ) : status === "CONFIRMED" || status === "PARTIALLY_RECEIVED" ? (
            <p className="text-xs text-zinc-500">
              Статусы получения (частично получен / получено) устанавливаются автоматически при регистрации и приёмке поставок — зарегистрируйте поставку кнопкой «Поставка» или в разделе «Поставки».
            </p>
          ) : (
            <>
              <div className="flex flex-wrap gap-2">
                {targets.map((t) => {
                  const destructive = t === "CANCELLED";
                  return (
                    <Button
                      key={t}
                      size="sm"
                      variant={destructive ? "destructive" : t === "DRAFT" ? "secondary" : "default"}
                      disabled={busy}
                      onClick={() => setConfirmTo(t)}
                    >
                      {PO_TRANSITION_LABELS[t] ?? statusLabel(t)}
                    </Button>
                  );
                })}
              </div>
              {showApproveNote && (
                <p className="text-xs text-amber-700 dark:text-amber-400">
                  Переход «Отправить поставщику» требует права procurement.approve.
                </p>
              )}
            </>
          )}
          <p className="text-xs text-zinc-400">
            Машина статусов: DRAFT → REVIEW → APPROVAL → SENT → CONFIRMED → PARTIALLY_RECEIVED → RECEIVED → CLOSED (отмена — только из SENT).
          </p>
        </div>

        <DialogFooter className="flex-col gap-2 sm:flex-row">
          <Button variant="outline" onClick={onClose} disabled={busy}>Закрыть</Button>
        </DialogFooter>

        {/* Подтверждение значимого действия */}
        <AlertDialog open={confirmTo !== null} onOpenChange={(o) => { if (!o && !busy) setConfirmTo(null); }}>
          <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>
                {confirmTo ? `Подтвердите действие: ${PO_TRANSITION_LABELS[confirmTo] ?? statusLabel(confirmTo)}` : ""}
              </AlertDialogTitle>
              <AlertDialogDescription>
                {confirmTo ? poTransitionConsequence(confirmTo, fmtMoney(po.total)) : ""}
              </AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogCancel disabled={busy}>Отмена</AlertDialogCancel>
              <AlertDialogAction
                disabled={busy}
                onClick={(e) => { e.preventDefault(); if (confirmTo) doTransition(confirmTo); }}
              >
                {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Выполнить переход
              </AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      </DialogContent>
    </Dialog>
  );
}

/* ---------- Drill-down строки потребности (P0-5): цепочка, даты, риски, источники ---------- */

/** Источник потребности: строка спецификации ИЛИ заявки (sources.demand — гетерогенный список). */
function isDemandPrItem(x: DemandSourceDemandItem): x is DemandSourcePrItem {
  return "pr_number" in x;
}

/** Бейдж статуса строки потребности (row_status от backend; RISK — риск остановки проекта). */
function demandStatusBadge(rs: DemandRow["row_status"]): { label: string; cls: string } {
  switch (rs) {
    case "COVERED":
      return { label: "Покрыто", cls: "border-emerald-200 bg-emerald-50 text-emerald-700" };
    case "PARTIAL":
      return { label: "Частично", cls: "border-amber-200 bg-amber-50 text-amber-700" };
    case "OPEN":
      return { label: "Открыт", cls: "border-red-200 bg-red-50 text-red-700" };
    default:
      return { label: "⚠ Риск остановки", cls: "border-red-200 bg-red-50 text-red-700" };
  }
}

/** Цепочка покрытия: Требуется → Заказано → Подтверждено → В пути → Получено → Смонтировано.
 *  Красным выделен первый разрыв — этап со значением 0 после ненулевого (поток останавливается). */
function CoverageChain({ row }: { row: DemandRow }) {
  const steps = [
    { label: "Требуется", value: row.required },
    { label: "Заказано", value: row.ordered },
    { label: "Подтверждено", value: row.confirmed },
    { label: "В пути", value: row.expected },
    { label: "Получено", value: row.received },
    { label: "Смонтировано", value: row.installed },
  ];
  let breakIdx = -1;
  let seenPositive = false;
  steps.forEach((s, i) => {
    if (s.value > 0) seenPositive = true;
    else if (i > 0 && breakIdx === -1 && seenPositive) breakIdx = i;
  });
  return (
    <div className="flex flex-wrap items-center gap-y-1.5">
      {steps.map((s, i) => (
        <span key={s.label} className="flex items-center">
          {i > 0 && <span className="mx-1 text-zinc-300" aria-hidden>→</span>}
          <span
            className={cn(
              "min-w-16 rounded-md border px-2 py-1 text-center",
              i === breakIdx ? "border-red-200 bg-red-50" : "border-zinc-200 bg-zinc-50",
            )}
          >
            <span className="block text-[10px] uppercase tracking-wide text-zinc-500">{s.label}</span>
            <span className={cn("text-sm font-semibold", i === breakIdx ? "text-red-700" : "text-zinc-800")}>
              {fmtNum(s.value)}
            </span>
          </span>
        </span>
      ))}
    </div>
  );
}

/** Мини-таблица источников в drawer: компактная шапка, плотные строки. */
function SrcTable({ head, children }: { head: string[]; children: React.ReactNode }) {
  return (
    <div className="overflow-hidden rounded-md border">
      <Table className="text-xs">
        <TableHeader>
          <TableRow className="bg-zinc-50">
            {head.map((h) => (
              <TableHead key={h} className="h-7 px-2 text-xs">{h}</TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>{children}</TableBody>
      </Table>
    </div>
  );
}

/** Строки поставок (общая форма для «Получено» и «На приёмке»). */
function DeliverySrcRows({ rows }: { rows: DemandSourceDelivery[] }) {
  return (
    <>
      {rows.map((r) => (
        <TableRow key={r.delivery_id}>
          <TableCell className="px-2 py-1 font-medium">{r.delivery_number}</TableCell>
          <TableCell className="px-2 py-1">
            <Badge variant="outline" className={toneBadge(r.delivery_status)}>{statusLabel(r.delivery_status)}</Badge>
          </TableCell>
          <TableCell className="px-2 py-1">{fmtDate(r.delivery_date)}</TableCell>
          <TableCell className="px-2 py-1 text-right">{fmtNum(r.quantity)}</TableCell>
          <TableCell className="px-2 py-1 text-zinc-500">{r.waybill_number || "—"}</TableCell>
        </TableRow>
      ))}
    </>
  );
}

/** Drawer детализации позиции потребности (P0-5): цепочка покрытия, даты, риск-флаги, источники чисел. */
function DemandDetailDrawer({ row, open, onClose }: { row: DemandRow | null; open: boolean; onClose: () => void }) {
  const orders = row?.sources?.orders ?? [];
  const received = row?.sources?.received ?? [];
  const pending = row?.sources?.pending ?? [];
  const stock = row?.sources?.stock ?? [];
  const demandSrc = row?.sources?.demand ?? [];
  const shortages = row?.sources?.shortages ?? [];
  const issues = row?.sources?.issues ?? [];
  const hasSources = [orders, received, pending, stock, demandSrc, shortages, issues].some((a) => a.length > 0);
  const riskFlags = row?.risk_flags ?? [];
  // Опоздание ETA относительно требуемой даты (дни)
  const lateDays = row?.required_date && row?.expected_date
    ? Math.round((new Date(row.expected_date).getTime() - new Date(row.required_date).getTime()) / 86400000)
    : null;

  return (
    <Sheet open={open} onOpenChange={(o) => { if (!o) onClose(); }}>
      <SheetContent side="right" className="sm:max-w-xl">
        <SheetHeader className="pr-8">
          <SheetTitle className="text-base">{row?.name ?? "Позиция"}</SheetTitle>
          <SheetDescription className="text-xs">
            {row?.part_number ? `Артикул: ${row.part_number} · ` : ""}
            Цепочка покрытия, риски и источники каждого числа
          </SheetDescription>
        </SheetHeader>
        {row && (
          <div className="flex-1 space-y-5 overflow-y-auto px-4 pb-6">
            {/* Цепочка покрытия */}
            <section className="space-y-2">
              <h4 className="text-xs font-semibold uppercase tracking-wide text-zinc-400">Цепочка покрытия</h4>
              <CoverageChain row={row} />
              <p className="text-xs text-zinc-400">Красным — первый разрыв: этап с нулём после ненулевого значения.</p>
            </section>

            {/* Даты */}
            <section className="space-y-1.5">
              <h4 className="text-xs font-semibold uppercase tracking-wide text-zinc-400">Даты</h4>
              <div className="grid gap-1 text-sm sm:grid-cols-2">
                <div>
                  <span className="text-zinc-500">Требуется к: </span>
                  <span className="font-medium">{fmtDate(row.required_date)}</span>
                </div>
                <div>
                  <span className="text-zinc-500">Ожидается (ETA): </span>
                  <span className="font-medium">{fmtDate(row.expected_date)}</span>
                  {lateDays !== null && lateDays > 0 && (
                    <span className="ml-1 font-medium text-red-600">Опоздание {lateDays} дн.</span>
                  )}
                </div>
              </div>
            </section>

            {/* Риск-флаги (риск остановки) */}
            {riskFlags.length > 0 && (
              <section className="space-y-2">
                <h4 className="text-xs font-semibold uppercase tracking-wide text-zinc-400">Риски остановки</h4>
                {riskFlags.map((f, i) => (
                  <div
                    key={`${f.code}-${i}`}
                    className={cn(
                      "flex items-start gap-2 rounded-md border px-3 py-2 text-sm",
                      f.code === "OPEN_SHORTAGE"
                        ? "border-red-200 bg-red-50 text-red-800"
                        : "border-amber-200 bg-amber-50 text-amber-800",
                    )}
                  >
                    <span aria-hidden>⚠</span>
                    <span>{f.message}</span>
                  </div>
                ))}
              </section>
            )}

            {/* Источники чисел (каждая секция — только при наличии данных) */}
            <section className="space-y-3">
              <h4 className="text-xs font-semibold uppercase tracking-wide text-zinc-400">Источники</h4>
              {!hasSources && <p className="text-sm text-zinc-400">Нет данных</p>}
              {hasSources && (
                <div className="space-y-3">
                  {orders.length > 0 && (
                    <div className="space-y-1">
                      <h5 className="text-xs font-medium text-zinc-500">Заказы</h5>
                      <SrcTable head={["Заказ", "Поставщик", "Статус", "Кол-во", "ETA"]}>
                        {orders.map((o) => (
                          <TableRow key={o.po_id}>
                            <TableCell className="px-2 py-1 font-medium">{o.po_number}</TableCell>
                            <TableCell className="px-2 py-1">{o.supplier_name || "—"}</TableCell>
                            <TableCell className="px-2 py-1">
                              <Badge variant="outline" className={toneBadge(o.po_status)}>{statusLabel(o.po_status)}</Badge>
                            </TableCell>
                            <TableCell className="px-2 py-1 text-right">
                              {fmtNum(o.quantity)}
                              {o.received_quantity > 0 && (
                                <span className="block text-[11px] text-zinc-400">принято {fmtNum(o.received_quantity)}</span>
                              )}
                            </TableCell>
                            <TableCell className="px-2 py-1">{fmtDate(o.expected_date)}</TableCell>
                          </TableRow>
                        ))}
                      </SrcTable>
                    </div>
                  )}
                  {received.length > 0 && (
                    <div className="space-y-1">
                      <h5 className="text-xs font-medium text-zinc-500">Получено</h5>
                      <SrcTable head={["Поставка", "Статус", "Дата", "Кол-во", "ТТН"]}>
                        <DeliverySrcRows rows={received} />
                      </SrcTable>
                    </div>
                  )}
                  {pending.length > 0 && (
                    <div className="space-y-1">
                      <h5 className="text-xs font-medium text-zinc-500">На приёмке</h5>
                      <SrcTable head={["Поставка", "Статус", "Дата", "Кол-во", "ТТН"]}>
                        <DeliverySrcRows rows={pending} />
                      </SrcTable>
                    </div>
                  )}
                  {stock.length > 0 && (
                    <div className="space-y-1">
                      <h5 className="text-xs font-medium text-zinc-500">Склад</h5>
                      <SrcTable head={["Склад", "Кол-во", "Резерв"]}>
                        {stock.map((s, i) => (
                          <TableRow key={`${s.warehouse_id}-${i}`}>
                            <TableCell className="px-2 py-1 font-medium">{s.warehouse}</TableCell>
                            <TableCell className="px-2 py-1 text-right">{fmtNum(s.quantity)}</TableCell>
                            <TableCell className="px-2 py-1 text-right">{fmtNum(s.reserved)}</TableCell>
                          </TableRow>
                        ))}
                      </SrcTable>
                    </div>
                  )}
                  {demandSrc.length > 0 && (
                    <div className="space-y-1">
                      <h5 className="text-xs font-medium text-zinc-500">Потребность / заявки</h5>
                      <SrcTable head={["Источник", "Кол-во", "Требуется к"]}>
                        {demandSrc.map((x) => (
                          <TableRow key={isDemandPrItem(x) ? x.procurement_request_id : x.specification_item_id}>
                            <TableCell className="px-2 py-1">
                              {isDemandPrItem(x) ? (
                                <>
                                  <span className="font-medium">{x.pr_number}</span>
                                  <span className="block text-[11px] text-zinc-400">Заявка · {statusLabel(x.pr_status)}</span>
                                </>
                              ) : (
                                <>
                                  <span className="font-medium">{x.name}</span>
                                  {x.line_number != null && (
                                    <span className="block text-[11px] text-zinc-400">Спецификация · стр. {x.line_number}</span>
                                  )}
                                </>
                              )}
                            </TableCell>
                            <TableCell className="px-2 py-1 text-right">{fmtNum(x.quantity)}</TableCell>
                            <TableCell className="px-2 py-1">{isDemandPrItem(x) ? fmtDate(x.required_date) : "—"}</TableCell>
                          </TableRow>
                        ))}
                      </SrcTable>
                    </div>
                  )}
                  {shortages.length > 0 && (
                    <div className="space-y-1">
                      <h5 className="text-xs font-medium text-zinc-500">Недопоставки</h5>
                      <SrcTable head={["Статус", "Заказано / доставлено", "Дефицит", "Ожидается"]}>
                        {shortages.map((s) => (
                          <TableRow key={s.shortage_id}>
                            <TableCell className="px-2 py-1">
                              <Badge variant="outline" className={toneBadge(s.status)}>{statusLabel(s.status)}</Badge>
                            </TableCell>
                            <TableCell className="px-2 py-1">
                              {fmtNum(s.ordered_quantity)} / {fmtNum(s.delivered_quantity)}
                            </TableCell>
                            <TableCell className="px-2 py-1 text-right font-medium text-red-700">
                              {fmtNum(s.shortage_quantity)}
                            </TableCell>
                            <TableCell className="px-2 py-1">{fmtDate(s.expected_delivery_date)}</TableCell>
                          </TableRow>
                        ))}
                      </SrcTable>
                    </div>
                  )}
                  {issues.length > 0 && (
                    <div className="space-y-1">
                      <h5 className="text-xs font-medium text-zinc-500">Проблемы</h5>
                      <SrcTable head={["Номер", "Тип", "Критичность", "Статус", "Описание"]}>
                        {issues.map((it) => (
                          <TableRow key={it.issue_id}>
                            <TableCell className="px-2 py-1 font-medium">{it.number}</TableCell>
                            <TableCell className="px-2 py-1">{ISSUE_TYPE_LABELS[it.type] ?? it.type}</TableCell>
                            <TableCell className="px-2 py-1">
                              <Badge variant="outline" className={severityBadge(it.severity)}>{statusLabel(it.severity)}</Badge>
                            </TableCell>
                            <TableCell className="px-2 py-1">
                              <Badge variant="outline" className={toneBadge(it.status)}>{statusLabel(it.status)}</Badge>
                            </TableCell>
                            <TableCell className="max-w-48 truncate px-2 py-1" title={it.title}>{it.title}</TableCell>
                          </TableRow>
                        ))}
                      </SrcTable>
                    </div>
                  )}
                </div>
              )}
            </section>
          </div>
        )}
      </SheetContent>
    </Sheet>
  );
}

/* ---------- Диалоги закупочной цепочки (ТЗ 27-31 ч.2) ---------- */

// W13-7: planned_price — плановая цена заявки (fallback цен заказа при place-order без
// предложения поставщика, D-5): предзаполняется из каталога (default_price), иначе PO
// получает нулевые цены и обязательства канона обнуляются.
interface DialogItemRow { equipment_id: string; name: string; part_number?: string | null; quantity: number; planned_price?: number | null }

/** Создание заявки на закупку: проект + приоритет + позиции (авто-предзаполнение из «Потребности проекта»). */
function CreateRequestDialog({ projects, defaultProjectId, demand, onClose, onCreated }: {
  projects: ProjectLite[];
  defaultProjectId: string;
  demand: DemandRow[] | null;
  onClose: () => void;
  onCreated: () => void;
}) {
  const { toast } = useToast();
  const [projectId, setProjectId] = useState(defaultProjectId);
  const [priority, setPriority] = useState("NORMAL");
  const [requiredDate, setRequiredDate] = useState("");
  const [items, setItems] = useState<DialogItemRow[]>(() => {
    if (!defaultProjectId || !demand) return [];
    // P0-5: предзаполнение по дефициту покрытия (GAP) — реальный нескрытый недостаток,
    // а не legacy net_need (Требуется − Склад − Заказано)
    return demand
      .filter((d) => d.gap > 0)
      .map((d) => ({ equipment_id: d.equipment_id, name: d.name, part_number: d.part_number, quantity: d.gap }));
  });
  // Регрессия W13-7 D-6: GAP подставляется и после монтирования — если диалог открыт
  // до загрузки потребности (или проект сменили), диалог сам подтягивает потребность
  // проекта (GET /projects/{id}/demand) и подставляет позиции с дефицитом.
  const gapFilledFor = useRef<string>(demand && defaultProjectId ? defaultProjectId : "");
  useEffect(() => {
    if (!projectId) return;
    if (gapFilledFor.current === projectId) return;
    let cancelled = false;
    const apply = (rows: DemandRow[]) => {
      if (cancelled) return;
      gapFilledFor.current = projectId;
      setItems(rows
        .filter((d) => d.gap > 0)
        .map((d) => ({ equipment_id: d.equipment_id, name: d.name, part_number: d.part_number, quantity: d.gap })));
    };
    if (demand) { apply(demand); return () => { cancelled = true; }; }
    api<DemandRow[]>(`/projects/${projectId}/demand`)
      .then((rows) => apply(Array.isArray(rows) ? rows : []))
      .catch(() => { /* честно: без потребности — позиции добавляются вручную */ });
    return () => { cancelled = true; };
  }, [demand, projectId]);
  // Справочник оборудования для ручного добавления позиций (+ плановая цена, W13-7)
  const [catalog, setCatalog] = useState<{ id: string; name: string; part_number: string | null; default_price: number | null }[] | null>(null);
  const [pickEq, setPickEq] = useState("");
  const [pickQty, setPickQty] = useState("1");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    apiList<{ id: string; name: string; part_number: string | null; default_price: number | null }>("/equipment?page_size=100")
      .then((r) => setCatalog(r.rows)).catch(() => setCatalog([]));
  }, []);

  function addItem() {
    const eq = catalog?.find((c) => c.id === pickEq);
    if (!eq) { setErr("Выберите позицию оборудования из справочника"); return; }
    const qty = Number(pickQty.replace(",", "."));
    if (!Number.isFinite(qty) || qty <= 0) { setErr("Количество должно быть положительным числом"); return; }
    setErr(null);
    setItems((prev) => {
      const existing = prev.find((i) => i.equipment_id === eq.id);
      if (existing) return prev.map((i) => (i.equipment_id === eq.id ? { ...i, quantity: i.quantity + qty } : i));
      return [...prev, { equipment_id: eq.id, name: eq.name, part_number: eq.part_number, quantity: qty, planned_price: eq.default_price }];
    });
    setPickEq("");
    setPickQty("1");
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!projectId) { setErr("Выберите проект — заявка создаётся по проекту"); return; }
    if (items.length === 0) { setErr("Добавьте хотя бы одну позицию"); return; }
    setBusy(true);
    setErr(null);
    try {
      const body: Record<string, unknown> = { project_id: projectId, priority };
      if (requiredDate) body.required_date = requiredDate;
      const priceByEq = new Map((catalog ?? []).map((c) => [c.id, c.default_price]));
      const pr = await api<{ id: string; number: string }>("/procurement-requests", { method: "POST", body });
      for (const item of items) {
        // W13-7: плановая цена — из позиции диалога, иначе из каталога (default_price)
        const planned = item.planned_price ?? priceByEq.get(item.equipment_id) ?? null;
        await api(`/procurement-requests/${pr.id}/items`, {
          method: "POST",
          body: { equipment_id: item.equipment_id, quantity: item.quantity, planned_price: planned },
        });
      }
      toast({
        title: `Заявка ${pr.number} создана`,
        description: `Позиций: ${items.length}. Дальше — «На согласование» → «Согласовать» → «Разместить заказ».`,
      });
      onCreated();
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось создать заявку");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(o) => { if (!busy && o === false) onClose(); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Новая заявка на закупку</DialogTitle>
          <DialogDescription>
            Позиции с дефицитом покрытия (GAP) из расчёта потребности проекта подставлены автоматически
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <div className="grid gap-4 sm:grid-cols-3">
            <div className="space-y-1.5 sm:col-span-2">
              <Label className="text-sm">Проект <span className="text-red-500">*</span></Label>
              <Select value={projectId} onValueChange={(v) => { setProjectId(v); setItems(defaultProjectId === v && demand ? items : []); }}>
                <SelectTrigger aria-label="Проект заявки">
                  <SelectValue placeholder={projects.length === 0 ? "Нет проектов" : "Выберите проект"} />
                </SelectTrigger>
                <SelectContent className="max-h-64">
                  {projects.map((p) => (
                    <SelectItem key={p.id} value={p.id}>{p.number ? `${p.number} — ${p.name}` : p.name}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">Приоритет</Label>
              <Select value={priority} onValueChange={setPriority}>
                <SelectTrigger aria-label="Приоритет заявки"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="NORMAL">Обычный</SelectItem>
                  <SelectItem value="HIGH">Высокий</SelectItem>
                </SelectContent>
              </Select>
            </div>
          </div>
          <div className="space-y-1.5 sm:w-52">
            <Label className="text-sm">Требуется к дате</Label>
            <Input type="date" value={requiredDate} onChange={(e) => setRequiredDate(e.target.value)} />
          </div>

          <div className="space-y-2">
            <Label className="text-sm">Позиции заявки</Label>
            {items.length === 0 && (
              <p className="rounded-md border border-dashed p-3 text-sm text-zinc-500">
                Позиций нет. Добавьте вручную ниже или выберите проект с рассчитанной потребностью.
              </p>
            )}
            {items.length > 0 && (
              <div className="max-h-48 overflow-y-auto rounded-lg border">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Позиция</TableHead>
                      <TableHead className="w-28 text-right">Кол-во</TableHead>
                      <TableHead className="w-10" />
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {items.map((it, idx) => (
                      <TableRow key={it.equipment_id}>
                        <TableCell>
                          <div className="text-sm">{it.name}</div>
                          {it.part_number && <div className="text-xs text-zinc-400">{it.part_number}</div>}
                        </TableCell>
                        <TableCell className="text-right">
                          <Input
                            className="h-8 w-24 text-right"
                            inputMode="decimal"
                            value={String(it.quantity)}
                            onChange={(e) => {
                              const v = Number(e.target.value.replace(",", "."));
                              setItems((prev) => prev.map((row, i) => (i === idx && Number.isFinite(v) && v >= 0 ? { ...row, quantity: v } : row)));
                            }}
                            aria-label={`Количество ${it.name}`}
                          />
                        </TableCell>
                        <TableCell className="text-right">
                          <button
                            type="button"
                            className="rounded p-1 text-zinc-400 hover:bg-red-50 hover:text-red-600"
                            onClick={() => setItems((prev) => prev.filter((_, i) => i !== idx))}
                            aria-label={`Удалить позицию ${it.name}`}
                          >
                            <Trash2 className="h-4 w-4" />
                          </button>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
            <div className="flex items-end gap-2">
              <div className="flex-1 space-y-1">
                <Select value={pickEq} onValueChange={setPickEq}>
                  <SelectTrigger aria-label="Оборудование из справочника">
                    <SelectValue placeholder={catalog === null ? "Загрузка справочника…" : "Добавить позицию из справочника"} />
                  </SelectTrigger>
                  <SelectContent className="max-h-56">
                    {(catalog ?? []).map((c) => (
                      <SelectItem key={c.id} value={c.id}>{c.name}{c.part_number ? ` · ${c.part_number}` : ""}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <Input className="w-24" inputMode="decimal" value={pickQty} onChange={(e) => setPickQty(e.target.value)} aria-label="Количество добавляемой позиции" />
              <Button type="button" variant="outline" onClick={addItem}>Добавить</Button>
            </div>
          </div>

          {err && <p className="text-sm font-medium text-red-600" role="alert">{err}</p>}
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy}>
              {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Создать заявку
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** Размещение заказа у поставщика по заявке: позиции заявки → заказ (backend делает это атомарно). */
interface PrItemRow { id: string; name: string; part_number: string | null; quantity: number }

function PlaceOrderDialog({ pr, suppliers, onClose, onPlaced }: {
  pr: PrRow;
  suppliers: { id: string; name: string }[];
  onClose: () => void;
  onPlaced: () => void;
}) {
  const { toast } = useToast();
  const [items, setItems] = useState<PrItemRow[] | null>(null);
  const [supplierId, setSupplierId] = useState("");
  const [expectedDate, setExpectedDate] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  // D-5: предложения поставщиков по заявке — цены заказа берутся из предложения (ТЗ 30-31 ч.2)
  const [quotes, setQuotes] = useState<SupplierQuoteRow[]>([]);

  useEffect(() => {
    api<PrItemRow[]>(`/procurement-requests/${pr.id}/items`)
      .then((rows) => setItems(Array.isArray(rows) ? rows : []))
      .catch(() => setItems([]));
    api<SupplierQuoteRow[]>(`/procurement-requests/${pr.id}/supplier-quotes`)
      .then((rows) => setQuotes(Array.isArray(rows) ? rows : []))
      .catch(() => setQuotes([]));
  }, [pr.id]);

  const pickedQuote = quotes.find((q) => q.supplier_id === supplierId && q.status !== "REJECTED" && q.status !== "EXPIRED") ?? null;

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!supplierId) { setErr("Выберите поставщика — заказ размещается у конкретного поставщика"); return; }
    setBusy(true);
    setErr(null);
    try {
      const body: Record<string, unknown> = { supplier_id: supplierId };
      if (expectedDate) body.expected_delivery_date = expectedDate;
      if (pickedQuote) body.supplier_quote_id = pickedQuote.id;
      const po = await api<{ number: string; total: number }>(`/procurement-requests/${pr.id}/place-order`, { method: "POST", body });
      toast({
        title: `Заказ ${po.number} размещён`,
        description: `Поставщику «${suppliers.find((s) => s.id === supplierId)?.name ?? "—"}» на ${fmtMoney(po.total)}. Поставка регистрируется в разделе «Поставки».`,
      });
      onPlaced();
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось разместить заказ");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(o) => { if (!busy && o === false) onClose(); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Разместить заказ по заявке {pr.number}</DialogTitle>
          <DialogDescription>
            Позиции заявки переносятся в заказ поставщику; заявка получит статус «Заказано»
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <div className="space-y-1.5">
            <Label className="text-sm">Поставщик <span className="text-red-500">*</span></Label>
            <Select value={supplierId} onValueChange={setSupplierId}>
              <SelectTrigger aria-label="Поставщик заказа">
                <SelectValue placeholder={suppliers.length === 0 ? "Нет поставщиков в справочнике" : "Выберите поставщика"} />
              </SelectTrigger>
              <SelectContent className="max-h-56">
                {suppliers.map((s) => <SelectItem key={s.id} value={s.id}>{s.name}</SelectItem>)}
              </SelectContent>
            </Select>
            {pickedQuote && (
              <p className="text-xs text-emerald-700" role="status">
                Цены будут взяты из предложения этого поставщика ({fmtMoney(pickedQuote.total, pickedQuote.currency || "RUB")}{pickedQuote.delivery_days != null ? `, срок ${pickedQuote.delivery_days} дн.` : ""}).
              </p>
            )}
            {!pickedQuote && supplierId && quotes.length > 0 && (
              <p className="text-xs text-amber-600">
                У выбранного поставщика нет внесённого предложения — заказ будет по плановым ценам заявки (или нулевой, если плановая цена не задана).
              </p>
            )}
          </div>
          <div className="space-y-1.5 sm:w-56">
            <Label className="text-sm">Ожидаемая поставка</Label>
            <Input type="date" value={expectedDate} onChange={(e) => setExpectedDate(e.target.value)} />
          </div>
          <div className="rounded-lg border">
            <div className="max-h-40 overflow-y-auto p-3">
              {items === null && <Skeleton className="h-16" />}
              {items && items.length === 0 && (
                <p className="text-sm text-zinc-500">
                  В заявке нет позиций — добавьте их из «Потребности проекта» (нельзя разместить пустой заказ).
                </p>
              )}
              {items && items.length > 0 && (
                <ul className="space-y-1.5 text-sm">
                  {items.map((it) => (
                    <li key={it.id} className="flex items-center justify-between gap-3">
                      <span className="min-w-0 truncate">{it.name}{it.part_number ? <span className="text-zinc-400"> · {it.part_number}</span> : null}</span>
                      <span className="shrink-0 font-medium">{fmtNum(it.quantity)}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
          {err && <p className="text-sm font-medium text-red-600" role="alert">{err}</p>}
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy || !items || items.length === 0}>
              {busy ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <ShoppingCart className="mr-2 h-4 w-4" />}
              Разместить заказ
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/* ---------- Диалоги поставок: регистрация по заказу и приёмка с фактом ---------- */

/** Позиция заказа с остатком к поставке (GET /purchase-orders/{id}/items). */
interface PoItemRow {
  id: string; equipment_id: string; name: string; part_number: string | null;
  quantity: number; received_quantity: number; remaining: number;
}

/**
 * Регистрация поставки по заказу поставщику — недостающее звено цепочки
 * Проект → Заявка → Заказ → Поставка: создаёт DLV по заказу и сразу принимает
 * её с фактом по позициям (POST /deliveries + POST /deliveries/{id}/receive).
 * Аудит Ordered vs Delivered vs Specification выполняется на backend автоматически.
 */
function RegisterDeliveryDialog({ orders, preselectedOrderId, onClose, onDone }: {
  orders: PoRow[];
  preselectedOrderId?: string;
  onClose: () => void;
  onDone: () => void;
}) {
  const { toast } = useToast();
  // W13-7 D-DLV-SENT: этот диалог регистрирует поставку И сразу принимает её
  // (POST /deliveries + POST /deliveries/{id}/receive). Приёмка по заказу в SENT
  // невозможна (машина PURCHASE_ORDER: приёмке предшествует подтверждение
  // поставщика SENT → CONFIRMED — supply.py raises 422). Диалог предлагал SENT-заказы,
  // предзаполнял количества и после честного отказа сервера оставлял осиротевшую
  // EXPECTED-поставку без позиций. Исправление: к register+accept допускаются только
  // заказы, приёмка которых легальна (CONFIRMED / PARTIALLY_RECEIVED / RECEIVED —
  // дозаказ по недопоставке); SENT-заказы перечисляются отдельно с подсказкой.
  const acceptCapable = orders.filter((o) => ["CONFIRMED", "PARTIALLY_RECEIVED", "RECEIVED"].includes(o.status));
  const awaitingConfirmation = orders.filter((o) => o.status === "SENT");
  const openOrders = acceptCapable;
  const [orderId, setOrderId] = useState(preselectedOrderId && acceptCapable.some((o) => o.id === preselectedOrderId) ? preselectedOrderId : acceptCapable[0]?.id ?? "");
  const [items, setItems] = useState<PoItemRow[] | null>(null);
  const [facts, setFacts] = useState<Record<string, string>>({});
  const [deliveryDate, setDeliveryDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [waybill, setWaybill] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (!orderId) { setItems(null); return; }
    setItems(null);
    api<PoItemRow[]>(`/purchase-orders/${orderId}/items`)
      .then((rows) => {
        const list = Array.isArray(rows) ? rows : [];
        setItems(list);
        // Факт по умолчанию = остаток к поставке (заказчик может уменьшить — недопоставка)
        setFacts(Object.fromEntries(list.map((i) => [i.id, String(i.remaining || 0)])));
      })
      .catch(() => setItems([]));
  }, [orderId]);

  const selectedOrder = orders.find((o) => o.id === orderId);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!orderId) { setErr("Выберите заказ поставщику — поставка регистрируется по заказу"); return; }
    if (!items || items.length === 0) { setErr("В заказе нет позиций — поставку по нему зарегистрировать нельзя"); return; }
    const rows = items
      .map((it) => ({ item: it, qty: Number((facts[it.id] ?? "").replace(",", ".")) }))
      .filter(({ qty }) => Number.isFinite(qty) && qty > 0);
    if (rows.length === 0) { setErr("Укажите факт поставки хотя бы по одной позиции (можно меньше заказа — зафиксируется недопоставка)"); return; }
    setBusy(true);
    setErr(null);
    try {
      const dlv = await api<{ id: string; number: string }>("/deliveries", {
        method: "POST",
        body: {
          purchase_order_id: orderId,
          ...(selectedOrder?.project_id ? { project_id: selectedOrder.project_id } : {}),
          ...(selectedOrder?.supplier_id ? { supplier_id: selectedOrder.supplier_id } : {}),
          ...(deliveryDate ? { delivery_date: deliveryDate } : {}),
          ...(waybill.trim() ? { waybill_number: waybill.trim() } : {}),
        },
      });
      await api(`/deliveries/${dlv.id}/receive`, {
        method: "POST",
        body: {
          ...(deliveryDate ? { delivery_date: deliveryDate } : {}),
          ...(waybill.trim() ? { waybill_number: waybill.trim() } : {}),
          items: rows.map(({ item, qty }) => ({
            purchase_order_item_id: item.id,
            equipment_id: item.equipment_id,
            description: item.name,
            ordered_quantity: item.quantity,
            delivered_quantity: qty,
          })),
        },
      });
      toast({
        title: `Поставка ${dlv.number} принята`,
        description: "Аудит Ordered vs Delivered vs Specification выполнен автоматически — результат в карточке поставки в разделе «Поставки»",
      });
      onDone();
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось зарегистрировать поставку");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(o) => { if (!busy && o === false) onClose(); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Зарегистрировать поставку</DialogTitle>
          <DialogDescription>
            Выберите заказ поставщику, внесите факт по позициям — поставка будет создана и принята,
            отклонения зафиксирует автоаудит
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          {awaitingConfirmation.length > 0 && (
            <div className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
              Ожидают подтверждения поставщиком (SENT): {awaitingConfirmation.map((o) => o.number).join(", ")}. Приёмка
              поставки возможна только после подтверждения заказа (SENT → CONFIRMED) — откройте карточку заказа.
            </div>
          )}
          <div className="space-y-1.5">
            <Label className="text-sm">Заказ поставщику <span className="text-red-500">*</span></Label>
            <Select value={orderId} onValueChange={setOrderId}>
              <SelectTrigger aria-label="Заказ для поставки">
                <SelectValue placeholder={openOrders.length === 0 ? "Нет заказов, готовых к приёмке — подтвердите заказ (SENT → CONFIRMED)" : "Выберите заказ"} />
              </SelectTrigger>
              <SelectContent className="max-h-56">
                {openOrders.map((o) => <SelectItem key={o.id} value={o.id}>{o.number}</SelectItem>)}
              </SelectContent>
            </Select>
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label className="text-sm">Дата поставки</Label>
              <Input type="date" value={deliveryDate} onChange={(e) => setDeliveryDate(e.target.value)} />
            </div>
            <div className="space-y-1.5">
              <Label className="text-sm">Номер ТТН</Label>
              <Input value={waybill} onChange={(e) => setWaybill(e.target.value)} placeholder="например, ТТН-8842" />
            </div>
          </div>
          <div className="space-y-2">
            <Label className="text-sm">Факт поставки по позициям</Label>
            {items === null && orderId && <Skeleton className="h-24" />}
            {items && items.length === 0 && (
              <p className="rounded-md border border-dashed p-3 text-sm text-zinc-500">
                В заказе нет позиций.
              </p>
            )}
            {items && items.length > 0 && (
              <div className="max-h-56 overflow-y-auto rounded-lg border">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Позиция</TableHead>
                      <TableHead className="text-right">Заказано</TableHead>
                      <TableHead className="text-right">Остаток</TableHead>
                      <TableHead className="w-28 text-right">Поставлено</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {items.map((it) => (
                      <TableRow key={it.id}>
                        <TableCell>
                          <div className="text-sm">{it.name}</div>
                          {it.part_number && <div className="text-xs text-zinc-400">{it.part_number}</div>}
                        </TableCell>
                        <TableCell className="text-right">{fmtNum(it.quantity)}</TableCell>
                        <TableCell className="text-right text-zinc-500">{fmtNum(it.remaining)}</TableCell>
                        <TableCell className="text-right">
                          <Input
                            className="h-8 w-24 text-right"
                            inputMode="decimal"
                            value={facts[it.id] ?? ""}
                            onChange={(e) => setFacts((prev) => ({ ...prev, [it.id]: e.target.value }))}
                            aria-label={`Поставлено по позиции ${it.name}`}
                          />
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
            <p className="text-xs text-zinc-400">
              Поставили меньше остатка — разница зафиксируется как недопоставка (Shortage Engine создаст задачу на дозаказ).
            </p>
          </div>
          {err && <p className="text-sm font-medium text-red-600" role="alert">{err}</p>}
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy || !orderId || !items || items.length === 0}>
              {busy ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Truck className="mr-2 h-4 w-4" />}
              Зарегистрировать и принять
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** Приёмка поставки, привязанной к заказу: факт по позициям → received_quantity → автоаудит. */
function ReceiveDeliveryDialog({ delivery, onClose, onDone }: {
  delivery: DeliveryRow;
  onClose: () => void;
  onDone: () => void;
}) {
  const { toast } = useToast();
  const [items, setItems] = useState<PoItemRow[] | null>(null);
  const [facts, setFacts] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (!delivery.purchase_order_id) { setItems([]); return; }
    api<PoItemRow[]>(`/purchase-orders/${delivery.purchase_order_id}/items`)
      .then((rows) => {
        const list = Array.isArray(rows) ? rows : [];
        setItems(list);
        setFacts(Object.fromEntries(list.map((i) => [i.id, String(i.remaining || 0)])));
      })
      .catch(() => setItems([]));
  }, [delivery.purchase_order_id]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!items || items.length === 0) { setErr("У заказа нет позиций — приёмка без позиций невозможна"); return; }
    const rows = items
      .map((it) => ({ item: it, qty: Number((facts[it.id] ?? "").replace(",", ".")) }))
      .filter(({ qty }) => Number.isFinite(qty) && qty > 0);
    if (rows.length === 0) { setErr("Укажите факт поставки хотя бы по одной позиции"); return; }
    setBusy(true);
    setErr(null);
    try {
      await api(`/deliveries/${delivery.id}/receive`, {
        method: "POST",
        body: {
          items: rows.map(({ item, qty }) => ({
            purchase_order_item_id: item.id,
            equipment_id: item.equipment_id,
            description: item.name,
            ordered_quantity: item.quantity,
            delivered_quantity: qty,
          })),
        },
      });
      toast({
        title: `Поставка ${delivery.number}: факт получен`,
        description: "Статус «Получено». Дальше — осмотр и решение по приёмке в карточке поставки",
      });
      onDone();
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось принять поставку");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(o) => { if (!busy && o === false) onClose(); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Принять поставку {delivery.number}</DialogTitle>
          <DialogDescription>
            Внесите факт по позициям заказа — расхождения против заказа зафиксирует автоаудит
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          {items === null && <Skeleton className="h-24" />}
          {items && items.length === 0 && (
            <p className="rounded-md border border-dashed p-3 text-sm text-zinc-500">
              У заказа из которого создана поставка, нет позиций.
            </p>
          )}
          {items && items.length > 0 && (
            <div className="max-h-56 overflow-y-auto rounded-lg border">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Позиция</TableHead>
                    <TableHead className="text-right">Заказано</TableHead>
                    <TableHead className="text-right">Остаток</TableHead>
                    <TableHead className="w-28 text-right">Поставлено</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {items.map((it) => (
                    <TableRow key={it.id}>
                      <TableCell>
                        <div className="text-sm">{it.name}</div>
                        {it.part_number && <div className="text-xs text-zinc-400">{it.part_number}</div>}
                      </TableCell>
                      <TableCell className="text-right">{fmtNum(it.quantity)}</TableCell>
                      <TableCell className="text-right text-zinc-500">{fmtNum(it.remaining)}</TableCell>
                      <TableCell className="text-right">
                        <Input
                          className="h-8 w-24 text-right"
                          inputMode="decimal"
                          value={facts[it.id] ?? ""}
                          onChange={(e) => setFacts((prev) => ({ ...prev, [it.id]: e.target.value }))}
                          aria-label={`Поставлено по позиции ${it.name}`}
                        />
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
          {err && <p className="text-sm font-medium text-red-600" role="alert">{err}</p>}
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy || !items || items.length === 0}>
              {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Принять
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/* ================= Приёмка и трассировка поставок (roadmap §16) ================= */

/** Позиция поставки с результатами осмотра и основанием связи со спецификацией (GET /deliveries/{id}/items). */
interface DeliveryItemRow {
  id: string; purchase_order_item_id: string | null; equipment_id: string | null;
  equipment_name: string | null;
  specification_item_id: string | null; spec_link_basis: string;
  specification_name: string | null; specification_line_number: number | null;
  description: string;
  ordered_quantity: number; delivered_quantity: number;
  accepted_quantity: number; rejected_quantity: number;
  condition: string | null;
}

/** Способ установления связи SPEC → PO → DELIVERY — честная маркировка, без эвристик. */
const SPEC_LINK_LABELS: Record<string, { label: string; cls: string }> = {
  PO_LINE: { label: "Спецификация: из позиции заказа", cls: "border-emerald-200 bg-emerald-50 text-emerald-700" },
  EXPLICIT: { label: "Спецификация: явная связь", cls: "border-emerald-200 bg-emerald-50 text-emerald-700" },
  MANUAL: { label: "Спецификация: ручная связь", cls: "border-amber-200 bg-amber-50 text-amber-700" },
  UNCONFIRMED: { label: "Связь со спецификацией не подтверждена", cls: "border-zinc-300 bg-zinc-50 text-zinc-500" },
};

const CONDITION_LABELS: Record<string, string> = {
  OK: "Без замечаний", DAMAGED: "Повреждено", REPLACED: "Заменено", DEVIATION: "Отклонение",
};

/** Осмотр поставки (INSPECTION): принято/отклонено по позициям + обязательное основание отклонения.
 *  Решение фиксируется сервером через POST /deliveries/{id}/transition — единственный путь приёмки. */
function InspectionDialog({ delivery, onClose, onDone }: {
  delivery: DeliveryRow;
  onClose: () => void;
  onDone: () => void;
}) {
  const { toast } = useToast();
  const [items, setItems] = useState<DeliveryItemRow[] | null>(null);
  const [accepted, setAccepted] = useState<Record<string, string>>({});
  const [conditions, setConditions] = useState<Record<string, string>>({});
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    api<DeliveryItemRow[]>(`/deliveries/${delivery.id}/items`)
      .then((rows) => {
        const list = Array.isArray(rows) ? rows : [];
        setItems(list);
        setAccepted(Object.fromEntries(list.map((i) => [i.id, String(i.accepted_quantity ?? i.delivered_quantity ?? 0)])));
      })
      .catch((e) => { setItems([]); setErr(e instanceof Error ? e.message : "Не удалось загрузить позиции поставки"); });
  }, [delivery.id]);

  const parsed = (items ?? []).map((it) => {
    const raw = Number((accepted[it.id] ?? "").replace(",", "."));
    const acc = Number.isFinite(raw) ? Math.min(Math.max(raw, 0), it.delivered_quantity || 0) : (it.delivered_quantity || 0);
    return { it, acc };
  });
  const rejectedTotal = parsed.reduce((s, { it, acc }) => s + Math.max((it.delivered_quantity || 0) - acc, 0), 0);
  const acceptedTotal = parsed.reduce((s, { acc }) => s + acc, 0);
  const allRejected = parsed.length > 0 && parsed.every(({ it, acc }) => acc <= 1e-9 && (it.delivered_quantity || 0) > 0);

  async function submit(toStatus: string) {
    const needReason = rejectedTotal > 0 || toStatus === "REJECTED";
    if (needReason && reason.trim().length < 5) {
      setErr("Укажите основание отклонения (минимум 5 символов) — оно фиксируется в неизменяемом аудите приёмки");
      return;
    }
    if (toStatus === "REJECTED" && !allRejected && rejectedTotal > 0) {
      // частичное отклонение по позициям — документ не может быть полностью отклонён
      setErr("Отклонены не все позиции: для полной поставки-отказа все позиции должны быть отклонены, либо используйте «Частично принято»");
      return;
    }
    setBusy(true);
    setErr(null);
    try {
      const body: Record<string, unknown> = { to_status: toStatus };
      if (reason.trim()) body.reason = reason.trim();
      if (toStatus !== "REJECTED") {
        body.items = parsed.map(({ it, acc }) => ({
          delivery_item_id: it.id,
          accepted_quantity: acc,
          rejected_quantity: Math.max((it.delivered_quantity || 0) - acc, 0),
          ...(conditions[it.id] ? { condition: conditions[it.id] } : {}),
        }));
      }
      await api(`/deliveries/${delivery.id}/transition`, { method: "POST", body });
      toast({
        title: `Поставка ${delivery.number}: ${statusLabel(toStatus)}`,
        description: rejectedTotal > 0
          ? `Принято ${fmtNum(acceptedTotal)}, отклонено ${fmtNum(rejectedTotal)}. Основание зафиксировано в аудите`
          : "Результат осмотра зафиксирован, аудит приёмки обновлён",
      });
      onDone();
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось зафиксировать решение по поставке");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(o) => { if (!busy && o === false) onClose(); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Осмотр поставки {delivery.number}</DialogTitle>
          <DialogDescription>
            Внесите результат проверки по каждой позиции. Отклонённое количество не считается
            принятым — система покажет фактическую потребность в дозаказе
          </DialogDescription>
        </DialogHeader>
        {items === null && !err && <Skeleton className="h-24" />}
        {err && !items && <p className="text-sm font-medium text-red-600" role="alert">{err}</p>}
        {items && items.length === 0 && (
          <p className="rounded-md border border-dashed p-3 text-sm text-zinc-500">
            У поставки нет позиций — решение будет зафиксировано по документу в целом.
          </p>
        )}
        {items && items.length > 0 && (
          <div className="max-h-72 overflow-y-auto rounded-lg border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Позиция</TableHead>
                  <TableHead className="text-right">Поставлено</TableHead>
                  <TableHead className="w-24 text-right">Принято</TableHead>
                  <TableHead className="w-24 text-right">Отклонено</TableHead>
                  <TableHead className="w-36">Состояние</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {parsed.map(({ it, acc }) => (
                  <TableRow key={it.id}>
                    <TableCell>
                      <div className="text-sm">{it.equipment_name || it.description || "—"}</div>
                      {it.specification_name && (
                        <div className="text-xs text-emerald-700">
                          Спецификация: {it.specification_name}
                          {it.specification_line_number != null ? ` · стр. ${it.specification_line_number}` : ""}
                        </div>
                      )}
                    </TableCell>
                    <TableCell className="text-right">{fmtNum(it.delivered_quantity)}</TableCell>
                    <TableCell className="text-right">
                      <Input
                        className="h-8 w-20 text-right"
                        inputMode="decimal"
                        value={accepted[it.id] ?? ""}
                        onChange={(e) => setAccepted((prev) => ({ ...prev, [it.id]: e.target.value }))}
                        aria-label={`Принято по позиции ${it.equipment_name || it.description}`}
                      />
                    </TableCell>
                    <TableCell className="text-right text-red-600">
                      {fmtNum(Math.max((it.delivered_quantity || 0) - acc, 0))}
                    </TableCell>
                    <TableCell>
                      <Select
                        value={conditions[it.id] ?? "OK"}
                        onValueChange={(v) => setConditions((prev) => ({ ...prev, [it.id]: v }))}
                      >
                        <SelectTrigger className="h-8 w-32" aria-label={`Состояние позиции ${it.equipment_name || it.description}`}>
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          {Object.entries(CONDITION_LABELS).map(([k, v]) => (
                            <SelectItem key={k} value={k}>{v}</SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        )}
        <div className="space-y-1.5">
          <Label className="text-sm">
            Основание {rejectedTotal > 0 ? <span className="text-red-500">*</span> : "(при отклонении)"}
          </Label>
          <textarea
            className="min-h-[64px] w-full rounded-md border border-zinc-200 bg-transparent px-3 py-2 text-sm outline-none focus:border-zinc-400"
            placeholder={rejectedTotal > 0 || allRejected
              ? "Обязательно: что именно не принято и почему (например, бой при транспортировке, несоответствие модели)"
              : "Основание решения — заполняется при отклонении позиций или поставки"}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            aria-label="Основание приёмки или отклонения"
          />
          <p className="text-xs text-zinc-400">
            Исполнитель, время, решение и результаты по позициям фиксируются сервером в неизменяемом аудите.
          </p>
        </div>
        {err && <p className="text-sm font-medium text-red-600" role="alert">{err}</p>}
        <DialogFooter className="flex-col gap-2 sm:flex-row">
          <Button type="button" variant="outline" onClick={onClose} disabled={busy}>Отмена</Button>
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              variant="outline"
              disabled={busy || parsed.length === 0}
              className="border-amber-200 text-amber-700 hover:bg-amber-50"
              onClick={() => submit("PARTIALLY_ACCEPTED")}
              aria-label="Частично принять поставку"
            >
              {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Частично принять
            </Button>
            <Button
              type="button"
              variant="outline"
              disabled={busy}
              className="border-red-200 text-red-700 hover:bg-red-50"
              onClick={() => submit("REJECTED")}
              aria-label="Отклонить поставку"
            >
              Отклонить всю
            </Button>
            <Button
              type="button"
              disabled={busy || rejectedTotal > 0}
              onClick={() => submit("ACCEPTED")}
              aria-label="Принять поставку полностью"
            >
              Принять всё
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** Терминальные статусы поставки (машина DELIVERY, supply.py): трассировка заморожена —
 *  ручное сопоставление недоступно ровно так же, как на сервере (422). */
const DELIVERY_TERMINAL = new Set(["ACCEPTED", "PARTIALLY_ACCEPTED", "REJECTED"]);

/** Позиция спецификации — кандидат ручного сопоставления (GET /specifications/{ver}/items). */
interface SpecCandidate {
  id: string; line_number: number | null; name: string;
  manufacturer: string | null; model: string | null; part_number: string | null;
  quantity: number; unit: string | null; unit_price: number | null; status: string | null;
}
/** Спецификация проекта (GET /projects/{id}/specifications, P0-7: current_version_id). */
interface SpecInfo {
  id: string; name: string; status: string; current_version_id: string | null;
  versions: { id: string; version_number: number; status: string; items_count: number }[];
}
/** Запись истории связи (GET /audit-logs?entity_type=delivery_item, admin.audit). */
interface LinkHistoryRow {
  id: string; action: string; user_id: string | null;
  old_value: Record<string, unknown> | null; new_value: Record<string, unknown> | null;
  created_at: string;
}

function specIdOf(v: unknown): string | null {
  if (v && typeof v === "object" && typeof (v as Record<string, unknown>).specification_item_id === "string") {
    return (v as Record<string, unknown>).specification_item_id as string;
  }
  return null;
}

/** Ручное сопоставление позиции поставки с позицией спецификации (roadmap §16, msl).
 *
 * Единственный путь — существующий контракт POST /deliveries/{id}/items/{item_id}/link-spec:
 * сервер проверяет org/проект/принадлежность/противоречие и фиксирует связь в
 * неизменяемом аудите (SPEC_LINK_UPDATE). UI не подставляет кандидата автоматически:
 * без явного выбора связь остаётся неподтверждённой. После ошибки успешное состояние
 * не показывается — диалог остаётся открытым с причиной отказа. */
function LinkSpecDialog({ delivery, item, me, onClose, onDone }: {
  delivery: DeliveryRow;
  item: DeliveryItemRow;
  me?: Me;
  onClose: () => void;
  onDone: () => void;
}) {
  const { toast } = useToast();
  const [specs, setSpecs] = useState<SpecInfo[] | null>(null);
  const [specId, setSpecId] = useState<string>("");
  const [candidates, setCandidates] = useState<SpecCandidate[] | null>(null);
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const [candErr, setCandErr] = useState<string | null>(null);
  const [filter, setFilter] = useState("");
  const [selected, setSelected] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [history, setHistory] = useState<LinkHistoryRow[] | null>(null);
  const [histErr, setHistErr] = useState<string | null>(null);

  const canSpecRead = !!me && can(me.permissions, "specification.read");
  // История связи возвращается существующим API только при admin.audit — иначе честно недоступна
  const canAuditHistory = !!me && can(me.permissions, "admin.audit");

  useEffect(() => {
    if (!delivery.project_id) {
      setSpecs([]);
      return;
    }
    if (!canSpecRead) {
      // RBAC: кандидаты требуют specification.read — показываем отказ, связь не трогаем
      setSpecs([]);
      setLoadErr(
        "Недостаточно прав для загрузки позиций спецификации (требуется specification.read). "
        + "Связь остаётся неподтверждённой — обратитесь к администратору организации.");
      return;
    }
    api<SpecInfo[]>(`/projects/${delivery.project_id}/specifications`)
      .then((rows) => {
        const list = Array.isArray(rows) ? rows : [];
        setSpecs(list);
        const def = list.find((s) => s.current_version_id) ?? list[0];
        const verId = def?.current_version_id ?? def?.versions?.at(-1)?.id ?? "";
        setSpecId(verId);
        if (!verId) setCandidates([]);
      })
      .catch((e) => {
        setSpecs([]);
        setLoadErr(e instanceof Error ? e.message : "Не удалось загрузить спецификации проекта");
      });
  }, [delivery.project_id, canSpecRead]);

  useEffect(() => {
    if (!specId) return;
    setCandidates(null);
    setCandErr(null);
    api<SpecCandidate[]>(`/specifications/${specId}/items`)
      .then((rows) => setCandidates(Array.isArray(rows) ? rows : []))
      .catch((e) => {
        setCandidates([]);
        setCandErr(e instanceof Error ? e.message : "Не удалось загрузить позиции спецификации");
      });
  }, [specId]);

  useEffect(() => {
    if (!canAuditHistory) {
      setHistory([]);
      return;
    }
    api<LinkHistoryRow[]>(`/audit-logs?entity_type=delivery_item&entity_id=${item.id}&page_size=10`)
      .then((rows) => setHistory((Array.isArray(rows) ? rows : []).filter((r) => r.action === "SPEC_LINK_UPDATE")))
      .catch(() => {
        setHistory([]);
        setHistErr("История связи недоступна");
      });
  }, [item.id, canAuditHistory]);

  const shown = (candidates ?? []).filter((c) => {
    const q = filter.trim().toLowerCase();
    if (!q) return true;
    return [c.name, c.part_number, c.manufacturer, c.model]
      .some((v) => (v ?? "").toLowerCase().includes(q));
  });

  const selectedCand = (candidates ?? []).find((c) => c.id === selected) ?? null;

  async function submit() {
    if (!selected) return;
    setBusy(true);
    setErr(null);
    try {
      const res = await api<{ id: string; specification_item_id: string | null; changed: boolean }>(
        `/deliveries/${delivery.id}/items/${item.id}/link-spec`,
        { method: "POST", body: { specification_item_id: selected } });
      toast({
        title: res.changed
          ? `Поставка ${delivery.number}: связь со спецификацией подтверждена`
          : "Связь уже была подтверждена ранее",
        description: "Основание связи зафиксировано сервером в неизменяемом аудите",
      });
      onDone();
    } catch (e) {
      // Ошибка сервера: никакой успешной индикации, диалог остаётся открытым
      setErr(e instanceof Error ? e.message : "Не удалось подтвердить связь — состояние не изменилось");
    } finally {
      setBusy(false);
    }
  }

  const noProject = !delivery.project_id;

  return (
    <Dialog open onOpenChange={(o) => { if (!busy && o === false) onClose(); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Сопоставление со спецификацией</DialogTitle>
          <DialogDescription>
            Поставка {delivery.number} · позиция {item.equipment_name || item.description || "—"}
          </DialogDescription>
        </DialogHeader>

        {/* Текущее состояние связи — фактическое, из GET /deliveries/{id}/items */}
        <div className="space-y-1 rounded-md border p-3 text-sm">
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="outline" className={SPEC_LINK_LABELS[item.spec_link_basis]?.cls ?? SPEC_LINK_LABELS.UNCONFIRMED.cls}>
              {SPEC_LINK_LABELS[item.spec_link_basis]?.label ?? SPEC_LINK_LABELS.UNCONFIRMED.label}
            </Badge>
            <span className="text-xs text-zinc-500">
              поставлено {fmtNum(item.delivered_quantity)}
              {item.purchase_order_item_id ? " · привязана к позиции заказа" : " · без позиции заказа"}
            </span>
          </div>
        </div>

        <Alert className="border-amber-200 bg-amber-50/60">
          <AlertDescription className="text-amber-800">
            Подтверждение связывает эту позицию поставки с выбранной позицией спецификации:
            объём станет доказуемым в трассировке SPEC → PO → DELIVERY. Операция фиксируется
            сервером в неизменяемом аудите (исполнитель, время, прежняя и новая связь).
            Сменить связь позже можно повторным сопоставлением — история сохраняется.
          </AlertDescription>
        </Alert>

        {/* Загрузка кандидатов: только существующий API, только проект поставки */}
        {noProject && (
          <p className="rounded-md border border-dashed p-3 text-sm text-zinc-500">
            У поставки не указан проект — допустимые позиции спецификации определить нельзя.
            Связь остаётся неподтверждённой.
          </p>
        )}
        {!noProject && !canSpecRead && loadErr && (
          <p className="text-sm font-medium text-red-600" role="alert">{loadErr}</p>
        )}
        {!noProject && canSpecRead && specs === null && !loadErr && <Skeleton className="h-16" />}
        {!noProject && canSpecRead && specs && specs.length === 0 && (
          <p className="rounded-md border border-dashed p-3 text-sm text-zinc-500">
            В проекте поставки нет спецификаций — сопоставлять не с чем. Связь остаётся
            неподтверждённой, автоматическая подстановка не выполняется.
          </p>
        )}
        {!noProject && canSpecRead && specs && specs.length > 0 && (
          <div className="space-y-2">
            {specs.length > 1 ? (
              <div className="space-y-1.5">
                <Label className="text-sm">Спецификация проекта</Label>
                <Select value={specId} onValueChange={setSpecId}>
                  <SelectTrigger className="w-full" aria-label="Выбор спецификации проекта">
                    <SelectValue placeholder="Выберите спецификацию" />
                  </SelectTrigger>
                  <SelectContent>
                    {specs.map((s) => (
                      <SelectItem key={s.id} value={s.current_version_id ?? s.versions?.at(-1)?.id ?? s.id}>
                        {s.name} · версий: {s.versions?.length ?? 0}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            ) : (
              <p className="text-sm text-zinc-600">
                Спецификация проекта: <span className="font-medium">{specs[0].name}</span>
              </p>
            )}
            {candidates === null && <Skeleton className="h-16" />}
            {candErr && <p className="text-sm font-medium text-red-600" role="alert">{candErr}</p>}
            {candidates && candidates.length === 0 && !candErr && (
              <p className="rounded-md border border-dashed p-3 text-sm text-zinc-500">
                В выбранной версии спецификации нет позиций. Связь остаётся неподтверждённой.
              </p>
            )}
            {candidates && candidates.length > 5 && (
              <Input
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
                placeholder="Поиск по названию, артикулу, производителю"
                aria-label="Поиск по позициям спецификации"
              />
            )}
            {candidates && candidates.length > 0 && (
              <div className="max-h-64 overflow-y-auto rounded-lg border">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead className="w-8"><span className="sr-only">Выбор</span></TableHead>
                      <TableHead>Позиция спецификации</TableHead>
                      <TableHead className="text-right">Кол-во</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {shown.map((c) => (
                      <TableRow
                        key={c.id}
                        className={cn("cursor-pointer", selected === c.id && "bg-zinc-50")}
                        onClick={() => setSelected(c.id)}
                      >
                        <TableCell>
                          <input
                            type="radio"
                            name="spec-candidate"
                            checked={selected === c.id}
                            onChange={() => setSelected(c.id)}
                            aria-label={`Выбрать позицию спецификации: ${c.name}`}
                            className="accent-zinc-700"
                          />
                        </TableCell>
                        <TableCell>
                          <div className="text-sm">
                            {c.name}
                            {c.line_number != null ? <span className="text-zinc-400"> · стр. {c.line_number}</span> : ""}
                          </div>
                          <div className="text-xs text-zinc-500">
                            {[c.part_number, c.manufacturer, c.model].filter(Boolean).join(" · ") || "—"}
                          </div>
                        </TableCell>
                        <TableCell className="text-right text-sm">
                          {fmtNum(c.quantity)} {c.unit || ""}
                        </TableCell>
                      </TableRow>
                    ))}
                    {shown.length === 0 && (
                      <TableRow>
                        <TableCell colSpan={3} className="text-center text-sm text-zinc-500">
                          Ничего не найдено по фильтру
                        </TableCell>
                      </TableRow>
                    )}
                  </TableBody>
                </Table>
              </div>
            )}
          </div>
        )}

        {err && (
          <p className="text-sm font-medium text-red-600" role="alert">
            Связь не сохранена: {err}
          </p>
        )}

        {/* История связи — только если возвращается существующим API (admin.audit) */}
        {canAuditHistory && (
          <div className="space-y-1.5">
            <p className="text-xs font-medium text-zinc-500">История связи (неизменяемый аудит)</p>
            {history === null && <Skeleton className="h-8" />}
            {histErr && <p className="text-xs text-zinc-400">{histErr}</p>}
            {history && history.length === 0 && !histErr && (
              <p className="text-xs text-zinc-400">Сопоставления этой позиции ещё не выполнялись</p>
            )}
            {history && history.length > 0 && (
              <div className="space-y-1">
                {history.map((h) => {
                  const oldId = specIdOf(h.old_value);
                  const newId = specIdOf(h.new_value);
                  return (
                    <div key={h.id} className="rounded border border-zinc-200 px-2 py-1.5 text-xs text-zinc-600">
                      <span className="font-medium">{fmtDateTime(h.created_at)}</span>
                      {" · "}смена связи: {oldId ? `…${oldId.slice(-8)}` : "не подтверждена"}
                      {" → "}{newId ? `…${newId.slice(-8)}` : "не подтверждена"}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}

        <DialogFooter className="flex-col gap-2 sm:flex-row">
          <Button type="button" variant="outline" onClick={onClose} disabled={busy}>Отмена</Button>
          <Button type="button" onClick={submit} disabled={busy || !selected || selected === item.specification_item_id}
                  aria-label="Подтвердить связь со спецификацией">
            {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            <Link2 className="mr-2 h-4 w-4" />
            Подтвердить связь{selectedCand ? `: ${selectedCand.name}` : ""}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** Карточка поставки: позиции с результатами осмотра и доказуемыми связями SPEC → PO → DELIVERY. */
function DeliveryDetailsDialog({ delivery, orderNumber, me, onClose }: {
  delivery: DeliveryRow;
  orderNumber: string | null;
  me?: Me;
  onClose: () => void;
}) {
  const [items, setItems] = useState<DeliveryItemRow[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [linkFor, setLinkFor] = useState<DeliveryItemRow | null>(null);

  useEffect(() => {
    api<DeliveryItemRow[]>(`/deliveries/${delivery.id}/items`)
      .then((rows) => {
        setItems(Array.isArray(rows) ? rows : []);
        setErr(null);
      })
      .catch((e) => setErr(e instanceof Error ? e.message : "Не удалось загрузить позиции поставки"));
  }, [delivery.id, reloadKey]);

  // Права и терминальность — те же условия, что проверяет сервер (supply.update, не терминал)
  const canSupplyUpdate = !!me && can(me.permissions, "supply.update");
  const terminal = DELIVERY_TERMINAL.has(delivery.status);
  const unconfirmed = (items ?? []).filter((i) => i.spec_link_basis === "UNCONFIRMED").length;
  const linkableCount = canSupplyUpdate && !terminal ? unconfirmed : 0;

  return (
    <Dialog open onOpenChange={(o) => { if (o === false) onClose(); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle className="flex flex-wrap items-center gap-2">
            Поставка {delivery.number}
            <Badge variant="outline" className={toneBadge(delivery.status)}>{statusLabel(delivery.status)}</Badge>
          </DialogTitle>
          <DialogDescription>
            {fmtDate(delivery.delivery_date)} · ТТН {delivery.waybill_number || "—"}
            {orderNumber ? <> · Заказ <span className="font-medium text-zinc-700">{orderNumber}</span></> : null}
          </DialogDescription>
        </DialogHeader>
        {unconfirmed > 0 && (
          <Alert className="border-amber-200 bg-amber-50/60">
            <AlertDescription className="text-amber-800">
              У {unconfirmed} позиц. связь со спецификацией не подтверждена — объёмы по спецификации
              для них не доказываются.{" "}
              {linkableCount > 0
                ? "Подтвердите связь кнопкой в строке позиции: сервер проверит проект и противоречия, операция фиксируется в неизменяемом аудите."
                : !canSupplyUpdate
                  ? "Сопоставление доступно сотрудникам с правом supply.update."
                  : "Связи терминальной поставки заморожены — сопоставление недоступно."}
            </AlertDescription>
          </Alert>
        )}
        {err && <p className="text-sm font-medium text-red-600" role="alert">{err}</p>}
        {items === null && !err && <Skeleton className="h-32" />}
        {items && items.length === 0 && (
          <p className="rounded-md border border-dashed p-3 text-sm text-zinc-500">
            Факт по позициям ещё не вносился — приёмка выполняется кнопкой «Принять» (факт по позициям заказа).
          </p>
        )}
        {items && items.length > 0 && (
          <div className="overflow-x-auto rounded-lg border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Позиция</TableHead>
                  <TableHead className="text-right">Заказано</TableHead>
                  <TableHead className="text-right">Поставлено</TableHead>
                  <TableHead className="text-right">Принято</TableHead>
                  <TableHead className="text-right">Отклонено</TableHead>
                  <TableHead>Связь со спецификацией</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {items.map((it) => {
                  const link = SPEC_LINK_LABELS[it.spec_link_basis] ?? SPEC_LINK_LABELS.UNCONFIRMED;
                  const linkable = linkableCount > 0 && it.spec_link_basis === "UNCONFIRMED";
                  return (
                    <TableRow key={it.id}>
                      <TableCell>
                        <div className="text-sm">{it.equipment_name || it.description || "—"}</div>
                        {it.condition && it.condition !== "OK" && (
                          <div className="text-xs text-amber-700">Состояние: {CONDITION_LABELS[it.condition] ?? it.condition}</div>
                        )}
                      </TableCell>
                      <TableCell className="text-right">{fmtNum(it.ordered_quantity)}</TableCell>
                      <TableCell className="text-right">{fmtNum(it.delivered_quantity)}</TableCell>
                      <TableCell className="text-right font-medium text-emerald-700">{fmtNum(it.accepted_quantity)}</TableCell>
                      <TableCell className="text-right text-red-600">{fmtNum(it.rejected_quantity)}</TableCell>
                      <TableCell>
                        <Badge variant="outline" className={link.cls}>
                          {link.label}
                          {it.specification_name ? `: ${it.specification_name}` : ""}
                        </Badge>
                        {linkable && (
                          <Button
                            size="sm"
                            variant="outline"
                            className="mt-1.5 h-7 px-2 text-xs"
                            onClick={() => setLinkFor(it)}
                            aria-label={`Подтвердить связь со спецификацией для позиции ${it.equipment_name || it.description}`}
                          >
                            <Link2 className="mr-1 h-3 w-3" /> Подтвердить связь
                          </Button>
                        )}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </div>
        )}
        {items && items.length > 0 && (
          <p className="text-xs text-zinc-500">
            Основание связи: «из позиции заказа» — унаследована от явной связи строки заказа;
            «явная связь» — указана вручную, у строки заказа своей связи нет;
            «ручная связь» — отличается от связи строки заказа;
            «не подтверждена» — связь не установлена (не выдумывается).
          </p>
        )}
        <DialogFooter>
          <Button type="button" variant="outline" onClick={onClose}>Закрыть</Button>
        </DialogFooter>
      </DialogContent>
      {linkFor && (
        <LinkSpecDialog
          delivery={delivery}
          item={linkFor}
          me={me}
          onClose={() => setLinkFor(null)}
          onDone={() => { setLinkFor(null); setReloadKey((k) => k + 1); }}
        />
      )}
    </Dialog>
  );
}

/* ================= ПОСТАВКИ ================= */
interface DeliveryRow {
  id: string; number: string; status: string; delivery_date: string | null;
  waybill_number: string | null; supplier_id: string | null; purchase_order_id: string | null;
  project_id: string | null;
}
// ShortageRow объявлен рядом с ShortageResolveDialog (roadmap §19)
interface AuditDeviation {
  // компактный журнал прежней формы (summary.deviations; P0-6 расширен ключами новых типов)
  type?: string; item?: string; ordered?: number; delivered?: number;
  shortage?: number; excess?: number; days_late?: number;
  promised_date?: string; actual_date?: string;
  baseline_price?: number; actual_price?: number;
  delta?: number; delta_percent?: number; financial_impact?: number;
  issue?: string; equipment?: string; expected?: string; actual?: string; missing?: number;
}
/** P0-6: структурированный finding аудита поставки (drill-down Signal→…→Action). */
interface AuditFinding {
  type?: string;
  status?: string; // lifecycle-снимок: OPEN | RESOLVED
  item?: string;
  equipment_id?: string | null;
  expected?: Record<string, unknown>;
  actual?: Record<string, unknown>;
  difference?: Record<string, unknown>;
  evidence?: Record<string, unknown>;
  impact?: { financial_impact?: number | null; schedule_impact_days?: number | null; message?: string };
  action?: string;
  issue?: { id: string; number: string; status: string } | null;
  // плоские ключи компактного журнала (обратная совместимость)
  ordered?: number; delivered?: number; shortage?: number; excess?: number;
  days_late?: number; promised_date?: string; actual_date?: string;
  baseline_price?: number; actual_price?: number; delta?: number; delta_percent?: number;
  financial_impact?: number;
}
/** Результат аудита поставки (GET/POST /deliveries/{id}/audit). */
interface AuditResult {
  status: string; quantity_status: string; equipment_status: string;
  document_status?: string; substitution_status: string;
  // P0-6 (аддитивно; старые прогоны полей не содержат)
  overdelivery_status?: string; schedule_status?: string; price_status?: string;
  types?: string[];
  findings?: AuditFinding[];
  summary: { deviations?: AuditDeviation[] } | null;
}

const FINDING_TYPE_LABELS: Record<string, string> = {
  SHORTAGE: "Недопоставка",
  WRONG_ITEM: "Другая позиция",
  UNAUTHORIZED_SUBSTITUTION: "Несогласованная замена",
  QUANTITY_DEVIATION: "Отклонение количества",
  OVERDELIVERY: "Излишняя поставка",
  LATE_DELIVERY: "Просрочка поставки",
  PRICE_DEVIATION: "Отклонение цены",
};

/** Значение слота expected/actual/difference для drill-down (детерминированный формат). */
function fmtFindingValue(key: string, v: unknown, equipmentNames: Record<string, string>): string {
  if (v === null || v === undefined) return "—";
  if (typeof v === "boolean") return v ? "да" : "нет";
  if (key.endsWith("_id")) return equipmentNames[String(v)] ?? String(v);
  if (key.endsWith("_date")) return fmtDate(String(v));
  if (key === "days_late") return `${v} дн.`;
  if (key === "baseline_price" || key === "actual_price") return fmtMoney(Number(v));
  if (key === "delta") return `${Number(v) > 0 ? "+" : ""}${fmtMoney(Number(v))}`;
  if (key === "delta_percent") return `${Number(v) > 0 ? "+" : ""}${fmtPercent(Number(v))}`;
  if (typeof v === "number") {
    if (["ordered", "delivered", "shortage", "excess", "quantity", "delivered_this_time"].includes(key)) {
      return fmtNum(v);
    }
    return String(v);
  }
  return String(v);
}

function findingSlots(f: AuditFinding, equipmentNames: Record<string, string>): string {
  const d = f.difference ?? {};
  const parts: string[] = [];
  for (const [k, v] of Object.entries(d)) {
    parts.push(`${fmtFindingValue(k, v, equipmentNames)}`);
  }
  return parts.join(" · ") || "—";
}

/** P0-6: таблица находок аудита: Тип/Заказано/Получено/Отклонение/Срок/Цена/Статус/Влияние/Issue
 *  с drill-down по строке: Signal → Expected → Actual → Difference → Evidence → Impact → Action. */
function FindingsTable({ findings, equipmentNames }: { findings: AuditFinding[]; equipmentNames: Record<string, string> }) {
  const [openIdx, setOpenIdx] = useState<number | null>(null);
  if (findings.length === 0) return null;
  return (
    <div className="mt-2 overflow-x-auto rounded-lg border">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead className="px-2 py-1.5">Тип</TableHead>
            <TableHead className="px-2 py-1.5 text-right">Заказано</TableHead>
            <TableHead className="px-2 py-1.5 text-right">Получено</TableHead>
            <TableHead className="px-2 py-1.5">Отклонение</TableHead>
            <TableHead className="px-2 py-1.5">Срок</TableHead>
            <TableHead className="px-2 py-1.5">Цена</TableHead>
            <TableHead className="px-2 py-1.5">Статус</TableHead>
            <TableHead className="px-2 py-1.5">Влияние</TableHead>
            <TableHead className="px-2 py-1.5">Issue</TableHead>
            <TableHead className="w-8 px-2 py-1.5" aria-hidden />
          </TableRow>
        </TableHeader>
        <TableBody>
          {findings.map((f, i) => {
            const ordered = (f.expected?.ordered as number) ?? f.ordered;
            const delivered = (f.actual?.delivered as number) ?? f.delivered;
            const promised = (f.expected?.promised_date as string) ?? f.promised_date;
            const actualDate = (f.actual?.actual_date as string) ?? f.actual_date;
            const baseline = (f.expected?.baseline_price as number) ?? f.baseline_price;
            const actualPrice = (f.actual?.actual_price as number) ?? f.actual_price;
            const open = openIdx === i;
            return (
              <Fragment key={`f-${i}`}>
                <TableRow className="cursor-pointer" onClick={() => setOpenIdx(open ? null : i)}>
                  <TableCell className="px-2 py-1.5 font-medium">
                    {FINDING_TYPE_LABELS[f.type ?? ""] ?? f.type?.replaceAll("_", " ") ?? "—"}
                    <span className="block text-[11px] text-zinc-400">{f.item}</span>
                  </TableCell>
                  <TableCell className="px-2 py-1.5 text-right">{typeof ordered === "number" ? fmtNum(ordered) : "—"}</TableCell>
                  <TableCell className="px-2 py-1.5 text-right">{typeof delivered === "number" ? fmtNum(delivered) : "—"}</TableCell>
                  <TableCell className="px-2 py-1.5">{findingSlots(f, equipmentNames)}</TableCell>
                  <TableCell className="px-2 py-1.5 text-xs">
                    {promised || actualDate
                      ? <>{fmtDate(promised ?? "")} → {fmtDate(actualDate ?? "")}{f.days_late ? ` (${f.days_late} дн.)` : ""}</>
                      : <span className="text-zinc-400">—</span>}
                  </TableCell>
                  <TableCell className="px-2 py-1.5 text-xs">
                    {baseline != null || actualPrice != null
                      ? <>{fmtMoney(baseline ?? 0)} → {fmtMoney(actualPrice ?? 0)}{f.delta_percent != null ? ` (${f.delta_percent > 0 ? "+" : ""}${fmtPercent(f.delta_percent)})` : ""}</>
                      : <span className="text-zinc-400">UNKNOWN</span>}
                  </TableCell>
                  <TableCell className="px-2 py-1.5">
                    <Badge variant="outline" className={toneBadge(f.status ?? "OPEN")}>
                      {statusLabel(f.status ?? "OPEN")}
                    </Badge>
                  </TableCell>
                  <TableCell className="px-2 py-1.5 text-xs">
                    {f.impact?.financial_impact ? <div>{fmtMoney(f.impact.financial_impact)}</div> : null}
                    {f.impact?.schedule_impact_days ? <div>{f.impact.schedule_impact_days} дн.</div> : null}
                    {!f.impact?.financial_impact && !f.impact?.schedule_impact_days && <span className="text-zinc-400">—</span>}
                  </TableCell>
                  <TableCell className="px-2 py-1.5">
                    {f.issue ? <Badge variant="outline" className={toneBadge(f.issue.status)}>{f.issue.number}</Badge> : "—"}
                  </TableCell>
                  <TableCell className="px-2 py-1.5">
                    <ChevronDown className={cn("h-3.5 w-3.5 text-zinc-400 transition-transform", open && "rotate-180")} />
                  </TableCell>
                </TableRow>
                {open && (
                  <TableRow key={`d-${i}`} className="bg-zinc-50/80">
                    <TableCell colSpan={10} className="whitespace-normal px-3 py-2">
                      <dl className="grid grid-cols-1 gap-x-6 gap-y-1 text-xs sm:grid-cols-2 lg:grid-cols-3">
                        <div><dt className="font-semibold text-zinc-500">Signal</dt><dd>{FINDING_TYPE_LABELS[f.type ?? ""] ?? f.type}</dd></div>
                        <div>
                          <dt className="font-semibold text-zinc-500">Expected</dt>
                          <dd>{Object.entries(f.expected ?? {}).map(([k, v]) => `${k}: ${fmtFindingValue(k, v, equipmentNames)}`).join(" · ") || "—"}</dd>
                        </div>
                        <div>
                          <dt className="font-semibold text-zinc-500">Actual</dt>
                          <dd>{Object.entries(f.actual ?? {}).map(([k, v]) => `${k}: ${fmtFindingValue(k, v, equipmentNames)}`).join(" · ") || "—"}</dd>
                        </div>
                        <div>
                          <dt className="font-semibold text-zinc-500">Difference</dt>
                          <dd>{Object.entries(f.difference ?? {}).map(([k, v]) => `${k}: ${fmtFindingValue(k, v, equipmentNames)}`).join(" · ") || "—"}</dd>
                        </div>
                        <div className="min-w-0">
                          <dt className="font-semibold text-zinc-500">Evidence</dt>
                          <dd className="break-words">
                            {Object.entries(f.evidence ?? {})
                              .filter(([, v]) => v !== null && v !== undefined && v !== "")
                              .map(([k, v]) => `${k}: ${fmtFindingValue(k, v, equipmentNames)}`)
                              .join(" · ") || "—"}
                          </dd>
                        </div>
                        <div className="min-w-0">
                          <dt className="font-semibold text-zinc-500">Impact</dt>
                          <dd>{f.impact?.message ?? "—"}</dd>
                        </div>
                        <div className="sm:col-span-2 lg:col-span-3">
                          <dt className="font-semibold text-zinc-500">Action</dt>
                          <dd>{f.action ?? "—"}</dd>
                        </div>
                      </dl>
                    </TableCell>
                  </TableRow>
                )}
              </Fragment>
            );
          })}
        </TableBody>
      </Table>
    </div>
  );
}

interface ShortageRow {
  id: string; equipment_id: string | null; ordered_quantity: number; delivered_quantity: number;
  shortage_quantity: number; status: string; expected_delivery_date: string | null;
  purchase_order_id?: string | null; delivery_id?: string | null; created_at?: string | null;
}
interface ShortageDecision {
  action: string; from: string | null; to: string | null; decision: string | null;
  reason: string | null; user_id: string | null; user: { email: string; name: string } | null;
  source: string; created_at: string;
}
interface ShortageDetail extends ShortageRow {
  purchase_order_number?: string | null; delivery_number?: string | null;
  specification_item_id?: string | null;
  issue?: { id: string; number: string; type: string; status: string; source_type: string;
            resolution: string | null; resolved_at: string | null } | null;
  decisions?: ShortageDecision[];
}

/* ---------- Shortage Resolution (roadmap §19): карточка недопоставки и решения ----------
 * Машина SHORTAGE (domain/workflows.py): ручные решения только из OPEN/PARTIALLY_CLOSED.
 * CANCELLED (отмена потребности) и RESOLVED_ADMIN (административное разрешение) —
 * различные статусы; CLOSED ставит только Demand recalc при физическом покрытии.
 * Валидация всегда серверная (POST /shortages/{id}/resolve): 403 права, 422 машина/основание. */

const SHORTAGE_MANUAL_STATUSES = new Set(["OPEN", "PARTIALLY_CLOSED"]);
const DECISION_LABELS: Record<string, string> = {
  CANCEL_NEED: "Отмена потребности",
  ADMIN_RESOLVE: "Административное разрешение",
};
const SHORTAGE_ACTION_LABELS: Record<string, string> = {
  RESOLVE: "Решение ответственного",
  AUTO_CLOSE: "Автозакрытие (физическое покрытие)",
  AUTO_PROGRESS: "Автопрогресс (ожидается поставка)",
};

function ShortageResolveDialog({ row, equipmentName, canUpdate, onClose, onChanged }: {
  row: ShortageRow; equipmentName: string; canUpdate: boolean;
  onClose: () => void; onChanged: () => void;
}) {
  const { toast } = useToast();
  const [detail, setDetail] = useState<ShortageDetail | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [decisionOpen, setDecisionOpen] = useState<"CANCEL_NEED" | "ADMIN_RESOLVE" | null>(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  function load() {
    setLoadError(null);
    api<ShortageDetail>(`/shortages/${row.id}`)
      .then((d) => setDetail(d))
      .catch((e) => setLoadError(e instanceof Error ? e.message : "Не удалось загрузить карточку"));
  }
  useEffect(() => { load(); }, [row.id]);

  const status = detail?.status ?? row.status;
  const active = SHORTAGE_MANUAL_STATUSES.has(status);

  async function submitDecision() {
    if (!decisionOpen || !detail) return;
    if (reason.trim().length < 10) {
      setActionError("Основание обязательно — минимум 10 символов");
      return;
    }
    setBusy(true); setActionError(null);
    try {
      await api(`/shortages/${detail.id}/resolve`, {
        method: "POST",
        body: { decision: decisionOpen, reason: reason.trim() },
      });
      toast({
        title: decisionOpen === "CANCEL_NEED" ? "Потребность отменена" : "Дефицит разрешён административно",
        description: "Решение зафиксировано сервером в неизменяемом аудите",
      });
      setDecisionOpen(null); setReason("");
      load();
      onChanged();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Ошибка сервера");
    } finally {
      setBusy(false);
    }
  }

  const decisions = detail?.decisions ?? [];
  const lastResolution = decisions.find((d) => d.action === "RESOLVE");

  return (
    <Dialog open onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle className="flex flex-wrap items-center gap-2">
            Недопоставка — {equipmentName}
            <Badge variant="outline" className={toneBadge(status)}>{statusLabel(status)}</Badge>
          </DialogTitle>
          <DialogDescription>
            {active
              ? "Статус ведётся автоматически: аудит поставок и пересчёт Demand. Ручные решения — только с основанием."
              : status === "CLOSED"
                ? "Дефицит закрыт физическим покрытием (принято + на приёмке ≥ требуется) — ручные решения недоступны."
                : "Статус установлен решением ответственного — машина SHORTAGE не допускает повторных решений по этой записи."}
          </DialogDescription>
        </DialogHeader>

        {loadError && <Alert role="alert" variant="destructive"><AlertDescription>{loadError}</AlertDescription></Alert>}
        {!detail && !loadError && <Skeleton className="h-40" />}

        {detail && (
          <div className="space-y-4">
            <div className="grid grid-cols-2 gap-2 text-sm sm:grid-cols-4">
              <div className="rounded-md border p-2"><div className="text-xs text-zinc-500">Заказано</div><div className="font-semibold">{fmtNum(detail.ordered_quantity)}</div></div>
              <div className="rounded-md border p-2"><div className="text-xs text-zinc-500">Поставлено</div><div className="font-semibold">{fmtNum(detail.delivered_quantity)}</div></div>
              <div className="rounded-md border border-red-200 bg-red-50/50 p-2"><div className="text-xs text-zinc-500">Не хватает</div><div className="font-semibold text-red-600">{fmtNum(detail.shortage_quantity)}</div></div>
              <div className="rounded-md border p-2"><div className="text-xs text-zinc-500">Ожидание</div><div className="font-semibold">{fmtDate(detail.expected_delivery_date) || "—"}</div></div>
            </div>

            <dl className="grid grid-cols-1 gap-x-4 gap-y-1 text-sm sm:grid-cols-2">
              <div className="min-w-0"><dt className="inline text-zinc-500">Заказ: </dt>
                <dd className="inline">{detail.purchase_order_number ?? "—"}</dd></div>
              <div className="min-w-0"><dt className="inline text-zinc-500">Поставка: </dt>
                <dd className="inline">{detail.delivery_number ?? "—"}</dd></div>
              {detail.issue && (
                <div className="min-w-0 sm:col-span-2"><dt className="inline text-zinc-500">Задача ({statusLabel(detail.issue.source_type)}): </dt>
                  <dd className="inline">{detail.issue.number} · {statusLabel(detail.issue.status)}</dd></div>
              )}
            </dl>

            {active && Number(detail.shortage_quantity) > 0 && (
              <Alert variant="destructive">
                <PackageX className="h-4 w-4" />
                <AlertDescription>
                  Физический дефицит существует: не хватает {fmtNum(detail.shortage_quantity)}.
                  Решение не создаёт поставку, приёмку или покрытие — они появляются только из фактических данных.
                </AlertDescription>
              </Alert>
            )}
            {status === "RESOLVED_ADMIN" && (
              <Alert>
                <AlertDescription>
                  Запись разрешена административно: факт нехватки сохраняется в аналитике.
                  Дозаказ по этой недопоставке не выполняется.
                </AlertDescription>
              </Alert>
            )}
            <p className="text-xs text-zinc-500">
              Покрытие потребности (Закупки → Потребность) изменяется только фактическими поставками
              и спецификацией — ручные решения его не переписывают.
            </p>

            {decisions.length > 0 && (
              <div className="space-y-2">
                <h4 className="text-sm font-semibold">История решений</h4>
                <ul className="max-h-44 space-y-2 overflow-y-auto pr-1">
                  {decisions.map((d, i) => (
                    <li key={i} className="rounded-md border p-2 text-xs">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge variant="outline" className={toneBadge(d.action === "RESOLVE" ? d.to : d.action)}>
                          {SHORTAGE_ACTION_LABELS[d.action] ?? d.action}
                        </Badge>
                        <span className="text-zinc-500">{fmtDateTime(d.created_at)}</span>
                        {d.user && <span className="text-zinc-500">· {d.user.name}</span>}
                      </div>
                      <div className="mt-1 text-zinc-700">
                        {statusLabel(d.from)} → {statusLabel(d.to)}
                        {d.decision ? ` · ${DECISION_LABELS[d.decision] ?? d.decision}` : ""}
                      </div>
                      {d.reason && <div className="mt-1 italic text-zinc-500">«{d.reason}»</div>}
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {canUpdate && active && (
              <div className="flex flex-wrap gap-2">
                <Button variant="outline" onClick={() => { setReason(""); setActionError(null); setDecisionOpen("CANCEL_NEED"); }}
                        aria-label="Отменить потребность по недопоставке">
                  Отменить потребность
                </Button>
                <Button onClick={() => { setReason(""); setActionError(null); setDecisionOpen("ADMIN_RESOLVE"); }}
                        aria-label="Административно разрешить недопоставку">
                  Административное разрешение
                </Button>
              </div>
            )}
            {!canUpdate && active && (
              <p className="text-xs text-zinc-500">
                Действия требуют права supply.update — обратитесь к ответственному за поставки.
              </p>
            )}
            {lastResolution && !active && (
              <p className="text-xs text-zinc-500">
                Основание последнего решения: «{lastResolution.reason ?? "—"}»
              </p>
            )}
          </div>
        )}

        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={busy}>Закрыть</Button>
        </DialogFooter>

        {/* Диалог подтверждения с обязательным основанием (контракт: reason ≥10) */}
        <Dialog open={decisionOpen !== null} onOpenChange={(o) => { if (!o && !busy) setDecisionOpen(null); }}>
          <DialogContent className="sm:max-w-md">
            <DialogHeader>
              <DialogTitle>
                {decisionOpen === "CANCEL_NEED" ? "Отменить потребность по недопоставке?" : "Административно разрешить недопоставку?"}
              </DialogTitle>
              <DialogDescription>
                {decisionOpen === "CANCEL_NEED"
                  ? "Потребность снята или признана дубликатом: дозаказ по этой недопоставке выполняться не будет. Фиктивное покрытие не создаётся."
                  : "Решение закрывает закупочное сопровождение записи. Сам факт нехватки не исчезает — аналитика сохранит его как административное решение (RESOLVED_ADMIN), физическое покрытие не создаётся."}
              </DialogDescription>
            </DialogHeader>
            <div className="space-y-2">
              <Label htmlFor="shortage-reason">Основание решения (обязательно)</Label>
              <Textarea
                id="shortage-reason"
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                placeholder="Почему недопоставка не будет дозаказана / почему решение принимается без поставки (минимум 10 символов)"
                rows={3}
                aria-label="Основание решения по недопоставке"
              />
              <p className="text-xs text-zinc-400">
                Основание фиксируется сервером в неизменяемом аудите вместе с автором и результатом.
              </p>
              {actionError && <Alert role="alert" variant="destructive"><AlertDescription>{actionError}</AlertDescription></Alert>}
            </div>
            <DialogFooter>
              <Button variant="outline" onClick={() => setDecisionOpen(null)} disabled={busy}>Отмена</Button>
              <Button
                onClick={submitDecision}
                disabled={busy || reason.trim().length < 10}
                aria-label="Подтвердить решение по недопоставке"
              >
                {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                Подтвердить решение
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      </DialogContent>
    </Dialog>
  );
}

/* ================= СКЛАД (ТЗ 4.34, 55 ч.2, 12.25 Warehouse Truth; W13-2) ================= */

interface StockRow {
  id: string; warehouse_id: string; warehouse: string; equipment_id: string; equipment: string;
  quantity: number; reserved: number; available: number; updated_at: string;
}
interface StockMovementRow {
  id: string; kind: "IN" | "OUT" | "ADJUST"; quantity: number; balance_after: number;
  warehouse: string; equipment: string; project_id: string | null; project_number: string | null;
  delivery_id: string | null; reason: string | null; created_at: string; created_by: string | null;
}

/* ================= СКЛАДЫ (справочник; W13-7 D-WH-UI) ================= */
/* D-WH-UI: API /warehouses существовал (ResourceSpec, права warehouse.*), но UI
 * не было — склад нельзя было завести без прямого вызова API, а приёмка поставки
 * без склада честно пропускает приход (честная заметка в ответе). Карточка даёт
 * полный UI-цикл: список + создание. */
interface WarehouseRow { id: string; name: string; address: string | null; status: string }

function WarehousesCard({ me }: { me?: Me }) {
  const { toast } = useToast();
  const [rows, setRows] = useState<WarehouseRow[] | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const canRead = !!me && can(me.permissions, "warehouse.read");
  const canCreate = !!me && can(me.permissions, "warehouse.create");

  const reload = useCallback(() => {
    apiList<WarehouseRow>("/warehouses?page_size=100").then((r) => setRows(r.rows)).catch(() => setRows([]));
  }, []);
  useEffect(() => { if (canRead) reload(); }, [canRead, reload]);

  if (!canRead) return null;

  return (
    <Card data-testid="warehouses-card">
      <CardHeader className="flex flex-row items-center justify-between space-y-0">
        <div>
          <CardTitle className="flex items-center gap-2 text-base">
            <WarehouseIcon className="h-4 w-4" /> Склады
          </CardTitle>
          <CardDescription>
            Точки оприходования поставок. Приёмка по складу создаёт приход (IN) в append-only журнале остатков.
          </CardDescription>
        </div>
        {canCreate && (
          <Button size="sm" onClick={() => setCreateOpen(true)} aria-label="Создать склад">
            <Plus className="mr-1.5 h-4 w-4" /> Создать склад
          </Button>
        )}
      </CardHeader>
      <CardContent>
        {rows === null && <Skeleton className="h-20" />}
        {rows !== null && rows.length === 0 && (
          <p className="text-sm text-zinc-500">Складов нет — создайте склад, чтобы приёмка поставок оприходовала остатки.</p>
        )}
        {rows !== null && rows.length > 0 && (
          <div className="flex flex-wrap gap-2">
            {rows.map((w) => (
              <div key={w.id} className="flex items-center gap-2 rounded-lg border px-3 py-2">
                <div>
                  <div className="text-sm font-medium">{w.name}</div>
                  {w.address && <div className="text-xs text-zinc-400">{w.address}</div>}
                </div>
                <Badge variant="outline" className={w.status === "ACTIVE" ? "border-emerald-200 bg-emerald-50 text-emerald-700" : "border-zinc-200 text-zinc-500"}>
                  {w.status === "ACTIVE" ? "Активен" : statusLabel(w.status)}
                </Badge>
              </div>
            ))}
          </div>
        )}
      </CardContent>
      {createOpen && (
        <CreateWarehouseDialog onClose={() => setCreateOpen(false)}
                               onCreated={() => { setCreateOpen(false); reload(); toast({ title: "Склад создан" }); }} />
      )}
    </Card>
  );
}

function CreateWarehouseDialog({ onClose, onCreated }: { onClose: () => void; onCreated: () => void }) {
  const [name, setName] = useState("");
  const [address, setAddress] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!name.trim()) { setErr("Укажите название склада"); return; }
    setBusy(true); setErr(null);
    try {
      await api("/warehouses", { method: "POST", body: { name: name.trim(), ...(address.trim() ? { address: address.trim() } : {}), status: "ACTIVE" } });
      onCreated();
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось создать склад");
    } finally { setBusy(false); }
  }

  return (
    <Dialog open onOpenChange={(o) => { if (!busy && o === false) onClose(); }}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Новый склад</DialogTitle>
          <DialogDescription>Склад — точка прихода поставок и выдачи материалов на проект.</DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <div className="space-y-1.5">
            <Label htmlFor="wh-name">Название <span className="text-red-500">*</span></Label>
            <Input id="wh-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="Центральный склад" aria-label="Название склада" />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="wh-address">Адрес</Label>
            <Input id="wh-address" value={address} onChange={(e) => setAddress(e.target.value)} placeholder="Необязательно" aria-label="Адрес склада" />
          </div>
          {err && <p className="text-sm text-red-600">{err}</p>}
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy}>{busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Создать склад</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** Карточка склада: остатки, выдача на проект, инвентарная корректировка, append-only журнал.
 *  Финансовая семантика (честно): ACTUAL-стоимость материала создаётся приёмкой поставки
 *  (Cost source_type=DELIVERY) — выдача дублирующую проводку не создаёт (защита от двойного
 *  учёта); backend честно поясняет это в cost_note. */
function WarehouseCard({ me }: { me?: Me }) {
  const { toast } = useToast();
  const [stock, setStock] = useState<StockRow[] | null>(null);
  const [movements, setMovements] = useState<StockMovementRow[] | null>(null);
  const [projects, setProjects] = useState<{ id: string; number: string; name?: string | null }[]>([]);
  const [issueFor, setIssueFor] = useState<StockRow | null>(null);
  const [adjustFor, setAdjustFor] = useState<StockRow | null>(null);
  const [ledgerOpen, setLedgerOpen] = useState(false);
  // Приёмка поставки теперь пишёт приход на склад — после неё остатки перечитываются
  const [refreshKey, setRefreshKey] = useState(0);
  const canUpdate = !!me && can(me.permissions, "supply.update");

  useEffect(() => {
    apiList<StockRow>("/stock").then((r) => setStock(r.rows)).catch(() => setStock([]));
    apiList<StockMovementRow>("/stock/movements?limit=30").then((r) => setMovements(r.rows)).catch(() => setMovements([]));
    apiList<{ id: string; number: string; name?: string | null }>("/projects?page_size=100")
      .then((r) => setProjects(r.rows)).catch(() => setProjects([]));
  }, [refreshKey]);

  if (stock !== null && stock.length === 0 && (movements?.length ?? 0) === 0) {
    // Нет ни остатков, ни движений — склад не занимает место в разделе, но остаётся
    // доступным через журнал после первого прихода (приёмка поставки со складом).
    return null;
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base">
          <Boxes className="h-4 w-4" /> Склад
        </CardTitle>
        <CardDescription>
          Остатки по складам: приход создаёт приёмка поставки; выдача на проект — здесь.
          Стоимость материала учитывается приёмкой (ACTUAL) — выдача не задваивает затраты.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {stock === null && <Skeleton className="h-28" />}
        {stock !== null && stock.length === 0 && (
          <p className="text-sm text-zinc-500">Остатков пока нет — приход появится после приёмки поставки с указанием склада.</p>
        )}
        {stock !== null && stock.length > 0 && (
          <div className="overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Склад</TableHead>
                  <TableHead>Оборудование</TableHead>
                  <TableHead className="text-right">На складе</TableHead>
                  <TableHead className="text-right">Резерв</TableHead>
                  <TableHead className="text-right">Доступно</TableHead>
                  {canUpdate && <TableHead className="text-right">Действия</TableHead>}
                </TableRow>
              </TableHeader>
              <TableBody>
                {stock.map((s) => (
                  <TableRow key={s.id}>
                    <TableCell className="text-xs text-zinc-500">{s.warehouse}</TableCell>
                    <TableCell className="font-medium">{s.equipment}</TableCell>
                    <TableCell className="text-right tabular-nums">{fmtNum(s.quantity)}</TableCell>
                    <TableCell className="text-right tabular-nums text-zinc-400">{fmtNum(s.reserved)}</TableCell>
                    <TableCell className={cn("text-right tabular-nums font-semibold", s.available <= 0 && "text-red-600")}>
                      {fmtNum(s.available)}
                    </TableCell>
                    {canUpdate && (
                      <TableCell className="text-right">
                        <div className="flex justify-end gap-1.5">
                          <Button size="sm" variant="outline" disabled={s.available <= 0}
                                  onClick={() => setIssueFor(s)}
                                  aria-label={`Выдать ${s.equipment} на проект`}>
                            Выдать
                          </Button>
                          <Button size="sm" variant="ghost" onClick={() => setAdjustFor(s)}
                                  aria-label={`Корректировка остатка ${s.equipment}`}>
                            Корректировка
                          </Button>
                        </div>
                      </TableCell>
                    )}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        )}
        {(movements?.length ?? 0) > 0 && (
          <div>
            <Button variant="ghost" size="sm" onClick={() => setLedgerOpen((v) => !v)}
                    aria-expanded={ledgerOpen}>
              <ChevronDown className={cn("mr-1.5 h-3.5 w-3.5 transition-transform", ledgerOpen && "rotate-180")} />
              Журнал движений ({movements!.length})
            </Button>
            {ledgerOpen && (
              <div className="mt-2 max-h-72 overflow-y-auto">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Время</TableHead>
                      <TableHead>Тип</TableHead>
                      <TableHead className="text-right">Δ</TableHead>
                      <TableHead className="text-right">Остаток после</TableHead>
                      <TableHead>Оборудование</TableHead>
                      <TableHead className="hidden md:table-cell">Проект / причина</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {movements!.map((m) => (
                      <TableRow key={m.id}>
                        <TableCell className="whitespace-nowrap text-xs text-zinc-400">{fmtDateTime(m.created_at)}</TableCell>
                        <TableCell>
                          <Badge variant="outline" className={cn("text-[10px]",
                            m.kind === "IN" && "border-emerald-200 bg-emerald-50 text-emerald-700",
                            m.kind === "OUT" && "border-amber-200 bg-amber-50 text-amber-700",
                            m.kind === "ADJUST" && "border-zinc-200 bg-zinc-50 text-zinc-600")}>
                            {m.kind}
                          </Badge>
                        </TableCell>
                        <TableCell className={cn("text-right tabular-nums font-medium",
                          m.quantity > 0 ? "text-emerald-700" : m.quantity < 0 ? "text-amber-700" : "text-zinc-400")}>
                          {m.quantity > 0 ? "+" : ""}{fmtNum(m.quantity)}
                        </TableCell>
                        <TableCell className="text-right tabular-nums">{fmtNum(m.balance_after)}</TableCell>
                        <TableCell className="text-xs">{m.equipment}</TableCell>
                        <TableCell className="hidden text-xs text-zinc-500 md:table-cell">
                          {m.project_number && <span className="font-medium">{m.project_number}</span>}
                          {m.reason && <> · {m.reason}</>}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
          </div>
        )}
      </CardContent>

      {issueFor && (
        <StockIssueDialog
          stock={issueFor}
          projects={projects}
          onClose={() => setIssueFor(null)}
          onDone={(res) => {
            setIssueFor(null);
            setRefreshKey((k) => k + 1);
            toast({
              title: "Материал выдан на проект",
              description: `${res.equipment} × ${fmtNum(res.quantity)} → остаток ${fmtNum(res.balance_after)}${res.cost_note ? `. ${res.cost_note}` : ""}`,
            });
          }}
        />
      )}
      {adjustFor && (
        <StockAdjustDialog
          stock={adjustFor}
          onClose={() => setAdjustFor(null)}
          onDone={(res) => {
            setAdjustFor(null);
            setRefreshKey((k) => k + 1);
            toast({
              title: "Остаток скорректирован",
              description: `${res.equipment}: Δ ${res.delta > 0 ? "+" : ""}${fmtNum(res.delta)} → ${fmtNum(res.balance_after)} (движение ADJUST записано в журнал)`,
            });
          }}
        />
      )}
    </Card>
  );
}

function StockIssueDialog({ stock, projects, onClose, onDone }: {
  stock: StockRow;
  projects: { id: string; number: string; name?: string | null }[];
  onClose: () => void;
  onDone: (res: { equipment: string; quantity: number; balance_after: number; cost_note: string | null }) => void;
}) {
  const { toast } = useToast();
  const [projectId, setProjectId] = useState("");
  const [qty, setQty] = useState("1");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const n = Number(qty);
    if (!projectId) { setErr("Выберите проект"); return; }
    if (!Number.isFinite(n) || n <= 0) { setErr("Количество должно быть положительным числом"); return; }
    if (n > stock.available) { setErr(`Доступно только ${fmtNum(stock.available)}`); return; }
    setBusy(true); setErr(null);
    try {
      const res = await api<{ equipment: string; quantity: number; balance_after: number; cost_note: string | null }>(
        "/stock/issue", { method: "POST", body: { stock_item_id: stock.id, project_id: projectId, quantity: n, reason: reason.trim() || null } });
      onDone(res);
    } catch (e2) {
      toast({ title: "Выдача не выполнена", description: e2 instanceof Error ? e2.message : "—", variant: "destructive" });
    } finally { setBusy(false); }
  }

  return (
    <Dialog open onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Выдача на проект</DialogTitle>
          <DialogDescription>
            {stock.equipment} · {stock.warehouse} · доступно {fmtNum(stock.available)}
            (резерв {fmtNum(stock.reserved)} не списывается)
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <div className="space-y-1.5">
            <Label>Проект</Label>
            <Select value={projectId} onValueChange={setProjectId}>
              <SelectTrigger aria-label="Проект выдачи"><SelectValue placeholder="Выберите проект" /></SelectTrigger>
              <SelectContent>
                {projects.map((p) => (
                  <SelectItem key={p.id} value={p.id}>{[p.number, p.name].filter(Boolean).join(" · ")}</SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="grid grid-cols-2 gap-4">
            <div className="space-y-1.5">
              <Label htmlFor="issue-qty">Количество</Label>
              <Input id="issue-qty" type="number" min="0.001" step="0.001" value={qty}
                     onChange={(e) => setQty(e.target.value)} max={stock.available} />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="issue-reason">Причина</Label>
              <Input id="issue-reason" value={reason} onChange={(e) => setReason(e.target.value)}
                     placeholder={`Монтаж по проекту`} />
            </div>
          </div>
          <p className="rounded-md bg-zinc-50 px-3 py-2 text-xs text-zinc-500">
            Стоимость материала учтена приёмкой поставки (ACTUAL). Выдача фиксирует перемещение
            на проект в журнале и не создаёт вторую затрату — двойного учёта нет.
          </p>
          {err && <p className="text-sm text-red-600">{err}</p>}
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy}>{busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Выдать</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function StockAdjustDialog({ stock, onClose, onDone }: {
  stock: StockRow;
  onClose: () => void;
  onDone: (res: { equipment: string; delta: number; balance_after: number }) => void;
}) {
  const { toast } = useToast();
  const [qty, setQty] = useState(String(stock.quantity));
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const n = Number(qty);
    if (!Number.isFinite(n) || n < 0) { setErr("Количество — неотрицательное число"); return; }
    if (!reason.trim()) { setErr("Причина корректировки обязательна (инвентаризация/списание)"); return; }
    setBusy(true); setErr(null);
    try {
      const res = await api<{ equipment: string; delta: number; balance_after: number }>(
        "/stock/adjust", { method: "POST", body: { stock_item_id: stock.id, new_quantity: n, reason: reason.trim() } });
      onDone(res);
    } catch (e2) {
      toast({ title: "Корректировка не выполнена", description: e2 instanceof Error ? e2.message : "—", variant: "destructive" });
    } finally { setBusy(false); }
  }

  return (
    <Dialog open onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Корректировка остатка</DialogTitle>
          <DialogDescription>
            {stock.equipment} · {stock.warehouse} · учёт: {fmtNum(stock.quantity)}.
            Движение ADJUST append-only: факт пересчёта сохраняется в журнале.
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <div className="space-y-1.5">
            <Label htmlFor="adjust-qty">Фактический остаток (по пересчёту)</Label>
            <Input id="adjust-qty" type="number" min="0" step="0.001" value={qty} onChange={(e) => setQty(e.target.value)} />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="adjust-reason">Причина (обязательна)</Label>
            <Textarea id="adjust-reason" value={reason} onChange={(e) => setReason(e.target.value)}
                      rows={2} placeholder="Инвентаризация 07.11 / списание брака по акту №…" />
          </div>
          {err && <p className="text-sm text-red-600">{err}</p>}
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy}>{busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Записать</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function SupplyView({ me }: { me?: Me }) {
  const { toast } = useToast();
  const [deliveries, setDeliveries] = useState<DeliveryRow[] | null>(null);
  const [shortages, setShortages] = useState<ShortageRow[] | null>(null);
  const [audits, setAudits] = useState<Record<string, AuditResult>>({});
  const [auditBusy, setAuditBusy] = useState<string | null>(null);
  const [equipmentNames, setEquipmentNames] = useState<Record<string, string>>({});
  // Регистрация поставки по заказу (недостающее звено «Заказ → Поставка» из UI)
  const [orders, setOrders] = useState<PoRow[]>([]);
  const [registerOpen, setRegisterOpen] = useState(false);
  const [receiveFor, setReceiveFor] = useState<DeliveryRow | null>(null);
  // Roadmap §16: осмотр и решение по приёмке + карточка с трассировкой
  const [inspectFor, setInspectFor] = useState<DeliveryRow | null>(null);
  const [detailsFor, setDetailsFor] = useState<DeliveryRow | null>(null);
  const [transitionBusy, setTransitionBusy] = useState<string | null>(null);
  // W13-7 D-WH-UI: оприходование принятой поставки на склад (POST /deliveries/{id}/stock-in)
  const [stockInBusy, setStockInBusy] = useState<string | null>(null);
  // Roadmap §19: карточка недопоставки и ручные решения (машина SHORTAGE)
  const [shortageCardFor, setShortageCardFor] = useState<ShortageRow | null>(null);

  // POST /deliveries/{id}/audit доступен при supply.read (сверяно с supply.py)
  const canSupplyAudit = !!me && can(me.permissions, "supply.read");
  const canSupplyCreate = !!me && can(me.permissions, "supply.create");
  // Переходы/приёмка/осмотр/решения по дефицитам — supply.update (OWNER/ADMIN/WAREHOUSE_MANAGER,
  // сверено с permissions.py SYSTEM_ROLES): VIEWER видит список и карточку, но без действий
  const canSupplyUpdate = !!me && can(me.permissions, "supply.update");

  useEffect(() => {
    apiList<DeliveryRow>("/deliveries?page_size=50").then((r) => {
      setDeliveries(r.rows);
      r.rows.forEach(async (d) => {
        try {
          const a = await api<AuditResult>(`/deliveries/${d.id}/audit`);
          setAudits((prev) => ({ ...prev, [d.id]: a }));
        } catch { /* ignore */ }
      });
    }).catch(() => setDeliveries([]));
    apiList<ShortageRow>("/shortages?page_size=50").then((r) => setShortages(r.rows)).catch(() => setShortages([]));
    apiList<{ id: string; name: string }>("/equipment?page_size=100").then((r) => {
      const map: Record<string, string> = {};
      r.rows.forEach((e) => (map[e.id] = e.name));
      setEquipmentNames(map);
    }).catch(() => {});
    apiList<PoRow>("/purchase-orders?page_size=50").then((r) => setOrders(r.rows)).catch(() => setOrders([]));
  }, []);

  function reloadDeliveries() {
    apiList<DeliveryRow>("/deliveries?page_size=50").then((r) => {
      setDeliveries(r.rows);
      r.rows.forEach(async (d) => {
        try {
          const a = await api<AuditResult>(`/deliveries/${d.id}/audit`);
          setAudits((prev) => ({ ...prev, [d.id]: a }));
        } catch { /* ignore */ }
      });
    }).catch(() => {});
  }

  /** Roadmap §19: перечитывание реестра недопоставок после решения. */
  function reloadShortages() {
    apiList<ShortageRow>("/shortages?page_size=50").then((r) => setShortages(r.rows)).catch(() => {});
  }

  /** Приёмка: с заказом — диалог с фактом по позициям; без заказа — простая приёмка (входной контроль без сверки). */
  async function receive(id: string) {
    try {
      await api(`/deliveries/${id}/receive`, { method: "POST", body: {} });
      reloadDeliveries();
    } catch (e) {
      // Ошибка приёмки больше не глотается молча — пользователь видит причину
      toast({
        title: "Приёмка не выполнена",
        description: e instanceof Error ? e.message : "Ошибка сервера",
        variant: "destructive",
      });
    }
  }

  /** Легальный переход статуса поставки (машина DELIVERY, roadmap §16): EXPECTED→IN_TRANSIT, RECEIVED→INSPECTION. */
  async function transitionDelivery(id: string, toStatus: string) {
    setTransitionBusy(id);
    try {
      await api(`/deliveries/${id}/transition`, { method: "POST", body: { to_status: toStatus } });
      reloadDeliveries();
    } catch (e) {
      toast({
        title: "Переход не выполнен",
        description: e instanceof Error ? e.message : "Ошибка сервера",
        variant: "destructive",
      });
    } finally {
      setTransitionBusy(null);
    }
  }

  /** Оприходование принятой поставки на склад (W13-2/W13-7): POST /deliveries/{id}/stock-in.
   *  Идемпотентно: позиции с уже существующим IN-движением пропускаются сервером.
   *  Склад разрешается сервером: явный → единственный активный → честная ошибка. */
  async function stockInDelivery(id: string) {
    setStockInBusy(id);
    try {
      const res = await api<{ movements_created: number; note?: string | null }>(
        `/deliveries/${id}/stock-in`, { method: "POST", body: {} });
      toast({
        title: `Оприходовано: движений — ${res.movements_created}`,
        description: res.note || "Остатки склада обновлены (см. карточку «Склад»).",
      });
    } catch (e) {
      toast({
        title: "Оприходование не выполнено",
        description: e instanceof Error ? e.message : "Ошибка сервера",
        variant: "destructive",
      });
    } finally {
      setStockInBusy(null);
    }
  }

  /** Пере-аудит: пересчитывает Ordered vs Delivered vs Specification (ТЗ 10.58). */
  async function reAudit(id: string) {
    setAuditBusy(id);
    try {
      const res = await api<{ status: string; deviations: AuditDeviation[] }>(
        `/deliveries/${id}/audit`, { method: "POST", body: {} });
      // обновляем карточку аудита последним результатом
      try {
        const full = await api<AuditResult>(`/deliveries/${id}/audit`);
        setAudits((prev) => ({ ...prev, [id]: full }));
      } catch { /* карточка останется прежней */ }
      const n = res.deviations?.length ?? 0;
      if (n > 0) {
        toast({
          title: `Пере-аудит: найдено отклонений — ${n}`,
          description: "Детали отклонений показаны в карточке поставки",
          variant: "destructive",
        });
      } else {
        toast({ title: "Пере-аудит выполнен", description: "Расхождений Ordered vs Delivered vs Specification не обнаружено" });
      }
    } catch (e) {
      toast({ title: "Пере-аудит не выполнен", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally {
      setAuditBusy(null);
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Поставки</h1>
          <p className="text-sm text-zinc-500">Приёмка, автоматический аудит Ordered vs Delivered vs Specification, реестр недопоставок</p>
        </div>
        {canSupplyCreate && (
          <Button size="sm" onClick={() => setRegisterOpen(true)} aria-label="Зарегистрировать поставку">
            <Plus className="mr-1.5 h-4 w-4" /> Зарегистрировать поставку
          </Button>
        )}
      </div>

      {shortages && shortages.length > 0 && (
        <Card className="border-red-200">
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base text-red-700">
              <PackageX className="h-4 w-4" /> Недопоставки
            </CardTitle>
            <CardDescription>
              Откройте карточку для истории решений: отмена потребности или административное разрешение — только с основанием и правом supply.update
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-2">
            {shortages.map((s) => (
              <div key={s.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-red-200 bg-red-50/50 p-3 text-sm">
                <div className="min-w-0">
                  <button
                    type="button"
                    onClick={() => setShortageCardFor(s)}
                    className="font-medium underline-offset-2 hover:underline"
                    aria-label={`Открыть карточку недопоставки: ${equipmentNames[s.equipment_id ?? ""] ?? "Оборудование"}`}
                  >
                    {equipmentNames[s.equipment_id ?? ""] ?? "Оборудование"}
                  </button>
                  <span className="ml-2 text-zinc-600">
                    заказано {fmtNum(s.ordered_quantity)} · поставлено {fmtNum(s.delivered_quantity)} · не хватает{" "}
                    <b className="text-red-600">{fmtNum(s.shortage_quantity)}</b>
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  <span className="text-xs text-zinc-500">ожидание: {fmtDate(s.expected_delivery_date)}</span>
                  <Badge variant="outline" className={toneBadge(s.status)}>{statusLabel(s.status)}</Badge>
                </div>
              </div>
            ))}
          </CardContent>
        </Card>
      )}

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base"><Truck className="h-4 w-4" /> Поставки</CardTitle>
          <CardDescription>
            Поставки регистрируются по размещённым заказам — кнопка «Зарегистрировать поставку» (заказ → факт по позициям → приёмка + аудит)
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {!deliveries && <Skeleton className="h-32" />}
          {deliveries && deliveries.length === 0 && (
            <p className="text-sm text-zinc-500">
              Поставок ещё нет. Разместите заказ по заявке в разделе «Закупки», затем нажмите
              «Зарегистрировать поставку» — выберите заказ и внесите факт по позициям.
            </p>
          )}
          {deliveries?.map((d) => {
            const a = audits[d.id];
            const orderNo = orders.find((o) => o.id === d.purchase_order_id)?.number ?? null;
            return (
              <div key={d.id} className="rounded-lg border p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="min-w-0">
                    <button
                      type="button"
                      onClick={() => setDetailsFor(d)}
                      className="font-medium underline-offset-2 hover:underline"
                      aria-label={`Открыть детали поставки ${d.number}`}
                    >
                      {d.number}
                    </button>
                    <span className="ml-2 text-xs text-zinc-500">
                      {fmtDate(d.delivery_date)} · ТТН {d.waybill_number || "—"}
                      {orderNo ? <> · заказ {orderNo}</> : null}
                    </span>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge variant="outline" className={toneBadge(d.status)}>{statusLabel(d.status)}</Badge>
                    {/* Roadmap §16: действия по машине состояний DELIVERY — только при supply.update;
                        VIEWER видит список, карточку и аудит без операций */}
                    {canSupplyUpdate && d.status === "EXPECTED" && (
                      <Button
                        size="sm" variant="outline" disabled={transitionBusy === d.id}
                        onClick={() => transitionDelivery(d.id, "IN_TRANSIT")}
                        aria-label={`Отметить поставку ${d.number} в пути`}
                      >
                        {transitionBusy === d.id ? <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" /> : <Truck className="mr-1.5 h-3.5 w-3.5" />}
                        В пути
                      </Button>
                    )}
                    {canSupplyUpdate && (d.status === "EXPECTED" || d.status === "IN_TRANSIT") && (
                      <Button size="sm" onClick={() => (d.purchase_order_id ? setReceiveFor(d) : receive(d.id))}
                              aria-label={`Принять факт поставки ${d.number}`}>
                        <PackageSearch className="mr-1.5 h-4 w-4" /> Принять (факт)
                      </Button>
                    )}
                    {canSupplyUpdate && d.status === "RECEIVED" && (
                      <Button
                        size="sm" variant="outline" disabled={transitionBusy === d.id}
                        onClick={() => transitionDelivery(d.id, "INSPECTION")}
                        aria-label={`Начать осмотр поставки ${d.number}`}
                      >
                        {transitionBusy === d.id ? <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" /> : <ClipboardCheck className="mr-1.5 h-3.5 w-3.5" />}
                        Начать осмотр
                      </Button>
                    )}
                    {canSupplyUpdate && d.status === "INSPECTION" && (
                      <Button size="sm" onClick={() => setInspectFor(d)} aria-label={`Осмотр и решение по поставке ${d.number}`}>
                        <ClipboardCheck className="mr-1.5 h-4 w-4" /> Осмотр и решение
                      </Button>
                    )}
                    {canSupplyUpdate && (d.status === "ACCEPTED" || d.status === "PARTIALLY_ACCEPTED") && (
                      <Button size="sm" variant="outline" disabled={stockInBusy === d.id}
                              onClick={() => stockInDelivery(d.id)}
                              aria-label={`Оприходовать поставку ${d.number} на склад`}>
                        {stockInBusy === d.id ? <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" /> : <Boxes className="mr-1.5 h-3.5 w-3.5" />}
                        Оприходовать на склад
                      </Button>
                    )}
                    {canSupplyAudit && (
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={auditBusy === d.id}
                        onClick={() => reAudit(d.id)}
                        aria-label={`Пере-аудит поставки ${d.number}`}
                      >
                        {auditBusy === d.id
                          ? <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          : <RefreshCw className="h-3.5 w-3.5" />}
                        Пере-аудит
                      </Button>
                    )}
                  </div>
                </div>
                {a && (
                  <div className="mt-3 rounded-md bg-zinc-50 p-3">
                    <div className="flex flex-wrap gap-2 text-xs">
                      <Badge variant="outline" className={toneBadge(a.status)}>Аудит: {statusLabel(a.status)}</Badge>
                      <Badge variant="outline" className={toneBadge(a.quantity_status)}>Кол-во: {statusLabel(a.quantity_status)}</Badge>
                      <Badge variant="outline" className={toneBadge(a.equipment_status)}>Оборудование: {statusLabel(a.equipment_status)}</Badge>
                      <Badge variant="outline" className={toneBadge(a.substitution_status)}>Замены: {statusLabel(a.substitution_status)}</Badge>
                      {/* P0-6: статусы новых типов (аддитивно; старые прогоны полей не содержат) */}
                      {a.overdelivery_status != null && (
                        <Badge variant="outline" className={toneBadge(a.overdelivery_status)}>Излишек: {statusLabel(a.overdelivery_status)}</Badge>
                      )}
                      {a.schedule_status != null && (
                        <Badge variant="outline" className={toneBadge(a.schedule_status)}>Срок: {statusLabel(a.schedule_status)}</Badge>
                      )}
                      {a.price_status != null && (
                        <Badge variant="outline" className={toneBadge(a.price_status)}>Цена: {statusLabel(a.price_status)}</Badge>
                      )}
                    </div>
                    {/* P0-6: таблица находок с drill-down (Signal → Expected → Actual → Difference → Evidence → Impact → Action) */}
                    {a.findings && a.findings.length > 0 && (
                      <FindingsTable findings={a.findings} equipmentNames={equipmentNames} />
                    )}
                    {/* compact-журнал прежней формы — только для старых прогонов без findings */}
                    {(!a.findings || a.findings.length === 0) && a.summary?.deviations?.map((dev, i) => (
                      <div key={i} className="mt-2 rounded border border-red-200 bg-red-50/60 px-3 py-2 text-xs text-red-800">
                        <span className="font-semibold">{FINDING_TYPE_LABELS[dev.type ?? ""] ?? dev.type?.replaceAll("_", " ")}</span>
                        {" "}{dev.item ?? dev.equipment}
                        {dev.ordered != null ? ` · заказано: ${fmtNum(dev.ordered)}` : ""}
                        {dev.delivered != null ? ` · поставлено: ${fmtNum(dev.delivered)}` : ""}
                        {dev.shortage != null ? ` · дефицит: ${fmtNum(dev.shortage)}` : ""}
                        {dev.excess != null ? ` · излишек: ${fmtNum(dev.excess)}` : ""}
                        {dev.days_late != null ? ` · опоздание: ${dev.days_late} дн.` : ""}
                        {dev.delta != null ? ` · отклонение цены: ${dev.delta > 0 ? "+" : ""}${fmtMoney(dev.delta)}` : ""}
                        {dev.financial_impact != null ? ` · влияние: ${fmtMoney(dev.financial_impact)}` : ""}
                        {dev.issue ? ` · ${dev.issue}` : ""}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </CardContent>
      </Card>

      {/* W13-7 D-WH-UI: справочник складов — точки оприходования поставок */}
      <WarehousesCard me={me} />

      {/* W13-2: склад — остатки, выдача на проект, инвентарные корректировки (ТЗ 4.34, 55 ч.2) */}
      <WarehouseCard me={me} />

      {registerOpen && (
        <RegisterDeliveryDialog
          orders={orders}
          onClose={() => setRegisterOpen(false)}
          onDone={() => { setRegisterOpen(false); reloadDeliveries(); }}
        />
      )}
      {receiveFor && (
        <ReceiveDeliveryDialog
          delivery={receiveFor}
          onClose={() => setReceiveFor(null)}
          onDone={() => { setReceiveFor(null); reloadDeliveries(); }}
        />
      )}
      {inspectFor && (
        <InspectionDialog
          delivery={inspectFor}
          onClose={() => setInspectFor(null)}
          onDone={() => { setInspectFor(null); reloadDeliveries(); }}
        />
      )}
      {detailsFor && (
        <DeliveryDetailsDialog
          delivery={detailsFor}
          orderNumber={orders.find((o) => o.id === detailsFor.purchase_order_id)?.number ?? null}
          me={me}
          onClose={() => setDetailsFor(null)}
        />
      )}
      {shortageCardFor && (
        <ShortageResolveDialog
          row={shortageCardFor}
          equipmentName={equipmentNames[shortageCardFor.equipment_id ?? ""] ?? "Оборудование"}
          canUpdate={canSupplyUpdate}
          onClose={() => setShortageCardFor(null)}
          onChanged={reloadShortages}
        />
      )}
    </div>
  );
}

/* ================= ИСПОЛНЕНИЕ ================= */
interface WpRow {
  id: string; name: string; code: string | null; status: string; progress_percent: number;
  planned_start: string | null; planned_end: string | null; owner_user_id: string | null;
}
interface TaskRow {
  id: string; title: string; status: string; priority: string; due_date: string | null;
  source_type: string | null; work_package_id: string | null;
}
interface InstalledRow {
  id: string; equipment_id: string | null; model: string | null; serial_number: string | null;
  location: string | null; quantity: number; status: string; verification_status: string;
  installation_date: string | null;
}
/** Исполнительная документация (GET /as-built-documents). */
interface AbDocRow {
  id: string; project_id: string; status: string; checked_at: string | null; document_id: string | null;
  // W1-6/GAP-047: аудируемая атрибуция утверждения (заполняет сервер при CHECKED→APPROVED)
  approved_by: string | null; approved_at: string | null;
  // C-7 (остаток мастер-сверки 22.10 «as-built MISSING/CHANGED в UI»): результат
  // сопоставления с исходным обязательством пишет сервер при сверке
  // (execution.py: conflict_summary) и отдаёт GET /as-built-documents.
  conflict_summary: AbConflictSummary | null;
}
interface AbConflict { type: string; item?: string; message?: string }
/** Форма conflict_summary от сверки: {conflicts:[{type,item,message}], summary:{...}};
 *  форма сид-данных прежней эпохи: {items:[{type,description,resolution}]}. */
interface AbConflictSummary {
  conflicts?: { type?: string; item?: string; message?: string }[];
  summary?: Record<string, number>;
  items?: { type?: string; description?: string; resolution?: string }[];
}
/** Строка as-built для сверки (POST /as-built/{id}/check, тело items). */
interface AbItemDraft {
  description: string; quantity: number; part_number: string | null; equipment_id: string | null;
}
/** Снимок позиций сверки (GET /as-built/{id}/items, ТЗ 6.29). */
interface AbItemSnapshot {
  id: string; description: string; quantity: number;
  status: string; equipment_id: string | null; installed_equipment_id: string | null;
}

/** Классы расхождений сверки (ТЗ 6.29, ТЗ 40): единые различимые подписи
 *  для диалога сверки и строки as-built — MISSING ≠ CHANGED ≠ EXTRA. */
const AB_CONFLICT_LABELS: Record<string, string> = {
  MISSING: "Отсутствует в as-built",
  CHANGED: "Расхождение количества",
  EXTRA: "Лишняя позиция",
  MATCHED: "Соответствует",
};

/** Разворачивает результат сверки в плоский список расхождений с подписями.
 *  Основа — СНИМОК ПОЗИЦИЙ сервера (as_built_items, ТЗ 6.29 — по-классовая истина
 *  последней сверки, GET /as-built/{id}/items); поверх — записи conflict_summary
 *  (обе формы: conflicts/summary от сверки и items сид-данных), без дублей по типу+тексту. */
function abConflictEntries(
  cs: AbConflictSummary | null | undefined,
  snapshot?: AbItemSnapshot[] | null,
): { type: string; label: string; text: string }[] {
  const out: { type: string; label: string; text: string }[] = [];
  const seen = new Set<string>();
  const push = (type: string, text: string) => {
    const key = `${type}|${text}`;
    if (seen.has(key)) return;
    seen.add(key);
    out.push({ type, label: AB_CONFLICT_LABELS[type] ?? type, text });
  };
  for (const it of Array.isArray(snapshot) ? snapshot : []) {
    if (!it?.status || it.status === "MATCHED") continue;
    push(it.status, [it.description, it.quantity ? `по документу: ${it.quantity}` : ""].filter(Boolean).join(" — "));
  }
  if (cs && typeof cs === "object") {
    for (const c of Array.isArray(cs.conflicts) ? cs.conflicts : []) {
      if (!c?.type) continue;
      push(c.type, [c.item, c.message].filter(Boolean).join(" — "));
    }
    for (const it of Array.isArray(cs.items) ? cs.items : []) {
      if (!it?.type) continue;
      push(it.type, [it.description, it.resolution].filter(Boolean).join(" — "));
    }
  }
  return out;
}

// Зеркало WORK_PACKAGE из app/domain/workflows.py (переходы валидирует backend)
const WP_TRANSITIONS: Record<string, string[]> = {
  PLANNED: ["READY", "CANCELLED"],
  READY: ["IN_PROGRESS"],
  IN_PROGRESS: ["BLOCKED", "COMPLETED"],
  BLOCKED: ["IN_PROGRESS", "CANCELLED"],
  COMPLETED: ["ACCEPTED"],
};

// Зеркало ACT из app/domain/workflows.py (roadmap §15): переходы — только
// POST /acts/{id}/transition; generic PATCH статуса backend отклоняет 409.
const ACT_TRANSITIONS: Record<string, { to: string; label: string; destructive?: boolean }[]> = {
  DRAFT: [{ to: "SUBMITTED", label: "Подать" }],
  SUBMITTED: [
    { to: "APPROVED", label: "Утвердить" },
    { to: "REJECTED", label: "Отклонить", destructive: true },
  ],
  APPROVED: [{ to: "REJECTED", label: "Аннулировать", destructive: true }],
  REJECTED: [{ to: "DRAFT", label: "Вернуть в черновик" }],
};

const ACT_STATUS_LABELS: Record<string, string> = {
  DRAFT: "Черновик", SUBMITTED: "На утверждении", APPROVED: "Утверждён", REJECTED: "Отклонён",
};

const ACT_TYPE_LABELS: Record<string, string> = {
  WORKS: "Работы", EQUIPMENT: "Оборудование", INSTALLATION: "Монтаж",
};

interface ActRow {
  id: string; number: string; type: string; status: string;
  project_id: string; work_package_id: string | null;
  act_date: string | null; amount: number | null;
  approved_by: string | null; created_at: string;
}

// statusLabel не знает статусы as-built — локальные русские подписи
const AB_STATUS_LABELS: Record<string, string> = {
  RECEIVED: "Получено", CHECKED: "Сверено", CONFLICT: "Конфликт", APPROVED: "Согласовано",
};

/** W13-4: монтаж из UI. Единственный легальный путь создания InstalledEquipment —
 *  generic POST /installed-equipment с материальными воротами P1-6 (BLOCKED —
 *  поставки нет; OVERRIDE_REQUIRED — превышение поставки, только с явной причиной,
 *  фиксируется в notes и audit). Ошибки ворот показываются честно, без обхода. */
function InstallEquipmentDialog({ projects, equipment, onClose, onCreated }: {
  projects: ProjectLite[];
  equipment: { id: string; name: string }[];
  onClose: () => void;
  onCreated: () => void;
}) {
  const { toast } = useToast();
  const [projectId, setProjectId] = useState("");
  const [equipmentId, setEquipmentId] = useState("");
  const [qty, setQty] = useState("1");
  const [serial, setSerial] = useState("");
  const [location, setLocation] = useState("");
  const [overrideReason, setOverrideReason] = useState("");
  const [gateHint, setGateHint] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const n = Number(qty);
    if (!projectId) { setErr("Выберите проект"); return; }
    if (!equipmentId) { setErr("Выберите оборудование из каталога"); return; }
    if (!Number.isFinite(n) || n <= 0) { setErr("Количество должно быть положительным числом"); return; }
    setBusy(true); setErr(null); setGateHint(null);
    try {
      await api("/installed-equipment", {
        method: "POST",
        body: {
          project_id: projectId, equipment_id: equipmentId, quantity: n,
          serial_number: serial.trim() || null, location: location.trim() || null,
          installation_date: new Date().toISOString().slice(0, 10),
          ...(overrideReason.trim() ? { gate_override_reason: overrideReason.trim() } : {}),
        },
      });
      toast({ title: "Оборудование установлено", description: "Запись монтажа создана; материальные ворота P1-6 проверены сервером." });
      onCreated();
    } catch (e2) {
      const msg = e2 instanceof Error ? e2.message : "Ошибка сервера";
      if (msg.includes("gate_override_reason") || msg.includes("OVERRIDE")) {
        setGateHint("Материальные ворота: монтаж превышает поставку. Заполните явную причину override — решение будет зафиксировано в notes и аудите.");
      } else if (msg.includes("BLOCKED") || msg.includes("поставк")) {
        setGateHint(null);
      }
      setErr(msg);
    } finally { setBusy(false); }
  }

  return (
    <Dialog open onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Установить оборудование</DialogTitle>
          <DialogDescription>
            Материальные ворота (P1-6): смонтировать можно не больше, чем принято по поставке.
            Монтаж сверх поставки — только с явной причиной override.
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label>Проект</Label>
              <Select value={projectId} onValueChange={setProjectId}>
                <SelectTrigger aria-label="Проект монтажа"><SelectValue placeholder="Выберите проект" /></SelectTrigger>
                <SelectContent>
                  {projects.map((p) => (
                    <SelectItem key={p.id} value={p.id}>{[p.number, p.name].filter(Boolean).join(" · ")}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1.5">
              <Label>Оборудование (каталог)</Label>
              <Select value={equipmentId} onValueChange={setEquipmentId}>
                <SelectTrigger aria-label="Оборудование"><SelectValue placeholder="Выберите оборудование" /></SelectTrigger>
                <SelectContent className="max-h-64">
                  {equipment.map((e) => <SelectItem key={e.id} value={e.id}>{e.name}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
          </div>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            <div className="space-y-1.5">
              <Label htmlFor="install-qty">Количество</Label>
              <Input id="install-qty" type="number" min="0.001" step="0.001" value={qty} onChange={(e) => setQty(e.target.value)} />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="install-serial">Серийный номер</Label>
              <Input id="install-serial" value={serial} onChange={(e) => setSerial(e.target.value)} placeholder="необязательно" />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="install-loc">Расположение</Label>
              <Input id="install-loc" value={location} onChange={(e) => setLocation(e.target.value)} placeholder="щитовая, шкаф №…" />
            </div>
          </div>
          {gateHint && (
            <div className="space-y-1.5 rounded-md border border-amber-200 bg-amber-50/60 p-3">
              <p className="text-xs text-amber-800">{gateHint}</p>
              <Input value={overrideReason} onChange={(e) => setOverrideReason(e.target.value)}
                     placeholder="Причина override (например: согласованная замена по CR-…)" aria-label="Причина override ворот" />
            </div>
          )}
          {err && <p className="text-sm text-red-600">{err}</p>}
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy}>{busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Установить</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** W13-4: создание документа исполнительной документации (E2E-разрыв 9).
 *  Статус управляется сервером: создание → RECEIVED; сверка POST /as-built/{id}/check;
 *  утверждение POST /as-built/{id}/transition (CHECKED→APPROVED). */
function CreateAsBuiltDialog({ projects, onClose, onCreated }: {
  projects: ProjectLite[];
  onClose: () => void;
  onCreated: () => void;
}) {
  const { toast } = useToast();
  const [projectId, setProjectId] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!projectId) { setErr("Выберите проект"); return; }
    setBusy(true); setErr(null);
    try {
      await api("/as-built-documents", { method: "POST", body: { project_id: projectId } });
      toast({ title: "As-built документ создан", description: "Дальше: сверка (check) → утверждение (transition). Сервер сверит спецификацию, монтаж и поставки." });
      onCreated();
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Ошибка сервера");
    } finally { setBusy(false); }
  }

  return (
    <Dialog open onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Создать as-built документ</DialogTitle>
          <DialogDescription>
            Документ сверки «спецификация vs монтаж vs поставки» по проекту. Статусы — только
            через легальные серверные переходы (сверка/утверждение).
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <div className="space-y-1.5">
            <Label>Проект</Label>
            <Select value={projectId} onValueChange={setProjectId}>
              <SelectTrigger aria-label="Проект as-built"><SelectValue placeholder="Выберите проект" /></SelectTrigger>
              <SelectContent>
                {projects.map((p) => (
                  <SelectItem key={p.id} value={p.id}>{[p.number, p.name].filter(Boolean).join(" · ")}</SelectItem>
                ))}
              </SelectContent>
            </Select>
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

export function ExecutionView({ me }: { me?: Me }) {
  const { toast } = useToast();
  const [wps, setWps] = useState<WpRow[] | null>(null);
  const [tasks, setTasks] = useState<TaskRow[] | null>(null);
  const [installed, setInstalled] = useState<InstalledRow[] | null>(null);
  const [abDocs, setAbDocs] = useState<AbDocRow[] | null>(null);
  const [abDocForCheck, setAbDocForCheck] = useState<AbDocRow | null>(null);
  const [abBusy, setAbBusy] = useState<string | null>(null);
  // C-7: снимки позиций сверки (GET /as-built/{id}/items) — серверная по-классовая
  // истина ТЗ 6.29 для колонки «Результат сверки»; loading = null, ошибка = []
  const [abItems, setAbItems] = useState<Record<string, AbItemSnapshot[] | null>>({});
  const [projectList, setProjectList] = useState<ProjectLite[]>([]);
  const [wpBusy, setWpBusy] = useState<string | null>(null);
  const [verifyBusy, setVerifyBusy] = useState<string | null>(null);
  const [acts, setActs] = useState<ActRow[] | null>(null);
  const [actBusy, setActBusy] = useState<string | null>(null);
  const [actCreateOpen, setActCreateOpen] = useState(false);
  // W13-7 D-WP-UI: создание пакетов работ через UI (POST /work-packages существовал,
  // но карточка говорила «создаются при планировании» — UI планирования их не создаёт)
  const [wpCreateOpen, setWpCreateOpen] = useState(false);
  // W13-4 (E2E-разрыв 8/9): легальные UI-точки создания InstalledEquipment (материальные
  // ворота P1-6) и AsBuiltDocument — без них цепочка SPEC→DELIVERY→INSTALL→AS-BUILT
  // недостижима из интерфейса
  const [installOpen, setInstallOpen] = useState(false);
  const [abCreateOpen, setAbCreateOpen] = useState(false);
  const [equipmentList, setEquipmentList] = useState<{ id: string; name: string }[]>([]);

  // Все write-операции исполнения требуют execution.update (сверяно с execution.py);
  // создание акта — execution.create (generic-ресурс).
  const canExecute = !!me && can(me.permissions, "execution.update");
  const canActCreate = !!me && can(me.permissions, "execution.create");

  useEffect(() => {
    apiList<WpRow>("/work-packages?page_size=50").then((r) => setWps(r.rows)).catch(() => setWps([]));
    apiList<TaskRow>("/tasks?page_size=100").then((r) => setTasks(r.rows)).catch(() => setTasks([]));
    apiList<InstalledRow>("/installed-equipment?page_size=100").then((r) => setInstalled(r.rows)).catch(() => setInstalled([]));
    apiList<AbDocRow>("/as-built-documents?page_size=50").then((r) => setAbDocs(r.rows)).catch(() => setAbDocs([]));
    apiList<ActRow>("/acts?page_size=50").then((r) => setActs(r.rows)).catch(() => setActs([]));
    apiList<ProjectLite>("/projects?page_size=100").then((r) => setProjectList(r.rows)).catch(() => {});
    apiList<{ id: string; name: string }>("/equipment?page_size=100").then((r) => setEquipmentList(r.rows)).catch(() => setEquipmentList([]));
  }, []);

  function projectName(id: string) {
    const p = projectList.find((x) => x.id === id);
    return p ? (p.number ? `${p.number} — ${p.name}` : p.name) : "—";
  }

  function reloadWps() {
    apiList<WpRow>("/work-packages?page_size=50").then((r) => setWps(r.rows)).catch(() => {});
  }
  function reloadAbDocs() {
    apiList<AbDocRow>("/as-built-documents?page_size=50").then((r) => setAbDocs(r.rows)).catch(() => {});
  }

  // C-7: снимки позиций для всех документов, прошедших сверку (не RECEIVED):
  // класс MISSING/CHANGED/EXTRA хранится сервером в as_built_items (ТЗ 6.29);
  // загрузка после списка и после каждой сверки/утверждения (reloadAbDocs)
  useEffect(() => {
    if (!abDocs) return;
    let alive = true;
    (async () => {
      const next: Record<string, AbItemSnapshot[] | null> = {};
      await Promise.all(abDocs.filter((d) => d.status !== "RECEIVED").map(async (d) => {
        try {
          next[d.id] = await api<AbItemSnapshot[]>(`/as-built/${d.id}/items`);
        } catch {
          next[d.id] = null; // честная деградация: колонка покажет conflict_summary
        }
      }));
      if (alive) setAbItems(next);
    })();
    return () => { alive = false; };
  }, [abDocs]);

  /** W1-6/GAP-036: утверждение as-built — единственный легальный путь
   *  CHECKED→APPROVED через POST /as-built/{id}/transition (ENDPOINT_ONLY,
   *  generic PATCH → 409). Атрибуцию (approved_by/approved_at) ставит сервер;
   *  ошибки backend (403 нет права / 409 машина / 422 переход) показываем честно. */
  async function asBuiltApprove(d: AbDocRow) {
    setAbBusy(d.id);
    try {
      await api<{ id: string; status: string }>(
        `/as-built/${d.id}/transition`, { method: "POST", body: { to_status: "APPROVED" } });
      toast({
        title: "Исполнительная документация утверждена",
        description: "Статус: Сверено → Согласовано. Атрибуты утверждения зафиксированы сервером.",
      });
      reloadAbDocs();
    } catch (e) {
      toast({ title: "Утверждение не выполнено", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally {
      setAbBusy(null);
    }
  }

  function reloadActs() {
    apiList<ActRow>("/acts?page_size=50").then((r) => setActs(r.rows)).catch(() => {});
  }

  /** Переход акта — единственный легальный путь (roadmap §15); ошибки backend показываем честно. */
  async function actTransition(a: ActRow, to: string) {
    setActBusy(a.id);
    try {
      await api<{ id: string; status: string; approved_by: string | null }>(
        `/acts/${a.id}/transition`, { method: "POST", body: { to_status: to } });
      toast({
        title: "Статус акта обновлён",
        description: `${a.number}: ${ACT_STATUS_LABELS[a.status] ?? a.status} → ${ACT_STATUS_LABELS[to] ?? to}`,
      });
      reloadActs();
    } catch (e) {
      toast({ title: "Переход не выполнен", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally {
      setActBusy(null);
    }
  }

  /** Переход пакета работ; если Execution Readiness не пускает — показываем ответ backend честно. */
  async function wpTransition(w: WpRow, to: string) {
    setWpBusy(w.id);
    try {
      await api(`/work-packages/${w.id}/transition`, { method: "POST", body: { to_status: to } });
      toast({
        title: "Статус обновлён",
        description: `${w.code ? `${w.code} · ` : ""}${statusLabel(w.status)} → ${statusLabel(to)}`,
      });
      reloadWps();
    } catch (e) {
      toast({ title: "Переход не выполнен", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally {
      setWpBusy(null);
    }
  }

  /** Верификация монтажа; approved=false фиксирует несоответствие (Unauthorized Substitution, ТЗ 10.43). */
  async function verifyEquipment(i: InstalledRow, approved: boolean) {
    setVerifyBusy(i.id);
    try {
      const res = await api<{ id: string; status: string }>(
        `/installed-equipment/${i.id}/verify`, { method: "POST", body: { approved } });
      setInstalled((prev) => (prev ?? []).map((row) => (row.id === i.id ? {
        ...row,
        status: res.status,
        verification_status: approved ? "VERIFIED" : "CONFLICT",
      } : row)));
      if (approved) {
        toast({ title: "Монтаж верифицирован", description: `${i.model ?? "Оборудование"} — соответствует спецификации, статус «Проверено»` });
      } else {
        toast({
          title: "Несоответствие зафиксировано",
          description: "Оборудование не соответствует спецификации без утверждённого изменения — создана проблема «Несогласованная замена» (HIGH)",
          variant: "destructive",
        });
      }
    } catch (e) {
      toast({ title: "Действие не выполнено", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally {
      setVerifyBusy(null);
    }
  }

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Исполнение</h1>
        <p className="text-sm text-zinc-500">Пакеты работ, задачи, установленное оборудование с серийными номерами</p>
      </div>
      {/* C-7: базовый grid-cols-1 — без него на мобильной ширине колонка
          размеряется по min-content длинных имён и рвёт вёрстку (hscroll 581px) */}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <Card>
          <CardHeader className="flex flex-row items-center justify-between space-y-0">
            <CardTitle className="text-base">Пакеты работ</CardTitle>
            {canExecute && (
              <Button size="sm" variant="outline" onClick={() => setWpCreateOpen(true)} aria-label="Создать пакет работ">
                <Plus className="mr-1.5 h-3.5 w-3.5" /> Создать пакет
              </Button>
            )}
          </CardHeader>
          <CardContent className="space-y-3">
            {!wps && <Skeleton className="h-40" />}
            {wps && wps.length === 0 && (
              <p className="text-sm text-zinc-500">Пакетов работ нет — они создаются при планировании проекта.</p>
            )}
            {wps?.map((w) => {
              const targets = WP_TRANSITIONS[w.status] ?? [];
              return (
                <div key={w.id} className="min-w-0 rounded-lg border p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="min-w-0 break-words text-sm font-medium">{w.code} · {w.name}</span>
                    <div className="flex items-center gap-2">
                      <Badge variant="outline" className={toneBadge(w.status)}>{statusLabel(w.status)}</Badge>
                      {canExecute && targets.length > 0 && (
                        <DropdownMenu>
                          <DropdownMenuTrigger asChild>
                            <Button
                              size="sm"
                              variant="outline"
                              disabled={wpBusy === w.id}
                              aria-label={`Сменить статус пакета работ ${w.name}`}
                            >
                              {wpBusy === w.id && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                              Статус
                              <ChevronDown className="h-3.5 w-3.5 text-zinc-400" />
                            </Button>
                          </DropdownMenuTrigger>
                          <DropdownMenuContent align="end">
                            {targets.map((t) => (
                              <DropdownMenuItem key={t} onClick={() => wpTransition(w, t)}>
                                {statusLabel(t)}
                              </DropdownMenuItem>
                            ))}
                          </DropdownMenuContent>
                        </DropdownMenu>
                      )}
                    </div>
                  </div>
                  <div className="mt-2 flex items-center gap-3">
                    <Progress value={Number(w.progress_percent)} className="h-2" />
                    <span className="text-xs text-zinc-500">{fmtNum(w.progress_percent)}%</span>
                  </div>
                </div>
              );
            })}
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle className="text-base">Задачи</CardTitle></CardHeader>
          <CardContent className="space-y-2">
            {!tasks && <Skeleton className="h-40" />}
            {tasks && tasks.length === 0 && (
              <p className="text-sm text-zinc-500">Задач нет — они появятся при планировании работ по проекту.</p>
            )}
            {tasks?.map((t) => (
              <div key={t.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2">
                <div className="min-w-0">
                  <div className="truncate text-sm font-medium">{t.title}</div>
                  <div className="text-xs text-zinc-400">
                    срок {fmtDate(t.due_date)} · источник {t.source_type}
                  </div>
                </div>
                <div className="flex gap-1.5">
                  {t.priority === "HIGH" && <Badge variant="outline" className="border-orange-200 text-orange-700">!</Badge>}
                  <Badge variant="outline" className={toneBadge(t.status)}>{statusLabel(t.status)}</Badge>
                </div>
              </div>
            ))}
          </CardContent>
        </Card>
      </div>
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base"><Boxes className="h-4 w-4" /> Установленное оборудование</CardTitle>
          <CardDescription>Связка SPEC → DELIVERY → INSTALL; верификация против поставки</CardDescription>
        </CardHeader>
        {/* W13-4: легальный путь монтажа из UI — материальные ворота P1-6 оценивает сервер */}
        <CardContent className="space-y-3 pb-0">
          <div className="flex justify-end">
            {canActCreate && (
              <Button size="sm" onClick={() => setInstallOpen(true)} aria-label="Установить оборудование">
                <Plus className="h-3.5 w-3.5" /> Установить оборудование
              </Button>
            )}
          </div>
        </CardContent>
        {/* C-7: overflow-контейнер — таблица монтажа (7 колонок) не должна
            раздувать страницу на мобильной ширине (паттерн W3-UI) */}
        <CardContent className="overflow-x-auto p-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Модель</TableHead>
                <TableHead>Серийный №</TableHead>
                <TableHead>Место установки</TableHead>
                <TableHead>Дата</TableHead>
                <TableHead className="text-right">Кол-во</TableHead>
                <TableHead>Статус</TableHead>
                <TableHead className="text-right">Верификация</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {installed && installed.length === 0 && (
                <TableRow><TableCell colSpan={7} className="py-6 text-center text-sm text-zinc-500">Установленного оборудования нет — записи появятся после приёмки поставок и монтажа.</TableCell></TableRow>
              )}
              {installed?.map((i) => (
                <TableRow key={i.id}>
                  <TableCell className="text-xs">{i.model}</TableCell>
                  <TableCell className="text-xs text-zinc-500">{i.serial_number ?? "—"}</TableCell>
                  <TableCell className="text-xs">{i.location}</TableCell>
                  <TableCell className="text-xs">{fmtDate(i.installation_date)}</TableCell>
                  <TableCell className="text-right">{fmtNum(i.quantity)}</TableCell>
                  <TableCell>
                    <Badge variant="outline" className={toneBadge(i.verification_status === "PENDING" ? "INSTALLED" : i.status)}>
                      {statusLabel(i.verification_status === "PENDING" ? "INSTALLED" : i.status)}
                    </Badge>
                  </TableCell>
                  <TableCell className="text-right">
                    {canExecute && i.verification_status === "PENDING" ? (
                      <div className="flex justify-end gap-1.5">
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={verifyBusy === i.id}
                          onClick={() => verifyEquipment(i, true)}
                          aria-label={`Верифицировать монтаж ${i.model ?? ""}`.trim()}
                        >
                          {verifyBusy === i.id
                            ? <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            : <ShieldCheck className="h-3.5 w-3.5" />}
                          Верифицировать
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          className="text-red-600 hover:bg-red-50 hover:text-red-700"
                          disabled={verifyBusy === i.id}
                          onClick={() => verifyEquipment(i, false)}
                          aria-label={`Отклонить монтаж ${i.model ?? ""}`.trim()}
                        >
                          Отклонить
                        </Button>
                      </div>
                    ) : (
                      <span className="text-zinc-300">—</span>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      {/* As-Built Control: SPEC vs INSTALLED vs AS-BUILT (ТЗ 40 ч.2, 6.29) */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base"><FileCheck2 className="h-4 w-4" /> Исполнительная документация (As-built)</CardTitle>
          <CardDescription>Сверка документации с фактом: спецификация vs монтаж vs as-built</CardDescription>
        </CardHeader>
        {/* W13-4: создание as-built документа из UI (закрытие E2E-разрыва 9) */}
        <CardContent className="space-y-3 pb-0">
          <div className="flex justify-end">
            {canActCreate && (
              <Button size="sm" onClick={() => setAbCreateOpen(true)} aria-label="Создать as-built документ">
                <Plus className="h-3.5 w-3.5" /> Создать as-built документ
              </Button>
            )}
          </div>
        </CardContent>
        {/* C-7: колонка «Результат сверки» расширяет таблицу — внутренний
            горизонтальный скролл вместо страницы на мобильной ширине */}
        <CardContent className="overflow-x-auto p-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Проект</TableHead>
                <TableHead>Статус</TableHead>
                <TableHead>Результат сверки</TableHead>
                <TableHead>Сверено</TableHead>
                <TableHead className="text-right">Действия</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {abDocs && abDocs.length === 0 && (
                <TableRow>
                  <TableCell colSpan={5} className="py-6 text-center text-sm text-zinc-500">
                    Исполнительной документации нет — она появляется вместе с документами проекта (тип As-built).
                  </TableCell>
                </TableRow>
              )}
              {abDocs?.map((d) => {
                const abEntries = abConflictEntries(d.conflict_summary, abItems[d.id]);
                return (
                <TableRow key={d.id} className="align-top">
                  <TableCell className="text-sm font-medium">{projectName(d.project_id)}</TableCell>
                  <TableCell>
                    <Badge variant="outline" className={toneBadge(d.status)}>{AB_STATUS_LABELS[d.status] ?? statusLabel(d.status)}</Badge>
                  </TableCell>
                  {/* C-7: источник и причина расхождения видны вне диалога сверки —
                      из фактического серверного conflict_summary (ТЗ 6.29/40);
                      для сверенного без расхождений — честное «Расхождений нет». */}
                  <TableCell className="max-w-[22rem] text-xs">
                    {abEntries.length === 0 ? (
                      d.status === "RECEIVED" ? (
                        <span className="text-zinc-400">Сверка ещё не выполнялась</span>
                      ) : (
                        <span className="text-zinc-500">Расхождений нет</span>
                      )
                    ) : (
                      <ul className="space-y-1">
                        {abEntries.slice(0, 6).map((e, i) => (
                          <li key={i} className="leading-snug">
                            <span className="font-medium text-zinc-700">{e.label}</span>
                            {e.text ? <span className="text-zinc-500">: {e.text}</span> : null}
                          </li>
                        ))}
                        {abEntries.length > 6 && (
                          <li className="text-zinc-400">…и ещё {abEntries.length - 6} — при повторной сверке список обновится</li>
                        )}
                      </ul>
                    )}
                  </TableCell>
                  <TableCell className="text-xs text-zinc-500">{fmtDateTime(d.checked_at)}</TableCell>
                  <TableCell className="text-xs text-zinc-500">
                    {d.status === "APPROVED"
                      ? `${fmtDateTime(d.approved_at)}${d.approved_by ? ` · user:${d.approved_by.slice(0, 8)}` : ""}`
                      : "—"}
                  </TableCell>
                  <TableCell className="text-right">
                    {canExecute ? (
                      <div className="flex justify-end gap-2">
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => setAbDocForCheck(d)}
                          aria-label="Сверить As-built документацию"
                        >
                          <FileCheck2 className="h-3.5 w-3.5" />
                          Сверить As-built
                        </Button>
                        {/* W1-6/GAP-036: утверждение доступно только из CHECKED (машина AS_BUILT);
                            ошибки 403/409/422 показывает backend-ответ */}
                        {d.status === "CHECKED" && (
                          <Button
                            size="sm"
                            disabled={abBusy === d.id}
                            onClick={() => asBuiltApprove(d)}
                            aria-label="Утвердить As-built документацию"
                          >
                            {abBusy === d.id ? "Утверждение…" : "Утвердить"}
                          </Button>
                        )}
                      </div>
                    ) : (
                      <span className="text-zinc-300">—</span>
                    )}
                  </TableCell>
                </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      {/* Акты — закрывающие документы (roadmap §15): статус только через
          POST /acts/{id}/transition; APPROVED формирует признанную выручку. */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base">
            <FileSignature className="h-4 w-4" /> Акты — закрывающие документы
          </CardTitle>
          <CardDescription>
            Утверждённый акт формирует признанную выручку проекта; аннулирование снимает её
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="flex justify-end">
            {canActCreate && (
              <Button size="sm" onClick={() => setActCreateOpen(true)}>
                <Plus className="h-3.5 w-3.5" /> Создать акт
              </Button>
            )}
          </div>
          {!acts && <Skeleton className="h-40" />}
          {acts && acts.length === 0 && (
            <p className="text-sm text-zinc-500">
              Актов нет — создайте закрывающий документ по завершении работ или поставки.
            </p>
          )}
          {acts?.map((a) => {
            const transitions = canExecute ? (ACT_TRANSITIONS[a.status] ?? []) : [];
            return (
              <div key={a.id} className="min-w-0 rounded-lg border p-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="min-w-0 break-words text-sm font-medium">
                    {a.number} · {ACT_TYPE_LABELS[a.type] ?? a.type}
                  </span>
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge variant="outline" className={toneBadge(a.status)}>
                      {ACT_STATUS_LABELS[a.status] ?? a.status}
                    </Badge>
                    {a.status === "APPROVED" && !!a.approved_by && (
                      <Badge variant="outline" className="border-emerald-300 bg-emerald-50 text-emerald-700">
                        выручка признана
                      </Badge>
                    )}
                    {a.amount != null && (
                      <span className="text-sm tabular-nums">{fmtMoney(a.amount)}</span>
                    )}
                  </div>
                </div>
                <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-zinc-500">
                  <span className="min-w-0 break-words">Проект: {projectName(a.project_id)}</span>
                  {a.act_date && <span>Дата: {fmtDate(a.act_date)}</span>}
                  <span>Создан: {fmtDateTime(a.created_at)}</span>
                </div>
                {transitions.length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-2">
                    {transitions.map((t) => (
                      <Button
                        key={t.to}
                        size="sm"
                        variant={t.destructive ? "outline" : "default"}
                        className={t.destructive ? "border-red-300 text-red-700 hover:bg-red-50" : undefined}
                        disabled={actBusy === a.id}
                        onClick={() => actTransition(a, t.to)}
                        aria-label={`${t.label} — акт ${a.number}`}
                      >
                        {actBusy === a.id && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                        {t.label}
                      </Button>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </CardContent>
      </Card>

      {actCreateOpen && (
        <CreateActDialog
          projects={projectList}
          onClose={() => setActCreateOpen(false)}
          onCreated={reloadActs}
        />
      )}
      {installOpen && (
        <InstallEquipmentDialog
          projects={projectList}
          equipment={equipmentList}
          onClose={() => setInstallOpen(false)}
          onCreated={() => { setInstallOpen(false); apiList<InstalledRow>("/installed-equipment?page_size=100").then((r) => setInstalled(r.rows)).catch(() => {}); }}
        />
      )}
      {wpCreateOpen && (
        <CreateWorkPackageDialog
          projects={projectList}
          onClose={() => setWpCreateOpen(false)}
          onCreated={() => { setWpCreateOpen(false); reloadWps(); }}
        />
      )}
      {abCreateOpen && (
        <CreateAsBuiltDialog
          projects={projectList}
          onClose={() => setAbCreateOpen(false)}
          onCreated={reloadAbDocs}
        />
      )}

      {abDocForCheck && (
        <AsBuiltCheckDialog
          doc={abDocForCheck}
          projectName={projectName(abDocForCheck.project_id)}
          onClose={() => setAbDocForCheck(null)}
          onChecked={reloadAbDocs}
        />
      )}
    </div>
  );
}

/** Диалог сверки as-built: строки документации (предзаполнены монтажом) → POST /as-built/{id}/check. */
function AsBuiltCheckDialog({ doc, projectName, onClose, onChecked }: {
  doc: AbDocRow;
  projectName: string;
  onClose: () => void;
  onChecked: () => void;
}) {
  const { toast } = useToast();
  const [items, setItems] = useState<AbItemDraft[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ status: string; conflicts: AbConflict[] } | null>(null);

  // Предзаполняем строки данными монтажа из системы — пользователь правит количества по факту документации
  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const [installedRows, equipmentRows] = await Promise.all([
          apiList<InstalledRow>(`/installed-equipment?project_id=${doc.project_id}&page_size=100`),
          apiList<{ id: string; part_number: string | null; name: string }>("/equipment?page_size=100"),
        ]);
        if (!alive) return;
        const partByEq = new Map(equipmentRows.rows.map((e) => [e.id, e.part_number ?? null]));
        const nameByEq = new Map(equipmentRows.rows.map((e) => [e.id, e.name]));
        const grouped = new Map<string, AbItemDraft>();
        for (const row of installedRows.rows) {
          const pn = row.equipment_id ? partByEq.get(row.equipment_id) ?? null : null;
          const key = pn || row.model || row.serial_number || "unknown";
          const qty = Number(row.quantity || 0);
          const existing = grouped.get(key);
          if (existing) {
            existing.quantity += qty;
          } else {
            grouped.set(key, {
              description: row.equipment_id ? nameByEq.get(row.equipment_id) || row.model || "" : row.model || "",
              quantity: qty,
              part_number: pn,
              equipment_id: row.equipment_id,
            });
          }
        }
        setItems(Array.from(grouped.values()));
      } catch {
        if (alive) setItems([]);
      }
    })();
    return () => { alive = false; };
  }, [doc.project_id]);

  async function submit() {
    if (!items) return;
    setBusy(true);
    setResult(null);
    try {
      const res = await api<{ id: string; status: string; conflicts: AbConflict[] }>(
        `/as-built/${doc.id}/check`,
        {
          method: "POST",
          body: {
            items: items.map((it) => ({
              equipment_id: it.equipment_id || null,
              part_number: it.part_number || null,
              description: it.description,
              quantity: Number(it.quantity) || 0,
            })),
          },
        },
      );
      const conflicts = res.conflicts ?? [];
      setResult({ status: res.status, conflicts });
      if (conflicts.length > 0) {
        toast({
          title: "As-built: найдены расхождения",
          description: `Позиций с расхождениями: ${conflicts.length} — документ переведён в статус «Конфликт»`,
          variant: "destructive",
        });
      } else {
        toast({ title: "As-built сверено", description: "SPEC vs INSTALLED vs AS-BUILT: расхождений не обнаружено" });
      }
      onChecked();
    } catch (e) {
      toast({ title: "Сверка не выполнена", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>Сверка As-built — {projectName}</DialogTitle>
          <DialogDescription>
            SPEC vs INSTALLED vs AS-BUILT: строки исполнительной документации сравниваются с фактически смонтированным оборудованием проекта.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <p className="text-xs text-zinc-500">
            Строки предзаполнены данными монтажа из системы — сверьте их с исполнительной документацией и исправьте количества по факту.
          </p>
          {items === null ? (
            <Skeleton className="h-24" />
          ) : (
            <>
              <div className="max-h-64 space-y-2 overflow-y-auto pr-1">
                {items.length === 0 && (
                  <p className="text-sm text-zinc-500">
                    По проекту нет смонтированного оборудования — добавьте строки из документации вручную.
                  </p>
                )}
                {items.map((it, idx) => (
                  <div key={idx} className="flex items-center gap-2">
                    <Input
                      value={it.description}
                      onChange={(e) => setItems(items.map((x, i2) => (i2 === idx ? { ...x, description: e.target.value } : x)))}
                      placeholder="Наименование / артикул"
                      aria-label={`Позиция as-built ${idx + 1}`}
                      className="flex-1"
                    />
                    <Input
                      type="number"
                      min={0}
                      value={String(it.quantity)}
                      onChange={(e) => setItems(items.map((x, i2) => (i2 === idx ? { ...x, quantity: Number(e.target.value) } : x)))}
                      aria-label={`Количество позиции ${idx + 1}`}
                      className="w-24"
                    />
                    <Button
                      variant="ghost"
                      size="icon"
                      onClick={() => setItems(items.filter((_, i2) => i2 !== idx))}
                      aria-label={`Удалить позицию ${idx + 1}`}
                    >
                      <Trash2 className="h-4 w-4" />
                    </Button>
                  </div>
                ))}
              </div>
              <Button
                variant="outline"
                size="sm"
                onClick={() => setItems([...items, { description: "", quantity: 0, part_number: null, equipment_id: null }])}
              >
                <Plus className="h-3.5 w-3.5" /> Добавить строку
              </Button>
            </>
          )}
          {result && (
            result.conflicts.length > 0 ? (
              <Alert variant="destructive">
                <AlertDescription>
                  <div className="font-medium">Статус: Конфликт — расхождений: {result.conflicts.length}</div>
                  <ul className="mt-1 list-disc space-y-1 pl-4 text-xs">
                    {result.conflicts.map((c, i) => (
                      <li key={i}>
                        {/* C-7/G1: классы различимы (ТЗ 6.29) — MISSING это отсутствующая
                            позиция, а не «расхождение количества»; неизвестный класс
                            показываем как есть, не маскируя под знакомый */}
                        {AB_CONFLICT_LABELS[c.type] ?? c.type}: {c.item} — {c.message}
                      </li>
                    ))}
                  </ul>
                </AlertDescription>
              </Alert>
            ) : (
              <Alert>
                <AlertDescription>
                  Статус: Сверено — расхождений между спецификацией, монтажом и as-built не обнаружено.
                </AlertDescription>
              </Alert>
            )
          )}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>Закрыть</Button>
          <Button onClick={submit} disabled={busy || items === null}>
            {busy && <Loader2 className="h-4 w-4 animate-spin" />}
            Сверить
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** Диалог создания пакета работ (W13-7 D-WP-UI): POST /work-packages, рождение в PLANNED.
 *  Пакет обязателен для закрывающего акта (ворота D-1) и приёмки результата
 *  WORK_PACKAGE COMPLETED → ACCEPTED (execution.approve). */
function CreateWorkPackageDialog({ projects, onClose, onCreated }: {
  projects: ProjectLite[];
  onClose: () => void;
  onCreated: () => void;
}) {
  const { toast } = useToast();
  const [projectId, setProjectId] = useState("");
  const [name, setName] = useState("");
  const [code, setCode] = useState("");
  const [description, setDescription] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!projectId) { setErr("Выберите проект"); return; }
    if (!name.trim()) { setErr("Укажите наименование пакета работ"); return; }
    setBusy(true); setErr(null);
    try {
      await api("/work-packages", {
        method: "POST",
        body: { project_id: projectId, name: name.trim(), ...(code.trim() ? { code: code.trim() } : {}), ...(description.trim() ? { description: description.trim() } : {}) },
      });
      toast({ title: "Пакет работ создан", description: "Пакет создан в статусе PLANNED — готовьте к приёмке по машине работ." });
      onCreated();
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось создать пакет работ");
    } finally { setBusy(false); }
  }

  return (
    <Dialog open onOpenChange={(o) => { if (!busy && o === false) onClose(); }}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Новый пакет работ</DialogTitle>
          <DialogDescription>
            Пакет — единица приёмки результата работ: без принятого пакета закрывающий акт не утверждается (ворота D-1).
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <div className="space-y-1.5">
            <Label htmlFor="wp-project">Проект <span className="text-red-500">*</span></Label>
            <Select value={projectId} onValueChange={setProjectId}>
              <SelectTrigger id="wp-project" aria-label="Проект пакета работ">
                <SelectValue placeholder="Выберите проект" />
              </SelectTrigger>
              <SelectContent className="max-h-60">
                {projects.map((p) => (
                  <SelectItem key={p.id} value={p.id}>
                    {p.number ? `${p.number} — ${p.name}` : p.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="wp-name">Наименование <span className="text-red-500">*</span></Label>
            <Input id="wp-name" value={name} onChange={(e) => setName(e.target.value)}
                   placeholder="Монтаж АСУ ТП линии розлива" aria-label="Наименование пакета работ" />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="wp-code">Код</Label>
            <Input id="wp-code" value={code} onChange={(e) => setCode(e.target.value)}
                   placeholder="например, WP-01" aria-label="Код пакета работ" />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="wp-desc">Описание</Label>
            <Textarea id="wp-desc" value={description} onChange={(e) => setDescription(e.target.value)}
                      placeholder="Состав работ (необязательно)" aria-label="Описание пакета работ" rows={3} />
          </div>
          {err && <p className="text-sm text-red-600">{err}</p>}
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy}>{busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Создать пакет</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** Диалог создания акта: POST /acts (рождение только в DRAFT — статус задаёт backend,
    переходы через карточку акта, roadmap §15). */
function CreateActDialog({ projects, onClose, onCreated }: {
  projects: ProjectLite[];
  onClose: () => void;
  onCreated: () => void;
}) {
  const { toast } = useToast();
  const [type, setType] = useState("WORKS");
  const [projectId, setProjectId] = useState("");
  const [amount, setAmount] = useState("");
  const [actDate, setActDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [busy, setBusy] = useState(false);
  // W13-7 D-ACT-WP: ворота закрывающего акта (ACT_APPROVAL_D1) требуют принятый
  // пакет работ (WORK_PACKAGE ACCEPTED, право execution.approve). Раньше диалог
  // не позволял привязать акт к пакету — утверждение через UI было невозможно
  // всегда (409). Селектор принятых пакетов проекта — обязательное поле.
  const [workPackages, setWorkPackages] = useState<{ id: string; name: string; code: string | null; status: string }[]>([]);
  const [workPackageId, setWorkPackageId] = useState("");

  useEffect(() => {
    if (!projectId) { setWorkPackages([]); setWorkPackageId(""); return; }
    apiList<{ id: string; name: string; code: string | null; status: string; project_id: string }>("/work-packages?page_size=100")
      .then((r) => setWorkPackages(r.rows.filter((w) => w.project_id === projectId)))
      .catch(() => setWorkPackages([]));
  }, [projectId]);
  const acceptedWps = workPackages.filter((w) => w.status === "ACCEPTED");

  async function submit() {
    if (!projectId) return;
    if (!workPackageId) return; // ворота D-1 всё равно отклонят — не даём создавать заведомо неутверждаемый акт
    setBusy(true);
    try {
      const body: Record<string, unknown> = { project_id: projectId, type, work_package_id: workPackageId };
      if (amount.trim()) body.amount = Number(amount.replace(",", "."));
      if (actDate) body.act_date = actDate;
      const res = await api<{ id: string; number: string }>(
        "/acts", { method: "POST", body });
      toast({ title: "Акт создан", description: `${res.number} — черновик; подайте его на утверждение` });
      onCreated();
      onClose();
    } catch (e) {
      toast({ title: "Акт не создан", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(v) => !v && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Создать акт</DialogTitle>
          <DialogDescription>
            Закрывающий документ создаётся черновиком и привязывается к принятому пакету работ.
            Утверждение — отдельным действием; утверждённый акт формирует признанную выручку.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="space-y-1.5">
            <Label htmlFor="act-project">Проект</Label>
            <Select value={projectId} onValueChange={setProjectId}>
              <SelectTrigger id="act-project" aria-label="Проект акта">
                <SelectValue placeholder="Выберите проект" />
              </SelectTrigger>
              <SelectContent className="max-h-60">
                {projects.map((p) => (
                  <SelectItem key={p.id} value={p.id}>
                    {p.number ? `${p.number} — ${p.name}` : p.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="act-wp">Пакет работ (принятый) <span className="text-red-500">*</span></Label>
            <Select value={workPackageId || "__none__"} onValueChange={(v) => setWorkPackageId(v === "__none__" ? "" : v)}>
              <SelectTrigger id="act-wp" aria-label="Пакет работ акта">
                <SelectValue placeholder={projectId ? (acceptedWps.length === 0 ? "Нет принятых пакетов — примите пакет работ (COMPLETED → ACCEPTED)" : "Выберите пакет") : "Сначала выберите проект"} />
              </SelectTrigger>
              <SelectContent className="max-h-60">
                {acceptedWps.length === 0 && <SelectItem value="__none__" disabled>Нет принятых пакетов работ</SelectItem>}
                {acceptedWps.map((w) => (
                  <SelectItem key={w.id} value={w.id}>{w.code ? `${w.code} · ${w.name}` : w.name}</SelectItem>
                ))}
              </SelectContent>
            </Select>
            <p className="text-xs text-zinc-500">
              Ворота закрывающего акта (D-1): утверждаемы только акты по принятому пакету работ.
            </p>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="act-type">Тип</Label>
            <Select value={type} onValueChange={setType}>
              <SelectTrigger id="act-type" aria-label="Тип акта">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="WORKS">Работы</SelectItem>
                <SelectItem value="EQUIPMENT">Оборудование</SelectItem>
                <SelectItem value="INSTALLATION">Монтаж</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-1.5">
              <Label htmlFor="act-amount">Сумма, ₽</Label>
              <Input id="act-amount" inputMode="decimal" value={amount}
                     onChange={(e) => setAmount(e.target.value)} placeholder="0" />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="act-date">Дата акта</Label>
              <Input id="act-date" type="date" value={actDate}
                     onChange={(e) => setActDate(e.target.value)} />
            </div>
          </div>
          <p className="text-xs text-zinc-500">
            Утверждение требует положительной суммы: признанная выручка не может быть
            нулевой или отрицательной (коррекции — отдельным путём).
          </p>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>Отмена</Button>
          <Button onClick={submit} disabled={busy || !projectId || !workPackageId}>
            {busy && <Loader2 className="h-4 w-4 animate-spin" />}
            Создать
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/* ================= ФИНАНСЫ ================= */
interface BudgetRow {
  id: string; name: string; status: string; planned_revenue: number; planned_cost: number; planned_margin: number;
}
export function FinanceView() {
  const [budgets, setBudgets] = useState<BudgetRow[] | null>(null);
  // ФИНАНСОВЫЙ КАНОН: портфельные суммы — из /analytics/overview (единый расчёт
  // finance_canon), а не из устаревшего кэша projects.actual_* (аудит F-09):
  // выручка = признанная (акты APPROVED); затраты = факт + незакрытая часть заказов.
  const [fin, setFin] = useState<{ revenue: number; cost: number; margin: number; kind: string } | null>(null);
  const [err] = useState<string | null>(null);

  useEffect(() => {
    apiList<BudgetRow>("/budgets?page_size=20").then((r) => setBudgets(r.rows)).catch(() => setBudgets([]));
    api<{ finance: { revenue: number; cost: number; margin: number; kind: string } }>("/analytics/dashboard")
      .then((r) => setFin(r.finance))
      .catch(() => setFin(null));
  }, []);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Финансы</h1>
        <p className="text-sm text-zinc-500">
          Суммы — единый канонический расчёт по всем проектам (признанная выручка − факт-затраты −
          незакрытая часть заказов). Прогнозы — FORECAST ≠ FACT.
        </p>
      </div>
      {err && <Alert variant="destructive"><AlertDescription>{err}</AlertDescription></Alert>}
      <div className="grid gap-4 sm:grid-cols-3">
        <Kpi
          label="Выручка (признанная)"
          value={fmtMoney(fin?.revenue ?? 0)}
          hint="Σ признанной выручки проектов (акты APPROVED); авансы не признаются выручкой"
        />
        <Kpi
          label="Затраты (факт + незакрытые заказы)"
          value={fmtMoney(fin?.cost ?? 0)}
          hint="Σ факт-затрат и незакрытой части заказов (нетто по поставкам) по всем проектам"
        />
        <Kpi
          label="Маржа (текущая оценка)"
          value={fmtMoney(fin?.margin ?? 0)}
          accent={Number(fin?.margin ?? 0) >= 0 ? "text-emerald-600" : "text-red-600"}
          hint={marginKindTitle(fin?.kind)}
        />
      </div>
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Бюджеты проектов</CardTitle>
          <CardDescription>План по проекту; факт — в карточке проекта (Financial tab)</CardDescription>
        </CardHeader>
        <CardContent className="p-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Бюджет</TableHead>
                <TableHead>Статус</TableHead>
                <TableHead className="text-right">Выручка (план)</TableHead>
                <TableHead className="text-right">Затраты (план)</TableHead>
                <TableHead className="text-right">Маржа (план)</TableHead>
                <TableHead className="text-right">Маржинальность</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {budgets?.map((b) => (
                <TableRow key={b.id}>
                  <TableCell className="font-medium">{b.name}</TableCell>
                  <TableCell><Badge variant="outline" className={toneBadge(b.status)}>{statusLabel(b.status)}</Badge></TableCell>
                  <TableCell className="text-right">{fmtMoney(b.planned_revenue)}</TableCell>
                  <TableCell className="text-right">{fmtMoney(b.planned_cost)}</TableCell>
                  <TableCell className="text-right">{fmtMoney(b.planned_margin)}</TableCell>
                  <TableCell className="text-right font-semibold">
                    {fmtPercent(Number(b.planned_revenue) ? (Number(b.planned_margin) / Number(b.planned_revenue)) * 100 : 0)}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          {budgets && budgets.length === 0 && <div className="py-6 text-center text-sm text-zinc-400">Бюджетов нет</div>}
        </CardContent>
      </Card>
    </div>
  );
}

function Kpi({ label, value, accent, hint }: { label: string; value: string; accent?: string; hint?: string }) {
  return (
    <Card>
      <CardContent className="p-4">
        <div className="text-xs text-zinc-500" title={hint}>{label}</div>
        <div className={cn("mt-1 text-xl font-semibold", accent)}>{value}</div>
      </CardContent>
    </Card>
  );
}

/* ================= АНАЛИТИКА (C-14: дашборд руководителя, ТЗ 65) ================= */
interface AnalyticsData {
  projects: { total: number; active: number; overdue: number; critical: number };
  issues_open: number;
  risks_open: number;
  finance: { revenue: number; cost: number; margin: number; margin_percent: number; kind: string };
}

interface ExecutionData {
  work_packages: { by_status: Record<string, number>; blocked: number; avg_active_progress_percent: number | null };
  issues_by_severity: Record<string, number>;
  open_shortages: number;
  overdue_tasks: number;
  handover_window_projects: number;
  as_built: { by_status: Record<string, number>; conflicts: number };
  note: string;
}

interface CommercialData {
  leads_total: number; leads_won: number; leads_lost: number;
  win_rate_percent: number | null;
  quotes_total: number; quotes_won: number;
  avg_margin_percent: number | null; avg_won_value: number | null;
  loss_reasons: Record<string, number> | null;
  note: string;
}

interface ProcurementData {
  orders_total: number; orders_total_amount: number; orders_total_amount_basis: string;
  orders_total_amount_note: string; orders_delayed: number;
  supplier_quotes_total: number; open_shortages: number;
}

const WP_STATUS_LABELS: Record<string, string> = {
  PLANNED: "План", READY: "Готов", IN_PROGRESS: "В работе",
  BLOCKED: "Заблокирован", COMPLETED: "Завершён", ACCEPTED: "Принят",
};

/* ================= R-06-041 (ТЗ 6.40): WIN RATE — current/previous, sample, by segment ================= */
interface WinRateQuote {
  id: string; status: string; client_id: string | null;
  created_at: string | null; updated_at: string | null;
}
interface WinRateClient { id: string; industry: string | null; }

const WIN_RATE_PERIOD_OPTIONS = [
  { days: 30, label: "30 дней" },
  { days: 90, label: "90 дней" },
  { days: 365, label: "365 дней" },
] as const;

const WIN_RATE_DAY_MS = 86_400_000;
/** Лимит клиентской выборки: generic list отдаёт ≤100 строк на страницу (сервер). */
const WIN_RATE_MAX_PAGES_QUOTES = 5;
const WIN_RATE_MAX_PAGES_CLIENTS = 3;

/** Дата «закрытия» КП: поля closed_at в API нет (ТЗ-модель Quote) — честный прокси
 *  updated_at (момент последнего статусного изменения), fallback created_at. */
function winRateCloseDate(q: WinRateQuote): string | null {
  const raw = q.updated_at || q.created_at;
  return raw ? raw.slice(0, 10) : null;
}

/** Win rate = WON / все решённые (WON+LOST) — по КП за период (client-side расчёт). */
function winRateOf(rows: WinRateQuote[]): number | null {
  if (rows.length === 0) return null;
  const won = rows.filter((q) => q.status === "WON").length;
  return (100 * won) / rows.length;
}

function WinRateCard() {
  const [quotes, setQuotes] = useState<WinRateQuote[] | null>(null);
  const [industryById, setIndustryById] = useState<Record<string, string>>({});
  const [err, setErr] = useState<string | null>(null);
  const [days, setDays] = useState<number>(90);
  // Честная пометка усечения выборки (серверный page_size=100)
  const [truncated, setTruncated] = useState(false);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const rows: WinRateQuote[] = [];
        let quotesTotal = 0;
        for (let page = 1; page <= WIN_RATE_MAX_PAGES_QUOTES; page++) {
          const r = await apiList<WinRateQuote>(`/quotes?page_size=100&page=${page}&sort=-updated_at`);
          quotesTotal = r.total;
          rows.push(...r.rows);
          if (rows.length >= r.total) break;
        }
        const byId: Record<string, string> = {};
        let clientsTotal = 0;
        for (let page = 1; page <= WIN_RATE_MAX_PAGES_CLIENTS; page++) {
          const r = await apiList<WinRateClient>(`/clients?page_size=100&page=${page}`);
          clientsTotal = r.total;
          r.rows.forEach((c) => { byId[c.id] = c.industry ?? ""; });
          if (page * 100 >= r.total) break;
        }
        if (!alive) return;
        setErr(null); // успех после неудачной попытки — ошибка не остаётся висеть
        setQuotes(rows);
        setIndustryById(byId);
        setTruncated(quotesTotal > rows.length || clientsTotal > Object.keys(byId).length);
      } catch (e) {
        if (!alive) return;
        setQuotes([]);
        setErr(e instanceof Error ? e.message : "Ошибка загрузки КП/клиентов");
      }
    })();
    return () => { alive = false; };
  }, [reload]);

  const stats = useMemo(() => {
    if (!quotes) return null;
    const today = new Date(); today.setHours(0, 0, 0, 0);
    const curStart = today.getTime() - (days - 1) * WIN_RATE_DAY_MS;
    const prevEnd = curStart - WIN_RATE_DAY_MS;
    const prevStart = prevEnd - (days - 1) * WIN_RATE_DAY_MS;
    const inRange = (d: string, from: number, to: number) => {
      const t = new Date(`${d}T00:00:00`).getTime();
      return t >= from && t <= to;
    };
    const decided = quotes.filter((q) => q.status === "WON" || q.status === "LOST");
    const cur = decided.filter((q) => {
      const d = winRateCloseDate(q);
      return d !== null && inRange(d, curStart, today.getTime());
    });
    const prev = decided.filter((q) => {
      const d = winRateCloseDate(q);
      return d !== null && inRange(d, prevStart, prevEnd);
    });
    // By segment: группировка по отрасли клиента (client.industry) — существующее поле
    const seg = new Map<string, { won: number; n: number }>();
    cur.forEach((q) => {
      const name = (q.client_id && industryById[q.client_id]) || "Без отрасли";
      const e = seg.get(name) ?? { won: 0, n: 0 };
      e.n += 1;
      if (q.status === "WON") e.won += 1;
      seg.set(name, e);
    });
    const segments = [...seg.entries()]
      .map(([name, v]) => ({ name, pct: (100 * v.won) / v.n, n: v.n }))
      .sort((a, b) => b.pct - a.pct || b.n - a.n);
    const curRate = winRateOf(cur);
    const prevRate = winRateOf(prev);
    return {
      curN: cur.length, prevN: prev.length, curRate, prevRate, segments,
      deltaAbs: curRate !== null && prevRate !== null ? curRate - prevRate : null,
      deltaRel: curRate !== null && prevRate ? ((curRate - prevRate) / prevRate) * 100 : null,
    };
  }, [quotes, industryById, days]);

  return (
    <Card>
      <CardHeader className="flex flex-row items-start justify-between space-y-0">
        <div>
          <CardTitle className="text-base">Win Rate</CardTitle>
          <CardDescription>Конверсия решённых КП (WON / WON+LOST) — текущий и предыдущий период (ТЗ 6.40)</CardDescription>
        </div>
        <div className="flex items-center gap-2">
          <Select value={String(days)} onValueChange={(v) => setDays(Number(v))}>
            <SelectTrigger className="w-32" aria-label="Период win rate"><SelectValue /></SelectTrigger>
            <SelectContent>
              {WIN_RATE_PERIOD_OPTIONS.map((o) => (
                <SelectItem key={o.days} value={String(o.days)}>{o.label}</SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Button size="sm" variant="ghost" aria-label="Обновить win rate" onClick={() => setReload((n) => n + 1)}>
            <RefreshCw className="h-3.5 w-3.5" />
          </Button>
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        {err && (
          <Alert variant="destructive">
            <AlertDescription className="flex items-center justify-between gap-2">
              <span>{err}</span>
              <Button size="sm" variant="outline" className="h-7 shrink-0" onClick={() => setReload((n) => n + 1)}>
                <RefreshCw className="mr-1 h-3 w-3" /> Повторить
              </Button>
            </AlertDescription>
          </Alert>
        )}
        {!stats && !err && <Skeleton className="h-40" />}
        {stats && (
          <>
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <div className="rounded-lg border p-3">
                <div className="text-xs text-zinc-500">Current period</div>
                <div className="text-2xl font-bold">{stats.curRate !== null ? `${stats.curRate.toFixed(1)}%` : "—"}</div>
                <div className="text-xs text-zinc-400">решённых КП: {stats.curN}</div>
              </div>
              <div className="rounded-lg border p-3">
                <div className="text-xs text-zinc-500">Previous period</div>
                <div className="text-2xl font-bold">{stats.prevRate !== null ? `${stats.prevRate.toFixed(1)}%` : "—"}</div>
                <div className="text-xs text-zinc-400">решённых КП: {stats.prevN}</div>
              </div>
              <div className="rounded-lg border p-3">
                <div className="text-xs text-zinc-500">Δ к прошлому периоду</div>
                <div className={cn("text-2xl font-bold",
                  stats.deltaAbs == null ? "" : stats.deltaAbs >= 0 ? "text-emerald-600" : "text-red-600")}>
                  {stats.deltaAbs == null ? "—" : `${stats.deltaAbs >= 0 ? "+" : ""}${stats.deltaAbs.toFixed(1)} п.п.`}
                </div>
                <div className="text-xs text-zinc-400">
                  {stats.deltaRel == null ? "нет базы сравнения" : `${stats.deltaRel >= 0 ? "+" : ""}${stats.deltaRel.toFixed(1)}% относительно предыдущего`}
                </div>
              </div>
              <div className="rounded-lg border p-3">
                <div className="text-xs text-zinc-500">Sample</div>
                <div className="text-2xl font-bold">{stats.curN}</div>
                <div className="text-xs text-zinc-400">решённых КП за {days} дн.</div>
              </div>
            </div>

            <div>
              <div className="mb-1 text-sm font-medium">By segment</div>
              {stats.segments.length === 0 ? (
                <p className="text-sm text-zinc-400">За период нет решённых КП — сегменты появятся после первых WON/LOST</p>
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Сегмент (отрасль клиента)</TableHead>
                      <TableHead className="text-right">Win rate</TableHead>
                      <TableHead className="text-right">КП</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {stats.segments.map((s) => (
                      <TableRow key={s.name}>
                        <TableCell className="font-medium">{s.name}</TableCell>
                        <TableCell className="text-right">{s.pct.toFixed(1)}%</TableCell>
                        <TableCell className="text-right text-zinc-500">{s.n}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </div>

            {/* Обязательный формат вывода: данные/период/выборка/методика/ограничения (R-06-042, применяется к 6.40) */}
            <div className="rounded-lg border bg-zinc-50 p-2.5 text-[11px] leading-relaxed text-zinc-500">
              <div><span className="font-semibold text-zinc-600">Данные:</span> КП организации (WON/LOST) + отрасли клиентов (client.industry); сегмент без отрасли — «Без отрасли»</div>
              <div><span className="font-semibold text-zinc-600">Период:</span> последние {days} дн. vs предшествующие {days} дн.; дата закрытия КП — updated_at (поле closed_at в API отсутствует, прокси — момент последнего изменения КП)</div>
              <div><span className="font-semibold text-zinc-600">Выборка:</span> до 500 последних КП и до 300 клиентов (серверный лимит страницы 100){truncated ? " — выборка усечена, метрики считаются по загруженной части" : ""}</div>
              <div><span className="font-semibold text-zinc-600">Методика:</span> win rate = WON / (WON + LOST) за период; Δ — разница периодов в п.п. и % относительно предыдущего; расчёт на клиенте</div>
              <div><span className="font-semibold text-zinc-600">Ограничения:</span> updated_at меняется любой правкой КП (не только статусом) — период может включать КП, решённые раньше окна; серверной даты закрытия в контракте нет</div>
            </div>
          </>
        )}
      </CardContent>
    </Card>
  );
}

const AB_STATUS_LABELS_C14: Record<string, string> = {
  RECEIVED: "Получено", CHECKED: "Проверено", CONFLICT: "Конфликт", APPROVED: "Утверждено",
};

/** C-14 (roadmap кр.3): прогнозные показатели помечаются «прогноз, не факт» (ТЗ 66). */
function FactForecastBadge({ kind }: { kind: string }) {
  if (kind === "ACTUAL_BASED") {
    return <Badge variant="outline" className="border-emerald-200 bg-emerald-50 text-emerald-700">факт (канон)</Badge>;
  }
  return (
    <Badge variant="outline" className="border-amber-200 bg-amber-50 text-amber-700" title="Расчёт на плановых значениях проекта — фактических данных ещё нет">
      прогноз, не факт
    </Badge>
  );
}

export function AnalyticsView() {
  const [overview, setOverview] = useState<AnalyticsData | null>(null);
  const [commercial, setCommercial] = useState<CommercialData | null>(null);
  const [procurement, setProcurement] = useState<ProcurementData | null>(null);
  const [execution, setExecution] = useState<ExecutionData | null>(null);
  // R-02-002: период из верхней панели — контекст экрана (сервер /analytics/* период не принимает)
  const period = useAnalyticsPeriod();
  // C-14 (§11 задания): живой err-контракт — отдельные ошибки на каждый раздел
  // (паттерн GAP-037/C-13: ошибки не глотаются, пустота ≠ ошибка)
  const [errOverview, setErrOverview] = useState<string | null>(null);
  const [errCommercial, setErrCommercial] = useState<string | null>(null);
  const [errProcurement, setErrProcurement] = useState<string | null>(null);
  const [errExecution, setErrExecution] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let alive = true;
    const done = () => { if (alive) setBusy(false); };
    api<AnalyticsData>("/analytics/dashboard")
      .then((r) => { if (alive) { setOverview(r); setErrOverview(null); } })
      .catch((e) => { if (alive) setErrOverview(e instanceof Error ? e.message : "Ошибка загрузки"); });
    api<CommercialData>("/analytics/commercial")
      .then((r) => { if (alive) { setCommercial(r); setErrCommercial(null); } })
      .catch((e) => { if (alive) setErrCommercial(e instanceof Error ? e.message : "Ошибка загрузки"); });
    api<ProcurementData>("/analytics/procurement")
      .then((r) => { if (alive) { setProcurement(r); setErrProcurement(null); } })
      .catch((e) => { if (alive) setErrProcurement(e instanceof Error ? e.message : "Ошибка загрузки"); });
    api<ExecutionData>("/analytics/execution")
      .then((r) => { if (alive) { setExecution(r); setErrExecution(null); } })
      .catch((e) => { if (alive) setErrExecution(e instanceof Error ? e.message : "Ошибка загрузки"); });
    done();
    return () => { alive = false; };
  }, [retry]);

  const lossReasons = commercial?.loss_reasons ?? {};

  return (
    <div className="space-y-6">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Аналитика</h1>
          <p className="text-sm text-zinc-500">
            Дашборд руководителя: продажи, проекты, закупки, исполнение, финансы (ТЗ 65).
            Прогнозы помечаются «прогноз, не факт» (ТЗ 66); финансовые значения — из канона.
          </p>
          {period && (
            <Badge variant="outline" className="mt-2 gap-1.5 border-zinc-300 text-zinc-600" title="Период из верхней панели: серверная аналитика не параметризуется периодом — срез на момент запроса">
              <CalendarRange className="h-3.5 w-3.5" />
              Период: {periodDisplayLabel(period)} · выборка — вся база (API без date_from/date_to)
            </Badge>
          )}
        </div>
        <Button size="sm" variant="outline" disabled={busy}
                onClick={() => { setRetry((n) => n + 1); }} aria-label="Обновить аналитику">
          <RefreshCw className={cn("mr-1 h-3.5 w-3.5", busy && "animate-spin")} /> Обновить
        </Button>
      </div>

      {errOverview && (
        <Alert variant="destructive">
          <AlertDescription className="flex items-center justify-between gap-2">
            <span>Сводка проектов и финансов: {errOverview}</span>
            <Button size="sm" variant="outline" className="h-7 shrink-0" onClick={() => setRetry((n) => n + 1)}>
              <RefreshCw className="mr-1 h-3 w-3" /> Повторить
            </Button>
          </AlertDescription>
        </Alert>
      )}

      {overview && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <Kpi label="Проектов всего" value={String(overview.projects.total)} />
            <Kpi label="Активных" value={String(overview.projects.active)} />
            <Kpi label="Открытых проблем" value={String(overview.issues_open)} accent={overview.issues_open > 0 ? "text-amber-600" : undefined} />
            <Kpi label="Открытых рисков" value={String(overview.risks_open)} accent={overview.risks_open > 0 ? "text-amber-600" : undefined} />
          </div>
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-base">
                Финансы портфеля <FactForecastBadge kind={overview.finance.kind} />
              </CardTitle>
              <CardDescription title={marginKindTitle(overview.finance.kind)}>
                {overview.finance.kind === "ACTUAL_BASED"
                  ? "Канон: признанная выручка (акты APPROVED) − факт − незакрытая часть заказов"
                  : "Плановые значения проекта — фактических финансовых данных ещё нет"}
              </CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-2 gap-4 sm:grid-cols-4">
              <div><div className="text-xs text-zinc-500">Выручка</div><div className="text-lg font-semibold">{fmtMoney(overview.finance.revenue)}</div></div>
              <div><div className="text-xs text-zinc-500">Затраты</div><div className="text-lg font-semibold">{fmtMoney(overview.finance.cost)}</div></div>
              <div>
                <div className="text-xs text-zinc-500" title={marginKindTitle(overview.finance.kind)}>Маржа (текущая оценка)</div>
                <div className="text-lg font-semibold">{fmtMoney(overview.finance.margin)}</div>
              </div>
              <div>
                <div className="text-xs text-zinc-500" title={marginKindTitle(overview.finance.kind)}>Маржинальность</div>
                <div className="text-lg font-semibold">{fmtPercent(overview.finance.margin_percent)}</div>
              </div>
            </CardContent>
          </Card>
        </>
      )}

      <div className="grid gap-4 lg:grid-cols-2">
        {/* Исполнение (ТЗ 65: прогресс, проблемы, готовность к сдаче) */}
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base"><Factory className="h-4 w-4" /> Исполнение</CardTitle>
            <CardDescription>Прогресс, проблемы, готовность к сдаче — фактические данные, без прогнозов</CardDescription>
          </CardHeader>
          <CardContent>
            {errExecution && (
              <Alert variant="destructive">
                <AlertDescription className="flex items-center justify-between gap-2">
                  <span>{errExecution}</span>
                  <Button size="sm" variant="outline" className="h-7 shrink-0" onClick={() => setRetry((n) => n + 1)}>
                    <RefreshCw className="mr-1 h-3 w-3" /> Повторить
                  </Button>
                </AlertDescription>
              </Alert>
            )}
            {!execution && !errExecution && <Skeleton className="h-40" />}
            {execution && (
              <div className="space-y-4 text-sm">
                <div>
                  <div className="mb-1 flex items-center justify-between">
                    <span className="text-zinc-500">Пакеты работ по статусам</span>
                    {execution.work_packages.avg_active_progress_percent !== null && (
                      <span className="font-medium">{fmtPercent(execution.work_packages.avg_active_progress_percent, 1)} средний прогресс</span>
                    )}
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {Object.keys(execution.work_packages.by_status).length === 0 && (
                      <span className="text-sm text-zinc-400">Пакетов работ нет</span>
                    )}
                    {Object.entries(execution.work_packages.by_status).map(([s, n]) => (
                      <Badge key={s} variant="outline" className={cn(toneBadge(s), s === "BLOCKED" && n > 0 && "border-red-200 bg-red-50 text-red-700")}>
                        {WP_STATUS_LABELS[s] ?? s}: {n}
                      </Badge>
                    ))}
                  </div>
                </div>
                <div>
                  <div className="mb-1 text-zinc-500">Проблемы</div>
                  <div className="flex flex-wrap gap-1.5">
                    {Object.keys(execution.issues_by_severity).length === 0 && execution.open_shortages === 0 && execution.overdue_tasks === 0 && (
                      <span className="text-sm text-zinc-400">Открытых проблем нет</span>
                    )}
                    {Object.entries(execution.issues_by_severity).map(([s, n]) => (
                      <Badge key={s} variant="outline" className={severityBadge(s)}>{s}: {n}</Badge>
                    ))}
                    {execution.open_shortages > 0 && (
                      <Badge variant="outline" className="border-amber-200 bg-amber-50 text-amber-700">Дефицитов: {execution.open_shortages}</Badge>
                    )}
                    {execution.overdue_tasks > 0 && (
                      <Badge variant="outline" className="border-red-200 bg-red-50 text-red-700">Просрочено задач: {execution.overdue_tasks}</Badge>
                    )}
                  </div>
                </div>
                <div>
                  <div className="mb-1 text-zinc-500">Готовность к сдаче</div>
                  <div className="flex flex-wrap gap-1.5">
                    <Badge variant="outline">Сдача ≤ 30 дней: {execution.handover_window_projects}</Badge>
                    {Object.entries(execution.as_built.by_status).map(([s, n]) => (
                      <Badge key={s} variant="outline" className={cn(toneBadge(s), s === "CONFLICT" && n > 0 && "border-red-200 bg-red-50 text-red-700")}>
                        {AB_STATUS_LABELS_C14[s] ?? s}: {n}
                      </Badge>
                    ))}
                    {Object.keys(execution.as_built.by_status).length === 0 && (
                      <span className="text-sm text-zinc-400">Исполнительной документации нет</span>
                    )}
                  </div>
                  {execution.as_built.conflicts > 0 && (
                    <p className="mt-1 text-xs text-red-600">Конфликтных as-built: {execution.as_built.conflicts} — требуется разбор до сдачи</p>
                  )}
                </div>
              </div>
            )}
          </CardContent>
        </Card>

        {/* Продажи (ТЗ 65) + win/loss */}
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base"><ClipboardCheck className="h-4 w-4" /> Продажи</CardTitle>
            <CardDescription>Конверсия, средние значения, причины проигрышей (win/loss)</CardDescription>
          </CardHeader>
          <CardContent>
            {errCommercial && (
              <Alert variant="destructive">
                <AlertDescription className="flex items-center justify-between gap-2">
                  <span>{errCommercial}</span>
                  <Button size="sm" variant="outline" className="h-7 shrink-0" onClick={() => setRetry((n) => n + 1)}>
                    <RefreshCw className="mr-1 h-3 w-3" /> Повторить
                  </Button>
                </AlertDescription>
              </Alert>
            )}
            {!commercial && !errCommercial && <Skeleton className="h-40" />}
            {commercial && (
              <div className="space-y-3 text-sm">
                <div className="grid grid-cols-2 gap-3">
                  <div><div className="text-xs text-zinc-500">Лидов (всего / выиграно / проиграно)</div>
                    <div className="font-semibold">{commercial.leads_total} / {commercial.leads_won} / {commercial.leads_lost}</div></div>
                  <div><div className="text-xs text-zinc-500">Конверсия в win</div>
                    <div className="font-semibold">{fmtPercent(commercial.win_rate_percent, 1)}</div></div>
                  <div><div className="text-xs text-zinc-500">КП всего / выиграно</div>
                    <div className="font-semibold">{commercial.quotes_total} / {commercial.quotes_won}</div></div>
                  <div><div className="text-xs text-zinc-500" title="Средняя маржа выигранных КП — фактические значения по заключённым сделкам">Средняя маржа выигранных КП</div>
                    <div className="font-semibold">{fmtPercent(commercial.avg_margin_percent, 1)}</div></div>
                </div>
                <div>
                  <div className="mb-1 text-zinc-500">Причины проигрышей (loss_reason)</div>
                  {Object.keys(lossReasons).length === 0 ? (
                    <p className="text-zinc-400">Данных нет — причина фиксируется при переходе КП в «Проиграно»</p>
                  ) : (
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Причина</TableHead>
                          <TableHead className="text-right">КП</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {Object.entries(lossReasons).sort((a, b) => b[1] - a[1]).map(([reason, n]) => (
                          <TableRow key={reason}>
                            <TableCell>{LOSS_REASONS_TZ47.includes(reason) ? reason : reason}</TableCell>
                            <TableCell className="text-right font-medium">{n}</TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  )}
                </div>
                {/* R-06-042: обязательный формат вывода — данные/период/выборка/методика/ограничения */}
                <div className="rounded-lg border bg-zinc-50 p-2.5 text-[11px] leading-relaxed text-zinc-500">
                  <div><span className="font-semibold text-zinc-600">Данные:</span> лиды и КП организации (soft-deleted исключены)</div>
                  <div><span className="font-semibold text-zinc-600">Период:</span> вся база организации, срез на момент запроса</div>
                  <div><span className="font-semibold text-zinc-600">Выборка:</span> {commercial.leads_total} лидов · {commercial.quotes_total} КП</div>
                  <div><span className="font-semibold text-zinc-600">Методика:</span> win rate = WON / все лиды; средняя маржа — по выигранным КП</div>
                  <div><span className="font-semibold text-zinc-600">Ограничения:</span> {commercial.note}</div>
                </div>
                <p className="text-xs text-zinc-400">{commercial.note}</p>
              </div>
            )}
          </CardContent>
        </Card>

        {/* R-06-041 (ТЗ 6.40 Commercial Analytics): Win Rate — current/previous, sample, by segment */}
        <WinRateCard />

        {/* Закупки (ТЗ 65) */}
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base"><Archive className="h-4 w-4" /> Закупки</CardTitle>
            <CardDescription>Объём, отклонения, дефициты</CardDescription>
          </CardHeader>
          <CardContent>
            {errProcurement && (
              <Alert variant="destructive">
                <AlertDescription className="flex items-center justify-between gap-2">
                  <span>{errProcurement}</span>
                  <Button size="sm" variant="outline" className="h-7 shrink-0" onClick={() => setRetry((n) => n + 1)}>
                    <RefreshCw className="mr-1 h-3 w-3" /> Повторить
                  </Button>
                </AlertDescription>
              </Alert>
            )}
            {!procurement && !errProcurement && <Skeleton className="h-24" />}
            {procurement && (
              <div className="space-y-3 text-sm">
                <div className="grid grid-cols-2 gap-3">
                  <div><div className="text-xs text-zinc-500">Заказов всего</div>
                    <div className="font-semibold">{procurement.orders_total}</div></div>
                  <div><div className="text-xs text-zinc-500" title={procurement.orders_total_amount_note}>Сумма заказов (документная, Σ заголовков PO)</div>
                    <div className="font-semibold">{fmtMoney(procurement.orders_total_amount)}</div></div>
                  <div><div className="text-xs text-zinc-500">Заказов просрочено</div>
                    <div className={cn("font-semibold", procurement.orders_delayed > 0 && "text-amber-600")}>{procurement.orders_delayed}</div></div>
                  <div><div className="text-xs text-zinc-500">Открытых дефицитов</div>
                    <div className={cn("font-semibold", procurement.open_shortages > 0 && "text-amber-600")}>{procurement.open_shortages}</div></div>
                </div>
                <p className="text-xs text-zinc-400">{procurement.orders_total_amount_note}</p>
              </div>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
