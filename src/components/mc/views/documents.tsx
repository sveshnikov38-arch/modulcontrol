"use client";

/**
 * Раздел «Документы» — единый реестр документов организации.
 * Бэкенд: documents (generic CRUD: list с фильтрами entity_type/entity_id/document_type/status,
 * поиск по имени), upload (multipart), download (подписанный URL), DocumentViewer.
 * Карточки RFQ/проектов сохраняют свои точечные вкладки документов — здесь агрегация.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from "@/components/ui/select";
import { DocumentViewer, type DocumentRow } from "@/components/mc/document-viewer";
import { ProvenanceBadge, DemoPlaceholderWarning, type ProvenanceInfo } from "@/components/mc/provenance-badge";
import { api, apiUrl, apiList, apiUpload, can, ApiError, type Me } from "@/lib/mc-api";
import { fmtDateTime } from "@/lib/mc-format";
import { useToast } from "@/hooks/use-toast";
import { cn } from "@/lib/utils";
// R-06-048: тулбар таблиц (поиск/колонки/выбор/bulk); R-06-058: hash-синк и CopyLink
import {
  DataTableToolbar, PaginationBar, SelectionCellCheckbox, SelectionHeaderCheckbox,
  exportRowsCsv, useRowSelection, useVisibleColumns,
  type BulkAction, type ColumnDef,
} from "@/components/mc/data-table-toolbar";
import { CopyLinkButton } from "@/components/mc/copy-link-button";
import { replaceObjectHash } from "@/lib/mc-hash";
import {
  AlertTriangle, CheckCircle2, Download, FileText, FolderOpen, History, Inbox, Loader2, Paperclip, RefreshCw, Search, ShieldCheck, Trash2, Upload,
} from "lucide-react";

/* ---------- Справочники ---------- */

const ENTITY_TYPES = [
  { value: "RFQ", label: "RFQ" },
  { value: "PROJECT", label: "Проект" },
  { value: "CONTRACT", label: "Договор" },
  { value: "PO", label: "Заказ поставщику" },
  { value: "DELIVERY", label: "Поставка" },
] as const;

const DOC_TYPES = [
  { value: "RFQ_LETTER", label: "Письмо RFQ" },
  { value: "SPECIFICATION", label: "Спецификация" },
  { value: "QUOTE", label: "КП" },
  { value: "CONTRACT", label: "Договор" },
  { value: "INVOICE", label: "Счёт" },
  { value: "ACT", label: "Акт" },
  { value: "WAYBILL", label: "Накладная" },
  { value: "AS_BUILT", label: "As-built" },
  { value: "OTHER", label: "Прочее" },
] as const;

const STATUS_FILTERS = [
  { value: "READY", label: "Готов" },
  { value: "PROCESSING", label: "В обработке" },
  { value: "UPLOADED", label: "Загружен" },
  { value: "REVIEW_REQUIRED", label: "Требует проверки" },
  { value: "FAILED", label: "Ошибка" },
] as const;

/* Очередь ручной проверки (MASTER SPEC W5): причина видна (OCR не выполнен /
   низкая уверенность классификации), переобработка — без загрузки новой версии. */
interface ReviewQueueItem {
  id: string; name: string; status: string; document_type: string;
  classification_type: string | null; classification_confidence: number | null;
  review_required: boolean;
  ocr?: { needed?: boolean; status?: string; provider?: string; reason?: string } | null;
}

function DocumentsReviewQueue({ onLoadDoc }: { onLoadDoc: (id: string) => void }) {
  const [items, setItems] = useState<ReviewQueueItem[] | null>(null);
  const [total, setTotal] = useState(0);
  const [busyId, setBusyId] = useState<string | null>(null);
  const { toast } = useToast();

  const load = useCallback(() => {
    api<{ items: ReviewQueueItem[]; total: number }>("/documents/review/queue")
      .then((r) => { setItems(r.items ?? []); setTotal(r.total ?? 0); })
      .catch(() => setItems([]));
  }, []);

  useEffect(() => { load(); }, [load]);

  const reprocess = async (item: ReviewQueueItem) => {
    setBusyId(item.id);
    try {
      await api(`/documents/${item.id}/reprocess`, { method: "POST" });
      toast({ title: "Повторная обработка поставлена", description: item.name });
      setTimeout(load, 2500);
    } catch (e) {
      toast({ title: "Не удалось поставить переобработку", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally {
      setBusyId(null);
    }
  };

  if (items === null) return <Skeleton className="h-24" />;
  if (items.length === 0) {
    return (
      <Card>
        <CardContent className="flex items-center gap-2 p-3 text-sm text-zinc-500">
          <CheckCircle2 className="h-4 w-4 text-emerald-600" />
          Очередь проверки пуста: все документы обработаны (или ожидают пайплайн)
        </CardContent>
      </Card>
    );
  }
  return (
    <Card>
      <CardContent className="p-3">
        <div className="mb-2 flex items-center justify-between text-sm font-medium">
          <span>Требуют ручной проверки: {total}</span>
          <Button size="sm" variant="ghost" onClick={load}><RefreshCw className="h-3.5 w-3.5" /></Button>
        </div>
        <div className="max-h-64 space-y-2 overflow-y-auto pr-1">
          {items.map((item) => (
            <div key={item.id} className="flex flex-wrap items-center justify-between gap-2 rounded-md border px-2.5 py-2">
              <div className="min-w-0">
                <button className="truncate text-sm font-medium hover:underline" onClick={() => onLoadDoc(item.id)}>
                  {item.name}
                </button>
                <div className="text-xs text-zinc-500">
                  {item.classification_type ?? "тип не определён"}
                  {item.classification_confidence != null && ` · уверенность ${(item.classification_confidence * 100).toFixed(0)}%`}
                  {item.ocr?.needed && item.ocr.status !== "READY" && ` · OCR: ${item.ocr.status} (${item.ocr.provider ?? "—"}${item.ocr.reason ? `: ${item.ocr.reason}` : ""})`}
                </div>
              </div>
              <Button size="sm" variant="outline" onClick={() => reprocess(item)} disabled={busyId === item.id}>
                <RefreshCw className="mr-1 h-3 w-3" /> Переобработать
              </Button>
            </div>
          ))}
        </div>
      </CardContent>
    </Card>
  );
}

const PROCESSING_STATUSES = ["UPLOADED", "PROCESSING", "OCR", "EXTRACTING", "VALIDATING", "MATCHING", "INDEXING"];

function docTypeLabel(t: string): string {
  return DOC_TYPES.find((d) => d.value === t)?.label ?? t;
}
function entityTypeLabel(t: string | null): string {
  if (!t) return "—";
  return ENTITY_TYPES.find((e) => e.value === t.toUpperCase())?.label ?? t;
}

const NONE = "__none";

/* ---------- Реестр ---------- */

interface DocRowFull extends DocumentRow {
  entity_type: string | null;
  entity_id: string | null;
  source: string | null;
  // W9 W1 (additive): provenance текущей версии (R2 §2)
  provenance?: ProvenanceInfo | null;
}

/** R-06-048: колонки CSV-экспорта выбранных документов. */
const DOC_CSV_COLUMNS: ColumnDef<DocRowFull>[] = [
  { key: "name", label: "Название", value: (r) => r.name },
  { key: "document_type", label: "Тип", value: (r) => r.document_type },
  { key: "entity", label: "Привязка", value: (r) => [r.entity_type, r.entity_id].filter(Boolean).join(":") },
  { key: "status", label: "Статус", value: (r) => r.status },
  { key: "source", label: "Источник", value: (r) => r.source ?? "UPLOAD" },
  { key: "created_at", label: "Создан", value: (r) => r.created_at ?? "" },
];

/** R-06-048: пикер колонок тулбара (синхронизирован с шапкой таблицы). */
const DOC_TOOLBAR_COLUMNS = [
  { key: "name", label: "Название" },
  { key: "type", label: "Тип" },
  { key: "entity", label: "Привязка" },
  { key: "source", label: "Источник" },
  { key: "status", label: "Статус" },
  { key: "provenance", label: "Происхождение" },
  { key: "created", label: "Создан" },
];

interface EntityOption { id: string; label: string }

/** W9 W2: машинный код ошибки контракта (409/403/404/410) из ApiError. */
function getErrorCode(e: unknown): string | null {
  return e instanceof ApiError ? e.code : null;
}

/* ---------- W9 Provenance: сводка, verify, история (Addendum R2 §2.1/§3.10) ---------- */

interface ProvenanceSummary {
  organization_id: string;
  total_versions: number;
  by_effective_classification: Record<string, number>;
  by_provenance_x_file_state: Record<string, Record<string, number>>;
  file_expected: number;
}

interface ProvenanceHistoryEvent {
  id: string;
  version_id: string;
  action: string;
  old_value: Record<string, unknown> | null;
  new_value: Record<string, unknown> | null;
  actor_type: string;
  user_id: string | null;
  source: string | null;
  request_id: string | null;
  created_at: string | null;
}

/** Цветовая схема сводного ярлыка — зеркалит ProvenanceBadge (R2 §2.3). */
const EFFECTIVE_META: Record<string, { label: string; className: string }> = {
  ORIGINAL: { label: "ORIGINAL", className: "border-emerald-200 bg-emerald-50 text-emerald-700" },
  SYNTHETIC_DEMO: { label: "SYNTHETIC_DEMO", className: "border-amber-300 bg-amber-50 text-amber-800" },
  PLACEHOLDER_BACKFILL: { label: "PLACEHOLDER_BACKFILL", className: "border-amber-200 bg-amber-50 text-amber-700" },
  FILE_CORRUPTED: { label: "FILE_CORRUPTED", className: "border-red-200 bg-red-50 text-red-700" },
  FILE_MISSING: { label: "FILE_MISSING", className: "border-orange-200 bg-orange-50 text-orange-700" },
  NOT_PROVIDED: { label: "NOT_PROVIDED", className: "border-zinc-200 bg-zinc-50 text-zinc-600" },
  UNKNOWN: { label: "UNKNOWN", className: "border-zinc-200 bg-zinc-50 text-zinc-600" },
};

const PROV_ROWS = ["ORIGINAL", "SYNTHETIC_DEMO", "PLACEHOLDER_BACKFILL", "UNKNOWN"];
const STATE_COLS = ["NOT_PROVIDED", "NOT_VERIFIED", "VERIFIED", "FILE_MISSING", "FILE_CORRUPTED"];

/** Организационная сводка provenance: counts по effective_classification + матрица
 *  provenance × file_state (R2 §3.10). Только чтение; обновляется после verify. */
function ProvenanceSummaryCard({ refreshKey }: { refreshKey: number }) {
  const [summary, setSummary] = useState<ProvenanceSummary | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    api<ProvenanceSummary>("/documents/provenance-summary")
      .then((s) => { setSummary(s); setFailed(false); })
      .catch(() => setFailed(true));
  }, [refreshKey]);

  if (failed) {
    return (
      <div className="rounded-lg border border-zinc-200 bg-zinc-50 px-3 py-2 text-xs text-zinc-500">
        Сводка provenance недоступна (backend вернул ошибку).
      </div>
    );
  }
  if (!summary) return <Skeleton className="h-24" />;

  const originals = summary.by_effective_classification["ORIGINAL"] ?? 0;
  return (
    <Card>
      <CardContent className="p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <ShieldCheck className="h-4 w-4 text-emerald-600" aria-hidden />
            <h2 className="text-sm font-semibold">Происхождение документов (provenance)</h2>
          </div>
          <p className="text-xs text-zinc-500">
            Две независимые оси: происхождение записи × физическое состояние файла (R2 §2)
          </p>
        </div>
        <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-6">
          <div className="rounded-lg border bg-white p-3">
            <div className="text-xl font-bold">{summary.total_versions}</div>
            <div className="text-[11px] text-zinc-500">Всего версий</div>
          </div>
          <div className="rounded-lg border bg-white p-3">
            <div className="text-xl font-bold">{summary.file_expected}</div>
            <div className="text-[11px] text-zinc-500">Файл предусматривался</div>
          </div>
          {Object.entries(summary.by_effective_classification).map(([cls, count]) => {
            const meta = EFFECTIVE_META[cls] ?? EFFECTIVE_META.UNKNOWN;
            return (
              <div key={cls} className={cn("rounded-lg border p-3", meta.className.split(" ").slice(0, 2).join(" "))}>
                <div className="text-xl font-bold">{count}</div>
                <div className="text-[11px]">{meta.label}</div>
              </div>
            );
          })}
        </div>
        {/* Матрица provenance × file_state (R2 §3.10) */}
        <div className="mt-3 overflow-x-auto">
          <table className="w-full min-w-[560px] text-xs">
            <thead>
              <tr className="text-left text-zinc-400">
                <th className="py-1.5 pr-3 font-medium">Происхождение \ Файл</th>
                {STATE_COLS.map((s) => <th key={s} className="px-2 py-1.5 font-medium">{s}</th>)}
              </tr>
            </thead>
            <tbody>
              {PROV_ROWS.map((prov) => {
                const row = summary.by_provenance_x_file_state[prov] ?? {};
                const rowTotal = Object.values(row).reduce((a, b) => a + b, 0);
                return (
                  <tr key={prov} className="border-t">
                    <td className="py-1.5 pr-3 font-medium text-zinc-700">{prov}</td>
                    {STATE_COLS.map((s) => {
                      const v = row[s] ?? 0;
                      return (
                        <td key={s} className={cn("px-2 py-1.5 tabular-nums", v > 0 ? "font-semibold text-zinc-800" : "text-zinc-300")}>
                          {v > 0 ? v : "—"}
                        </td>
                      );
                    })}
                    <td className="px-2 py-1.5 text-right text-zinc-400">Σ {rowTotal}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {originals < summary.total_versions && (
          <p className="mt-2 text-[11px] text-zinc-400">
            ORIGINAL + VERIFIED = доказанное происхождение; остальные классификации видны выше.
            Verify запускает физическую SHA-256 сверку файла (кнопка в строке документа, право document.verify).
          </p>
        )}
      </CardContent>
    </Card>
  );
}

/** Append-only история provenance версий документа (R2 §3.1): события из audit_logs.
 *  Контракт backend: { document_id, versions: [...], events: [...] }. */
function ProvenanceHistoryDialog({ doc, onClose }: { doc: DocRowFull | null; onClose: () => void }) {
  // Гейт по docId: данные показываются только для текущего документа
  const [data, setData] = useState<{
    docId: string;
    versions: { id: string; version_number: number; provenance: string | null; file_state: string | null; verified_sha256: string | null }[];
    events: ProvenanceHistoryEvent[];
  } | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!doc) return; // закрыто — состояние не трогаем
    let cancelled = false;
    const docId = doc.id;
    api<{ document_id: string; versions: { id: string; version_number: number; provenance: string | null; file_state: string | null; verified_sha256: string | null }[]; events: ProvenanceHistoryEvent[] }>(
      `/documents/${docId}/provenance-history`)
      .then((r) => { if (!cancelled) { setData({ docId, versions: r.versions ?? [], events: r.events ?? [] }); setFailed(false); } })
      .catch(() => { if (!cancelled) { setData({ docId, versions: [], events: [] }); setFailed(true); } });
    return () => { cancelled = true; };
  }, [doc]);

  const current = doc && data?.docId === doc.id ? data : null;
  const events = current?.events ?? null;
  const showFailed = failed && current !== null;

  function evMeta(e: ProvenanceHistoryEvent) {
    const oldV = (e.old_value ?? {}) as { provenance?: string | null; file_state?: string | null };
    const newV = (e.new_value ?? {}) as {
      provenance?: string | null; file_state?: string | null;
      basis?: { kind?: string; summary?: string; evidence_refs?: unknown[] };
    };
    return { oldV, newV };
  }

  return (
    <Dialog open={doc !== null} onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <History className="h-4 w-4" /> История происхождения
          </DialogTitle>
          <DialogDescription>
            Append-only журнал provenance всех версий документа{doc ? ` «${doc.name}»` : ""} (R2 §3.1).
            Изменить или удалить события невозможно — доказательная цепочка.
          </DialogDescription>
        </DialogHeader>
        {showFailed && <p className="text-sm text-red-600">Не удалось загрузить историю.</p>}
        {!failed && current === null && <Skeleton className="h-24" />}
        {!failed && current !== null && (
          <>
            {/* Версии документа: две оси provenance × file_state */}
            {(current.versions.length ?? 0) > 0 && (
              <div className="rounded-lg border bg-zinc-50 p-3">
                <p className="text-xs font-medium text-zinc-600">Версии документа</p>
                <div className="mt-2 space-y-1.5">
                  {current.versions.map((v) => (
                    <div key={v.id} className="flex flex-wrap items-center gap-2 text-xs">
                      <Badge variant="outline" className="text-[10px]">v{v.version_number}</Badge>
                      <span className="font-medium">{v.provenance ?? "UNKNOWN"}</span>
                      <span className="text-zinc-400">·</span>
                      <span>{v.file_state ?? "NOT_VERIFIED"}</span>
                      {v.verified_sha256 && (
                        <span className="font-mono text-[10px] text-zinc-400" title={v.verified_sha256}>
                          sha256: {v.verified_sha256.slice(0, 12)}…
                        </span>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            )}
            {current.events.length === 0 && (
              <p className="text-sm text-zinc-500">Событий provenance для этого документа ещё нет — переходы фиксируются при verify/remediation.</p>
            )}
            {current.events.length > 0 && events && (
              <ol className="max-h-72 space-y-3 overflow-y-auto pr-1">
            {events.map((e) => {
              const { oldV, newV } = evMeta(e);
              const stateChanged = oldV.file_state !== newV.file_state;
              const provChanged = oldV.provenance !== newV.provenance;
              return (
                <li key={e.id} className="rounded-lg border bg-white p-3 text-sm">
                  <div className="flex flex-wrap items-center gap-2 text-xs text-zinc-500">
                    <Badge variant="secondary" className="text-[10px]">{e.actor_type}</Badge>
                    <span>{fmtDateTime(e.created_at)}</span>
                    {e.source && <span className="text-zinc-400">· {e.source}</span>}
                  </div>
                  <div className="mt-2 flex flex-wrap items-center gap-1.5">
                    {provChanged && (
                      <span className="text-xs">
                        Происхождение: <b>{oldV.provenance ?? "UNKNOWN"}</b> → <b>{newV.provenance ?? "UNKNOWN"}</b>
                      </span>
                    )}
                    <span className="text-xs">
                      Файл: <b>{oldV.file_state ?? "NOT_VERIFIED"}</b> {stateChanged ? "→" : "="} <b>{newV.file_state ?? "—"}</b>
                    </span>
                  </div>
                  {newV.basis?.summary && (
                    <p className="mt-1.5 text-xs text-zinc-500">{newV.basis.kind}: {newV.basis.summary}</p>
                  )}
                  {newV.basis?.evidence_refs && newV.basis.evidence_refs.length > 0 && (
                    <p className="mt-0.5 text-[11px] text-zinc-400">
                      Доказательства: {newV.basis.evidence_refs.length} ссылк{(newV.basis.evidence_refs.length % 10 === 1 && newV.basis.evidence_refs.length !== 11) ? "а" : "и"}
                      {typeof (newV.basis.evidence_refs[0] as { value?: string })?.value === "string"
                        && (newV.basis.evidence_refs[0] as { value: string }).value.length > 20
                        && <> · {(newV.basis.evidence_refs[0] as { value: string }).value.slice(0, 16)}…</>}
                    </p>
                  )}
                  {e.request_id && <p className="mt-0.5 font-mono text-[10px] text-zinc-300">req: {e.request_id}</p>}
                </li>
              );
            })}
          </ol>
            )}
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}

export function DocumentsView({ me, openDocId }: { me: Me; openDocId?: string | null }) {
  const { toast } = useToast();
  const [rows, setRows] = useState<DocRowFull[] | null>(null);
  const [total, setTotal] = useState(0);
  const [err, setErr] = useState<string | null>(null);

  // фильтры
  const [q, setQ] = useState("");
  const [entityType, setEntityType] = useState(NONE);
  const [docType, setDocType] = useState(NONE);
  const [status, setStatus] = useState(NONE);
  // R-06-048: пейджинг/выбор/колонки
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [bulkBusy, setBulkBusy] = useState(false);
  const selection = useRowSelection<DocRowFull>(rows ?? [], (r) => r.id);
  const [columns, toggleColumn] = useVisibleColumns(
    "documents", ["name", "type", "entity", "source", "status", "provenance", "created"],
  );

  // имена привязанных сущностей: { "PROJECT": {id: label} }
  const [entityNames, setEntityNames] = useState<Record<string, Record<string, string>>>({});

  const [viewerDoc, setViewerDoc] = useState<DocRowFull | null>(null);
  const [historyDoc, setHistoryDoc] = useState<DocRowFull | null>(null);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  // W9: сводка provenance обновляется после verify/удаления
  const [provRefresh, setProvRefresh] = useState(0);

  const canUpload = can(me.permissions, "document.upload");
  const canDelete = can(me.permissions, "document.delete");
  const canVerify = can(me.permissions, "document.verify");

  const load = useCallback(() => {
    // R-06-048: серверный пейджинг page/page_size (лимит сервера ≤100)
    const params = new URLSearchParams({ page: String(page), page_size: String(pageSize) });
    if (q.trim()) params.set("q", q.trim());
    if (entityType !== NONE) params.set("entity_type", entityType);
    if (docType !== NONE) params.set("document_type", docType);
    if (status !== NONE) params.set("status", status);
    setErr(null);
    apiList<DocRowFull>(`/documents?${params.toString()}`)
      .then((r) => { setRows(r.rows); setTotal(r.total); selection.clear(); })
      .catch((e) => { setErr(e instanceof Error ? e.message : "Не удалось загрузить документы"); setRows([]); });
  }, [q, entityType, docType, status, page, pageSize]);

  useEffect(() => {
    const t = setTimeout(load, q ? 300 : 0);
    return () => clearTimeout(t);
  }, [load, q]);

  // Подписи привязанных сущностей: догружаем справочники только для типов, что реально есть
  useEffect(() => {
    if (!rows) return;
    const present = new Set(rows.map((r) => (r.entity_type ?? "").toUpperCase()).filter(Boolean));
    const need: Record<string, string> = {
      RFQ: "/rfqs?page_size=100",
      PROJECT: "/projects?page_size=100",
      CONTRACT: "/contracts?page_size=100",
      PO: "/purchase-orders?page_size=100",
      DELIVERY: "/deliveries?page_size=100",
    };
    (Object.keys(need) as (keyof typeof need)[]).forEach(async (t) => {
      if (!present.has(t)) return;
      if (entityNames[t]) return; // уже загружено
      try {
        const r = await apiList<{ id: string; number: string; name?: string | null; title?: string | null }>(need[t]);
        const map: Record<string, string> = {};
        r.rows.forEach((row) => {
          map[row.id] = [row.number, row.name || row.title].filter(Boolean).join(" · ");
        });
        setEntityNames((prev) => ({ ...prev, [t]: map }));
      } catch { /* справочник недоступен — покажем только тип */ }
    });
  }, [rows]);

  // Плитки-счётчики по типам (по всем загруженным документам без фильтра типа)
  const tiles = useMemo(() => {
    const byType: Record<string, number> = {};
    (rows ?? []).forEach((r) => { byType[r.document_type] = (byType[r.document_type] ?? 0) + 1; });
    return DOC_TYPES.filter((d) => byType[d.value]).map((d) => ({ ...d, count: byType[d.value] }));
  }, [rows]);

  // R-06-058: deep link #/documents/<id> — открыть просмотрщик, если документ загружен;
  // иначе точечный GET /documents/{id}; 404 — честный тост (не фейк).
  const handledDocRef = useRef<string | null>(null);
  useEffect(() => {
    if (!openDocId) { handledDocRef.current = null; return; }
    if (handledDocRef.current === openDocId) return;
    const inList = rows?.find((r) => r.id === openDocId);
    if (inList) {
      handledDocRef.current = openDocId;
      setViewerDoc(inList);
      return;
    }
    if (rows === null) return; // реестр ещё грузится
    let alive = true;
    api<DocRowFull>(`/documents/${openDocId}`)
      .then((row) => {
        if (!alive) return;
        handledDocRef.current = openDocId;
        setRows((prev) => (prev?.some((r) => r.id === row.id) ? prev : [row, ...(prev ?? [])]));
        setViewerDoc(row);
      })
      .catch(() => {
        if (alive) toast({ title: "Документ по ссылке не найден", description: "Возможно, он удалён или нет права document.read", variant: "destructive" });
      });
    return () => { alive = false; };
  }, [openDocId, rows, toast]);

  /** R-06-048: bulk-действия реестра. documents в whitelist /bulk-action →
   *  серверный reprocess (право document.upload); экспорт выбранных — безопасный минимум. */
  const bulkActions: BulkAction<DocRowFull>[] = useMemo(() => {
    const actions: BulkAction<DocRowFull>[] = [
      {
        id: "export-selected",
        label: "Экспорт выбранного",
        icon: Download,
        run: (clearSelection) => {
          if (selection.count === 0) return;
          exportRowsCsv(
            selection.selectedRows,
            DOC_CSV_COLUMNS,
            "documents-selected.csv",
          );
          toast({ title: `Экспортировано строк: ${selection.count}`, description: "documents-selected.csv" });
          clearSelection();
        },
      },
    ];
    if (canUpload) {
      actions.unshift({
        id: "reprocess",
        label: "Повторная обработка",
        icon: RefreshCw,
        run: async (clearSelection) => {
          if (bulkBusy || selection.count === 0) return;
          setBulkBusy(true);
          try {
            const res = await api<{ total: number; succeeded: string[]; failed: { id: string; message: string }[] }>(
              "/documents/bulk-action",
              { method: "POST", body: { ids: selection.selectedRows.map((r) => r.id), action: "reprocess" } },
            );
            const failedCount = res.failed?.length ?? 0;
            toast({
              title: `Повторная обработка: ${res.succeeded?.length ?? 0} из ${res.total}`,
              description: failedCount > 0
                ? `Не удалось: ${failedCount} (например, нет текущей версии)`
                : "Постановка в pipeline подтверждена сервером",
              variant: failedCount > 0 ? "destructive" : undefined,
            });
            clearSelection();
            load();
          } catch (e) {
            toast({ title: "Bulk reprocess не выполнен", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
          } finally {
            setBulkBusy(false);
          }
        },
      });
    }
    return actions;
  }, [canUpload, selection.count, selection.selectedRows, bulkBusy]);


  function entityLabel(r: DocRowFull): string {
    if (!r.entity_type || !r.entity_id) return "—";
    const t = r.entity_type.toUpperCase();
    const name = entityNames[t]?.[r.entity_id];
    return name ? `${entityTypeLabel(t)} · ${name}` : entityTypeLabel(t);
  }

  async function download(row: DocRowFull) {
    setBusyId(row.id);
    try {
      const { url } = await api<{ url: string }>(`/documents/${row.id}/download`);
      // подписанная ссылка относительная (/api/v1/...) — переписываем через прокси /api/mc
      window.open(url.startsWith("/api/v1") ? apiUrl(url) : url, "_blank", "noopener");
    } catch (e) {
      // W9 W2: ошибки выдачи НЕ маскируются под успех — показываем код контракта
      const code = getErrorCode(e);
      const messages: Record<string, { title: string; description: string }> = {
        DOCUMENT_FILE_CORRUPTED: {
          title: "Скачивание запрещено (409)",
          description: "Синтетическая seed-заглушка либо файл с нарушенной целостностью не выдаётся (DOCUMENT_FILE_CORRUPTED).",
        },
        DOCUMENT_PROVENANCE_UNKNOWN: {
          title: "Скачивание запрещено (403)",
          description: "Происхождение файла не доказано — выдача заблокирована (DOCUMENT_PROVENANCE_UNKNOWN).",
        },
        DOCUMENT_FILE_MISSING: {
          title: "Файл отсутствует (404)",
          description: "Физический файл этого документа отсутствует в хранилище (DOCUMENT_FILE_MISSING).",
        },
        WRITE_LOCKDOWN_ACTIVE: {
          title: "Контур в режиме lockdown (403)",
          description: "Операция заблокирована глобальным WRITE_LOCKDOWN — записи и выдача файлов отключены владельцем.",
        },
      };
      const m = code ? messages[code] : undefined;
      toast({
        title: m?.title ?? "Не удалось получить ссылку",
        description: m?.description ?? (e instanceof Error ? e.message : "—"),
        variant: "destructive",
      });
    } finally {
      setBusyId(null);
    }
  }

  async function remove(row: DocRowFull) {
    if (!window.confirm(`Удалить документ «${row.name}»?`)) return;
    setBusyId(row.id);
    try {
      await api(`/documents/${row.id}`, { method: "DELETE" });
      toast({ title: "Документ удалён" });
      load();
      setProvRefresh((x) => x + 1);
    } catch (e) {
      toast({ title: "Не удалось удалить", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally {
      setBusyId(null);
    }
  }

  /** W9 W1: on-demand верификация — физическая SHA-256 сверка файла (R2 §3.2).
   *  Исход не маскируется: VERIFIED / FILE_MISSING / FILE_CORRUPTED показываются как есть. */
  async function verify(row: DocRowFull) {
    setBusyId(row.id);
    try {
      const res = await api<{ transitioned: boolean; file_state: string; security_event?: string }>(
        `/documents/${row.id}/verify`, { method: "POST", body: {} });
      const state = res.file_state;
      if (state === "VERIFIED") {
        toast({ title: "Файл проверен (VERIFIED)", description: "SHA-256 и размер совпадают с заявленными. file_state обновлён." });
      } else if (state === "FILE_MISSING") {
        toast({ title: "Файл отсутствует (FILE_MISSING)", description: "Физический файл не найден в хранилище — первая потеря зафиксирована честно.", variant: "destructive" });
      } else if (state === "FILE_CORRUPTED") {
        toast({ title: "Целостность нарушена (FILE_CORRUPTED)", description: "Байты не соответствуют заявленному SHA-256 — зафиксировано security-событие.", variant: "destructive" });
      } else {
        toast({ title: `Verify: ${state}` });
      }
      load();
      setProvRefresh((x) => x + 1);
    } catch (e) {
      toast({ title: "Verify не выполнен", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally {
      setBusyId(null);
    }
  }

  const filtersActive = q.trim() !== "" || entityType !== NONE || docType !== NONE || status !== NONE;

  return (
    <div className="space-y-6">
      {/* Заголовок */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-xl font-bold">
            <FolderOpen className="h-5 w-5" /> Документы
          </h1>
          <p className="mt-0.5 text-sm text-zinc-500">
            Единый реестр: RFQ, спецификации, договоры, акты, накладные. Файлы хранятся с версиями и контрольными суммами.
          </p>
        </div>
        {canUpload && (
          <Button onClick={() => setUploadOpen(true)} data-tour="documents-upload">
            <Upload className="mr-2 h-4 w-4" /> Загрузить документ
          </Button>
        )}
      </div>

      {/* Очередь ручной проверки (MASTER SPEC W5): причина + переобработка */}
      <ProvenanceSummaryCard refreshKey={provRefresh} />

      <DocumentsReviewQueue onLoadDoc={(id) => {
        setQ(id.slice(0, 8));
        window.setTimeout(() => {
          const el = document.querySelector("[data-doc-id]");
          el?.scrollIntoView({ behavior: "smooth", block: "center" });
        }, 600);
      }} />

      {/* W9 W2: предупреждение о seed-заглушках / нарушенной целостности в реестре */}
      {rows !== null && rows.some((r) => r.provenance?.provenance === "SYNTHETIC_DEMO"
        || r.provenance?.file_state === "FILE_CORRUPTED") && (
        <div role="alert" className="flex items-start gap-2 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2.5 text-xs text-amber-900">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
          <span>
            В реестре есть синтетические seed-заглушки (DEMO_PLACEHOLDER) и/или файлы с нарушенной целостностью.
            Такие документы помечены отдельными бейджами; их скачивание запрещено backend (409 DOCUMENT_FILE_CORRUPTED).
          </span>
        </div>
      )}

      {/* Плитки-счётчики */}
      {rows !== null && tiles.length > 0 && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
          {tiles.map((t) => (
            <button key={t.value} type="button"
                    onClick={() => setDocType(docType === t.value ? NONE : t.value)}
                    className={cn(
                      "rounded-xl border bg-white p-4 text-left transition-colors hover:border-zinc-300",
                      docType === t.value && "border-zinc-900 ring-1 ring-zinc-900"
                    )}>
              <div className="text-2xl font-bold">{t.count}</div>
              <div className="mt-0.5 text-xs text-zinc-500">{t.label}</div>
            </button>
          ))}
        </div>
      )}

      {/* Фильтры + R-06-048 тулбар: поиск/колонки; bulk-панель появляется при выборе */}
      <DataTableToolbar
        columns={DOC_TOOLBAR_COLUMNS}
        visible={columns}
        onToggleColumn={toggleColumn}
        searchValue={q}
        onSearchChange={(v) => { setQ(v); setPage(1); }}
        searchPlaceholder="Поиск по названию…"
        searchLabel="Поиск документов"
        selectedCount={selection.count}
        unitLabel="документов"
        bulkActions={bulkActions}
        bulkBusy={bulkBusy}
        onClearSelection={selection.clear}
      >
        <Select value={entityType} onValueChange={(v) => { setEntityType(v); setPage(1); }}>
          <SelectTrigger className="w-44" aria-label="Привязка"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value={NONE}>Все привязки</SelectItem>
            {ENTITY_TYPES.map((e) => <SelectItem key={e.value} value={e.value}>{e.label}</SelectItem>)}
          </SelectContent>
        </Select>
        <Select value={docType} onValueChange={(v) => { setDocType(v); setPage(1); }}>
          <SelectTrigger className="w-44" aria-label="Тип документа"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value={NONE}>Все типы</SelectItem>
            {DOC_TYPES.map((d) => <SelectItem key={d.value} value={d.value}>{d.label}</SelectItem>)}
          </SelectContent>
        </Select>
        <Select value={status} onValueChange={(v) => { setStatus(v); setPage(1); }}>
          <SelectTrigger className="w-40" aria-label="Статус"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value={NONE}>Любой статус</SelectItem>
            {STATUS_FILTERS.map((s) => <SelectItem key={s.value} value={s.value}>{s.label}</SelectItem>)}
          </SelectContent>
        </Select>
        {filtersActive && (
          <Button variant="ghost" size="sm" onClick={() => { setQ(""); setEntityType(NONE); setDocType(NONE); setStatus(NONE); setPage(1); }}>
            Сбросить
          </Button>
        )}
      </DataTableToolbar>

      {/* Таблица */}
      <Card>
        <CardContent className="p-0">
          {err && (
            <div className="p-6 text-sm text-red-600">{err}</div>
          )}
          {!err && rows === null && (
            <div className="flex items-center gap-2 p-8 text-sm text-zinc-400">
              <Loader2 className="h-4 w-4 animate-spin" /> Загрузка документов…
            </div>
          )}
          {!err && rows !== null && rows.length === 0 && (
            <div className="flex flex-col items-center gap-2 p-10 text-center">
              <Inbox className="h-8 w-8 text-zinc-300" />
              <p className="text-sm text-zinc-500">
                {filtersActive ? "Ничего не найдено — измените фильтры" : "Документов пока нет. Загрузите первый файл."}
              </p>
            </div>
          )}
          {!err && rows !== null && rows.length > 0 && (
            <>
              {/* R-06-045: таблица ≥640px; ниже — карточная компоновка (без горизонтального скролла на 390px) */}
              <div className="hidden max-h-[560px] overflow-y-auto sm:block">
                <table className="w-full text-sm">
                  <thead className="sticky top-0 bg-zinc-50 text-left text-xs uppercase tracking-wide text-zinc-400">
                    <tr>
                      <th className="w-10 px-4 py-2.5">
                        <SelectionHeaderCheckbox
                          checked={selection.allVisibleSelected}
                          indeterminate={selection.someVisibleSelected}
                          onToggle={selection.toggleAllVisible}
                          label="Выбрать все документы на странице"
                        />
                      </th>
                      {columns.has("name") && <th className="px-4 py-2.5 font-medium">Название</th>}
                      {columns.has("type") && <th className="px-4 py-2.5 font-medium">Тип</th>}
                      {columns.has("entity") && <th className="hidden px-4 py-2.5 font-medium md:table-cell">Привязка</th>}
                      {columns.has("source") && <th className="hidden px-4 py-2.5 font-medium sm:table-cell">Источник</th>}
                      {columns.has("status") && <th className="px-4 py-2.5 font-medium">Статус</th>}
                      {columns.has("provenance") && <th className="hidden px-4 py-2.5 font-medium xl:table-cell">Происхождение</th>}
                      {columns.has("created") && <th className="hidden px-4 py-2.5 font-medium lg:table-cell">Создан</th>}
                      <th className="px-4 py-2.5 text-right font-medium">Действия</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((r) => (
                      <tr key={r.id} className="border-t transition-colors hover:bg-zinc-50">
                        <td className="px-4 py-2.5">
                          <SelectionCellCheckbox
                            checked={selection.isSelected(r.id)}
                            onToggle={() => selection.toggle(r.id, !selection.isSelected(r.id))}
                            rowLabel={r.name}
                          />
                        </td>
                        {columns.has("name") && (
                          <td className="max-w-64 px-4 py-2.5">
                            <button type="button" className="flex max-w-full items-center gap-2 truncate text-left font-medium hover:underline"
                                    onClick={() => { setViewerDoc(r); replaceObjectHash("documents", r.id); }} title={r.name}>
                              <FileText className="h-4 w-4 shrink-0 text-zinc-400" />
                              <span className="truncate">{r.name}</span>
                            </button>
                          </td>
                        )}
                        {columns.has("type") && (
                          <td className="px-4 py-2.5">
                            <Badge variant="outline" className="text-[10px]">{docTypeLabel(r.document_type)}</Badge>
                          </td>
                        )}
                        {columns.has("entity") && (
                          <td className="hidden max-w-56 px-4 py-2.5 md:table-cell">
                            <span className="block truncate text-zinc-600" title={entityLabel(r)}>{entityLabel(r)}</span>
                          </td>
                        )}
                        {columns.has("source") && (
                          <td className="hidden px-4 py-2.5 sm:table-cell">
                            <span className="flex items-center gap-1 text-xs text-zinc-500">
                              {r.source === "EMAIL" && <Paperclip className="h-3 w-3" />}
                              {r.source ?? "UPLOAD"}
                            </span>
                          </td>
                        )}
                        {columns.has("status") && (
                          <td className="px-4 py-2.5">
                            <Badge variant="outline" className={cn(
                              "text-[10px]",
                              r.status === "READY" && "border-emerald-200 bg-emerald-50 text-emerald-700",
                              PROCESSING_STATUSES.includes(r.status) && "border-amber-200 bg-amber-50 text-amber-700",
                              r.status === "FAILED" && "border-red-200 bg-red-50 text-red-700",
                            )}>
                              {r.status === "READY" ? "Готов" : r.status === "FAILED" ? "Ошибка" : "Обработка"}
                            </Badge>
                          </td>
                        )}
                        {columns.has("provenance") && (
                          <td className="hidden px-4 py-2.5 xl:table-cell">
                            {/* W9 W1: две независимые оси (R2 §2) — происхождение × file_state */}
                            <ProvenanceBadge provenance={r.provenance?.provenance} fileState={r.provenance?.file_state} size="sm" />
                          </td>
                        )}
                        {columns.has("created") && (
                          <td className="hidden whitespace-nowrap px-4 py-2.5 text-xs text-zinc-400 lg:table-cell">
                            {fmtDateTime(r.created_at)}
                          </td>
                        )}
                        <td className="whitespace-nowrap px-4 py-2.5 text-right">
                          {canVerify && (
                            <Button variant="ghost" size="icon" className="h-7 w-7" title="Проверить файл (SHA-256 verify)"
                                    disabled={busyId === r.id} onClick={() => void verify(r)}>
                              {busyId === r.id ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <ShieldCheck className="h-3.5 w-3.5" />}
                            </Button>
                          )}
                          <Button variant="ghost" size="icon" className="h-7 w-7" title="История происхождения"
                                  onClick={() => setHistoryDoc(r)}>
                            <History className="h-3.5 w-3.5" />
                          </Button>
                          <Button variant="ghost" size="icon" className="h-7 w-7" title="Скачать"
                                  disabled={busyId === r.id} onClick={() => void download(r)}>
                            {busyId === r.id ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Download className="h-3.5 w-3.5" />}
                          </Button>
                          {canDelete && (
                            <Button variant="ghost" size="icon" className="h-7 w-7 text-red-500 hover:text-red-600" title="Удалить"
                                    disabled={busyId === r.id} onClick={() => void remove(r)}>
                              <Trash2 className="h-3.5 w-3.5" />
                            </Button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {/* R-06-045: карточки документов на мобильном (<640px); кнопки ≥44px (тач) */}
              <div className="space-y-2 p-3 sm:hidden">
                {rows.map((r) => (
                  <div key={r.id} className="rounded-lg border p-3">
                    <button type="button" className="flex w-full min-w-0 items-center gap-2 text-left"
                            onClick={() => { setViewerDoc(r); replaceObjectHash("documents", r.id); }}>
                      <FileText className="h-4 w-4 shrink-0 text-zinc-400" />
                      <span className="min-w-0 flex-1 truncate text-sm font-medium">{r.name}</span>
                    </button>
                    <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                      <Badge variant="outline" className="text-[10px]">{docTypeLabel(r.document_type)}</Badge>
                      <Badge variant="outline" className={cn(
                        "text-[10px]",
                        r.status === "READY" && "border-emerald-200 bg-emerald-50 text-emerald-700",
                        PROCESSING_STATUSES.includes(r.status) && "border-amber-200 bg-amber-50 text-amber-700",
                        r.status === "FAILED" && "border-red-200 bg-red-50 text-red-700",
                      )}>
                        {r.status === "READY" ? "Готов" : r.status === "FAILED" ? "Ошибка" : "Обработка"}
                      </Badge>
                      <span className="text-[11px] text-zinc-400">{fmtDateTime(r.created_at)}</span>
                    </div>
                    {r.entity_type && (
                      <div className="mt-1 truncate text-xs text-zinc-500" title={entityLabel(r)}>{entityLabel(r)}</div>
                    )}
                    <div className="mt-2 flex flex-wrap items-center gap-1.5">
                      <Button size="sm" variant="outline" className="min-h-11"
                              disabled={busyId === r.id} onClick={() => void download(r)}>
                        {busyId === r.id ? <Loader2 className="mr-1.5 h-4 w-4 animate-spin" /> : <Download className="mr-1.5 h-4 w-4" />}
                        Скачать
                      </Button>
                      {canVerify && (
                        <Button size="sm" variant="ghost" className="min-h-11" title="Проверить файл (SHA-256 verify)"
                                disabled={busyId === r.id} onClick={() => void verify(r)}>
                          <ShieldCheck className="h-4 w-4" />
                        </Button>
                      )}
                      <Button size="sm" variant="ghost" className="min-h-11" title="История происхождения"
                              onClick={() => setHistoryDoc(r)}>
                        <History className="h-4 w-4" />
                      </Button>
                      {canDelete && (
                        <Button size="sm" variant="ghost" className="min-h-11 text-red-500 hover:text-red-600" title="Удалить"
                                disabled={busyId === r.id} onClick={() => void remove(r)}>
                          <Trash2 className="h-4 w-4" />
                        </Button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </>
          )}
          {/* R-06-048: серверный пейджинг реестра (page/page_size) */}
          {!err && rows !== null && (
            <PaginationBar
              page={page}
              pageSize={pageSize}
              total={total}
              onPage={(p) => { setPage(p); selection.clear(); }}
              onPageSize={(s) => { setPageSize(s); setPage(1); selection.clear(); }}
            />
          )}
        </CardContent>
      </Card>

      {/* Диалог загрузки */}
      <UploadDialog open={uploadOpen} onOpenChange={setUploadOpen} onUploaded={() => { setUploadOpen(false); load(); }} />

      {/* Просмотрщик (canReview = document.upload: подтверждение/исправление классификации C-9);
          закрытие синхронно с URL (replaceObjectHash «documents» → plain view) */}
      <DocumentViewer
        document={viewerDoc}
        onClose={() => { setViewerDoc(null); replaceObjectHash("documents", null); load(); }}
        canReview={canUpload}
      />

      {/* W9: история происхождения документа */}
      <ProvenanceHistoryDialog doc={historyDoc} onClose={() => setHistoryDoc(null)} />
    </div>
  );
}

/* ---------- Загрузка с привязкой к сущности ---------- */

function UploadDialog({ open, onOpenChange, onUploaded }: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onUploaded: () => void;
}) {
  const { toast } = useToast();
  const [file, setFile] = useState<File | null>(null);
  const [docType, setDocType] = useState("OTHER");
  const [entityType, setEntityType] = useState(NONE);
  const [entityId, setEntityId] = useState(NONE);
  const [options, setOptions] = useState<EntityOption[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  // При выборе типа привязки — грузим список сущностей этого типа
  useEffect(() => {
    setEntityId(NONE);
    setOptions(null);
    if (entityType === NONE) return;
    const endpoints: Record<string, string> = {
      RFQ: "/rfqs?page_size=100",
      PROJECT: "/projects?page_size=100",
      CONTRACT: "/contracts?page_size=100",
      PO: "/purchase-orders?page_size=100",
      DELIVERY: "/deliveries?page_size=100",
    };
    apiList<{ id: string; number: string; name?: string | null; title?: string | null }>(endpoints[entityType])
      .then((r) => setOptions(r.rows.map((row) => ({
        id: row.id,
        label: [row.number, row.name || row.title].filter(Boolean).join(" · "),
      }))))
      .catch(() => setOptions([]));
  }, [entityType]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!file) { setErr("Выберите файл"); return; }
    setBusy(true);
    setErr(null);
    try {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("document_type", docType);
      if (entityType !== NONE && entityId !== NONE) {
        fd.append("entity_type", entityType);
        fd.append("entity_id", entityId);
      }
      await apiUpload("/documents/upload", fd);
      toast({ title: "Документ загружен", description: "Обработка запущена — статус обновится в реестре" });
      onUploaded();
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось загрузить документ");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!busy) onOpenChange(o); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Загрузить документ</DialogTitle>
          <DialogDescription>
            Файл сохраняется с версией и sha256; AI-pipeline распознаёт содержимое. Привязка к сущности — по желанию.
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <div className="space-y-1.5">
            <Label htmlFor="doc-file">Файл</Label>
            <Input id="doc-file" type="file" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          </div>
          <div className="space-y-1.5">
            <Label>Тип документа</Label>
            <Select value={docType} onValueChange={setDocType}>
              <SelectTrigger aria-label="Тип документа"><SelectValue /></SelectTrigger>
              <SelectContent>
                {DOC_TYPES.map((d) => <SelectItem key={d.value} value={d.value}>{d.label}</SelectItem>)}
              </SelectContent>
            </Select>
          </div>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label>Привязка (необязательно)</Label>
              <Select value={entityType} onValueChange={setEntityType}>
                <SelectTrigger aria-label="Тип сущности"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value={NONE}>Без привязки</SelectItem>
                  {ENTITY_TYPES.map((e) => <SelectItem key={e.value} value={e.value}>{e.label}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1.5">
              <Label>Объект</Label>
              <Select value={entityId} onValueChange={setEntityId} disabled={entityType === NONE}>
                <SelectTrigger aria-label="Объект">
                  <SelectValue placeholder={entityType === NONE ? "—" : options === null ? "Загрузка…" : "Выберите объект"} />
                </SelectTrigger>
                <SelectContent>
                  {options === null && <SelectItem value="__loading" disabled>Загрузка…</SelectItem>}
                  {options !== null && options.length === 0 && <SelectItem value="__empty" disabled>Нет объектов</SelectItem>}
                  {(options ?? []).map((o) => (
                    <SelectItem key={o.id} value={o.id}>{o.label}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </div>
          {err && <p className="text-sm text-red-600">{err}</p>}
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy}>
              {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Загрузить
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
