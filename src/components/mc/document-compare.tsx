"use client";

/**
 * Document Compare View (ТЗ 55 ч.2; roadmap §C-9 кр.2): A/B сравнение извлечённых
 * строк двух документов или двух версий одного документа.
 *
 * Backend: GET /documents/compare?left_document_id=&right_document_id=
 *          [&left_version_id=&right_version_id=]
 * Типизированное сравнение (артикул/наименование/количество/единица/цена);
 * отсутствующее значение показывается как отсутствие данных (MISSING),
 * а не как различие. Исходные документы сравнением не изменяются.
 */

import { useEffect, useMemo, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from "@/components/ui/select";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Separator } from "@/components/ui/separator";
import { api, apiList } from "@/lib/mc-api";
import { cn } from "@/lib/utils";
import { AlertTriangle, ArrowLeftRight, Loader2, Minus, Search, Slash } from "lucide-react";

interface CompareDocMeta {
  document_id: string;
  document_name: string;
  document_type: string | null;
  status: string | null;
  entity_type: string | null;
  entity_id: string | null;
  version: { id: string; version_number: number; file_name: string | null; sha256: string | null;
             page_count: number | null; ocr_status: string | null; extraction_status: string | null } | null;
  rows_count: number;
}

interface FieldComparison {
  field: string;
  left: string | number | null;
  right: string | number | null;
  status: "EQUAL" | "DIFFERENCE" | "MISSING_ON_LEFT" | "MISSING_ON_RIGHT" | "NOT_AVAILABLE";
}

interface CompareRow {
  match_basis: string | null;
  left_row: (Record<string, unknown> & { document_name?: string }) | null;
  right_row: (Record<string, unknown> & { document_name?: string }) | null;
  comparison: FieldComparison[];
}

interface CompareResult {
  left: CompareDocMeta;
  right: CompareDocMeta;
  pairs: CompareRow[];
  summary: {
    pairs: number; differences: number; equal: number; missing_on_left: number;
    missing_on_right: number; not_available: number; unmatched_left_rows: number;
    unmatched_right_rows: number; left_rows: number; right_rows: number;
  };
  limitations: { no_rows_left: boolean; no_rows_right: boolean; message: string | null };
}

const FIELD_LABELS: Record<string, string> = {
  article: "Артикул", name: "Наименование", quantity: "Количество",
  unit: "Ед. изм.", unit_price: "Цена",
};

const BASIS_LABELS: Record<string, string> = {
  ARTICLE_MATCH: "по артикулу", NAME_MATCH: "по наименованию",
  ROW_POSITION: "по позиции строки (A/B)", // ТЗ 55: построчное сравнение, не связывание
};

/** Список кандидатов на сравнение: все документы организации, кроме текущего. */
interface DocOption { id: string; name: string; document_type: string | null; status: string | null }

function fmtValue(v: string | number | null): string {
  if (v === null || v === undefined || v === "") return "—";
  return String(v);
}

function statusCellClass(status: FieldComparison["status"]): string {
  switch (status) {
    case "DIFFERENCE": return "bg-red-50 text-red-700 font-medium";
    case "MISSING_ON_LEFT":
    case "MISSING_ON_RIGHT": return "bg-amber-50 text-amber-700";
    case "NOT_AVAILABLE": return "text-zinc-300";
    default: return "";
  }
}

/** Бейдж статуса поля — DIFFERENCE выделяется явно (ТЗ 55). */
function FieldStatusBadge({ status }: { status: FieldComparison["status"] }) {
  if (status === "EQUAL") return null;
  const map: Partial<Record<FieldComparison["status"], { label: string; cls: string }>> = {
    DIFFERENCE: { label: "РАЗЛИЧИЕ", cls: "bg-red-100 text-red-800 border-red-300" },
    MISSING_ON_LEFT: { label: "нет данных слева", cls: "bg-amber-100 text-amber-800 border-amber-300" },
    MISSING_ON_RIGHT: { label: "нет данных справа", cls: "bg-amber-100 text-amber-800 border-amber-300" },
    NOT_AVAILABLE: { label: "нет данных", cls: "border-zinc-200 text-zinc-400" },
  };
  const { label, cls } = map[status] ?? { label: status, cls: "border-zinc-200 text-zinc-400" };
  return <Badge variant="outline" className={cn("text-[10px]", cls)}>{label}</Badge>;
}

export function DocumentCompareDialog({ document, open, onOpenChange }: {
  document: { id: string; name: string } | null;
  open: boolean;
  onOpenChange: (o: boolean) => void;
}) {
  const [options, setOptions] = useState<DocOption[] | null>(null);
  const [filter, setFilter] = useState("");
  const [rightDocId, setRightDocId] = useState<string>("");
  const [leftVersions, setLeftVersions] = useState<{ id: string; version_number: number }[] | null>(null);
  const [rightVersions, setRightVersions] = useState<{ id: string; version_number: number }[] | null>(null);
  const [leftVersionId, setLeftVersionId] = useState<string>("__current");
  const [rightVersionId, setRightVersionId] = useState<string>("__current");
  const [result, setResult] = useState<CompareResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const leftDocId = document?.id ?? null;

  useEffect(() => {
    if (!open) return;
    setResult(null);
    setErr(null);
    setRightDocId("");
    setLeftVersionId("__current");
    setRightVersionId("__current");
    setLeftVersions(null);
    setRightVersions(null);
    apiList<DocOption & { entity_type?: string | null }>("/documents?page_size=100")
      .then((r) => setOptions(r.rows))
      .catch(() => setOptions([]));
  }, [open]);

  // версии выбранного правого документа
  useEffect(() => {
    if (!rightDocId) { setRightVersions(null); return; }
    api<{ id: string; version_number: number }[]>(`/documents/${rightDocId}/versions`)
      .then((v) => setRightVersions(v))
      .catch(() => setRightVersions([]));
  }, [rightDocId]);

  // версии левого документа (сравнение версий одного документа)
  useEffect(() => {
    if (!leftDocId) { setLeftVersions(null); return; }
    api<{ id: string; version_number: number }[]>(`/documents/${leftDocId}/versions`)
      .then((v) => setLeftVersions(v))
      .catch(() => setLeftVersions([]));
  }, [leftDocId]);

  const filteredOptions = useMemo(() => {
    const f = filter.trim().toLowerCase();
    return (options ?? []).filter((o) => o.id !== leftDocId
      && (!f || o.name.toLowerCase().includes(f)));
  }, [options, filter, leftDocId]);

  async function runCompare() {
    if (!leftDocId || !rightDocId) return;
    setBusy(true);
    setErr(null);
    try {
      const params = new URLSearchParams({ left_document_id: leftDocId, right_document_id: rightDocId });
      if (leftVersionId !== "__current") params.set("left_version_id", leftVersionId);
      if (rightVersionId !== "__current") params.set("right_version_id", rightVersionId);
      const r = await api<CompareResult>(`/documents/compare?${params.toString()}`);
      setResult(r);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Не удалось выполнить сравнение");
    } finally {
      setBusy(false);
    }
  }

  const sideMeta = (side: "left" | "right"): CompareDocMeta | null => result?.[side] ?? null;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[90vh] flex-col overflow-hidden sm:max-w-5xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2 text-left">
            <ArrowLeftRight className="h-4 w-4" /> Сравнение документов
          </DialogTitle>
          <DialogDescription className="text-left">
            Типизированное сравнение извлечённых строк: артикул, наименование, количество, единица, цена.
            Отсутствующие значения показываются как «нет данных», а не как различие. Сравнение не изменяет документы.
          </DialogDescription>
        </DialogHeader>

        {/* Выбор стороны B */}
        <div className="grid grid-cols-1 gap-3 rounded-lg border border-zinc-200 p-3 sm:grid-cols-2">
          <div className="space-y-1.5">
            <Label>Документ A (исходный)</Label>
            <Input value={document?.name ?? ""} disabled aria-label="Документ A" />
          </div>
          <div className="space-y-1.5">
            <Label>Документ B</Label>
            <Select value={rightDocId || undefined} onValueChange={setRightDocId}>
              <SelectTrigger aria-label="Документ B"><SelectValue placeholder="Выберите документ…" /></SelectTrigger>
              <SelectContent className="max-h-72">
                <div className="flex items-center gap-1 px-2 pb-1.5">
                  <Search className="h-3.5 w-3.5 text-zinc-400" />
                  <Input value={filter} onChange={(e) => setFilter(e.target.value)}
                         placeholder="Поиск…" className="h-7 text-xs" aria-label="Поиск документа B" />
                </div>
                {options === null && <div className="px-2 py-1.5 text-xs text-zinc-400">Загрузка…</div>}
                {options !== null && filteredOptions.length === 0 && (
                  <div className="px-2 py-1.5 text-xs text-zinc-400">Ничего не найдено</div>
                )}
                {filteredOptions.map((o) => (
                  <SelectItem key={o.id} value={o.id}>
                    <span className="max-w-72 truncate block" title={o.name}>{o.name}</span>
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1.5">
            <Label>Версия A</Label>
            <Select value={leftVersionId} onValueChange={setLeftVersionId}>
              <SelectTrigger aria-label="Версия A"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="__current">Текущая</SelectItem>
                {(leftVersions ?? []).map((v) => (
                  <SelectItem key={v.id} value={v.id}>v{v.version_number}</SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1.5">
            <Label>Версия B</Label>
            <Select value={rightVersionId} onValueChange={setRightVersionId} disabled={!rightDocId}>
              <SelectTrigger aria-label="Версия B"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="__current">Текущая</SelectItem>
                {(rightVersions ?? []).map((v) => (
                  <SelectItem key={v.id} value={v.id}>v{v.version_number}</SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          {err && (
            <div className="flex items-start gap-2 rounded-lg border border-red-200 bg-red-50 p-2 text-sm text-red-700 sm:col-span-2">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" /> {err}
            </div>
          )}
          <div className="sm:col-span-2">
            <Button onClick={runCompare} disabled={!rightDocId || busy} aria-label="Сравнить документы">
              {busy ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <ArrowLeftRight className="mr-2 h-4 w-4" />}
              Сравнить
            </Button>
          </div>
        </div>

        {/* Результат */}
        {result && (
          <ScrollArea className="min-h-0 flex-1 pr-2">
            <div className="space-y-4">
              {/* Стороны */}
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                {(["left", "right"] as const).map((side) => {
                  const m = sideMeta(side);
                  if (!m) return null;
                  return (
                    <div key={side} className="rounded-lg border border-zinc-200 p-3 text-sm">
                      <p className="truncate font-medium" title={m.document_name}>{m.document_name}</p>
                      <p className="mt-1 text-xs text-zinc-500">
                        {m.version ? <>Версия {m.version.version_number} · sha256: {m.version.sha256 ? m.version.sha256.slice(0, 12) + "…" : "—"}</> : "Версия не найдена"}
                      </p>
                      <p className="text-xs text-zinc-500">Извлечённых строк: {m.rows_count}</p>
                      {m.version && m.version.extraction_status === "EMPTY" && (
                        <p className="mt-1 text-xs text-amber-700">Текстовый слой отсутствует (скан без OCR — OCR вне пилота)</p>
                      )}
                    </div>
                  );
                })}
              </div>

              {/* Честное ограничение */}
              {result.limitations.message && (
                <div className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-800">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" /> {result.limitations.message}
                </div>
              )}

              {/* Сводка */}
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <Badge variant="outline" className="border-red-200 bg-red-50 text-red-700">
                  Различий: {result.summary.differences}
                </Badge>
                <Badge variant="outline" className="border-emerald-200 bg-emerald-50 text-emerald-700">
                  Совпадений: {result.summary.equal}
                </Badge>
                <Badge variant="outline" className="border-amber-200 bg-amber-50 text-amber-700">
                  Нет данных: {result.summary.missing_on_left + result.summary.missing_on_right + result.summary.not_available}
                </Badge>
                {(result.summary.unmatched_left_rows > 0 || result.summary.unmatched_right_rows > 0) && (
                  <Badge variant="outline">Без пары: {result.summary.unmatched_left_rows + result.summary.unmatched_right_rows}</Badge>
                )}
              </div>

              <Separator />

              {/* Таблица сравнения */}
              {result.pairs.length === 0 ? (
                <p className="rounded-lg border border-dashed p-6 text-center text-sm text-zinc-400">
                  Нет извлечённых строк для сравнения
                </p>
              ) : (
                <div className="space-y-3">
                  {result.pairs.map((pair, i) => (
                    <div key={i} className="rounded-lg border border-zinc-200 p-3">
                      <div className="mb-2 flex flex-wrap items-center gap-2 text-xs text-zinc-500">
                        {pair.match_basis ? (
                          <Badge variant="outline" className="text-[10px]">
                            {BASIS_LABELS[pair.match_basis] ?? pair.match_basis}
                          </Badge>
                        ) : (
                          <Badge variant="outline" className="text-[10px] text-zinc-400">
                            <Slash className="mr-1 h-3 w-3" /> без пары
                          </Badge>
                        )}
                        {pair.left_row && pair.right_row && (
                          <>
                            <span>A: стр. {fmtValue((pair.left_row.page_number as string | number | null) ?? null)}{pair.left_row.sheet ? ` · ${pair.left_row.sheet}` : ""}</span>
                            <span>B: стр. {fmtValue((pair.right_row.page_number as string | number | null) ?? null)}{pair.right_row.sheet ? ` · ${pair.right_row.sheet}` : ""}</span>
                          </>
                        )}
                      </div>
                      <div className="space-y-1">
                        {pair.comparison.map((c) => (
                          <div key={c.field} className={cn(
                            "grid grid-cols-[1fr_auto_1fr] items-center gap-2 rounded px-2 py-1 text-sm",
                            statusCellClass(c.status)
                          )}>
                            <span className="min-w-0 truncate" title={fmtValue(c.left as string | number | null)}>{fmtValue(c.left as string | number | null)}</span>
                            <span className="flex items-center gap-1 text-[10px] uppercase tracking-wide text-zinc-400">
                              <Minus className="h-3 w-3" />
                              {FIELD_LABELS[c.field] ?? c.field}
                            </span>
                            <span className="min-w-0 truncate text-right" title={fmtValue(c.right as string | number | null)}>{fmtValue(c.right as string | number | null)}</span>
                          </div>
                        ))}
                      </div>
                      {pair.comparison.some((c) => c.status === "DIFFERENCE") && (
                        <div className="mt-2">
                          <FieldStatusBadge status="DIFFERENCE" />
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          </ScrollArea>
        )}

        {!result && (
          <p className="flex items-center gap-2 pb-2 text-xs text-zinc-400">
            <Loader2 className={cn("h-3.5 w-3.5", busy && "animate-spin")} />
            Выберите документ B и нажмите «Сравнить». Пример: ABC-100 vs ABC-200, IP65 vs IP54.
          </p>
        )}
      </DialogContent>
    </Dialog>
  );
}
