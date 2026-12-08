"use client";

/**
 * Document Viewer (ТЗ 54 ч.2; roadmap §C-9): версии документа, извлечённые данные
 * (evidence), извлечённые строки, классификация с уверенностью и происхождением,
 * подтверждение/исправление (ТЗ 56, REQ-A040) и вход в Compare View (ТЗ 55).
 */

import { useEffect, useRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from "@/components/ui/select";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Separator } from "@/components/ui/separator";
import { Textarea } from "@/components/ui/textarea";
import { ApiError, api, apiUpload, apiUrl } from "@/lib/mc-api";
import { fmtDateTime, statusLabel } from "@/lib/mc-format";
import { useToast } from "@/hooks/use-toast";
import { cn } from "@/lib/utils";
import {
  AlertTriangle, ArrowLeftRight, CheckCircle2, Download, Edit3, FileText, Loader2,
  Quote, Sparkles, Tag, Upload,
} from "lucide-react";
import { toneBadge } from "./views/dashboard";
import { DocumentCompareDialog } from "./document-compare";
import { CopyLinkButton } from "@/components/mc/copy-link-button";
import {
  ProvenanceBadge, DemoPlaceholderWarning,
  type ProvenanceValue, type FileStateValue,
} from "./provenance-badge";

/** Статусы pipeline обработки (ТЗ 5.27) — документ ещё не готов. */
const PIPELINE_STATUSES = ["UPLOADED", "PROCESSING", "OCR", "EXTRACTING", "VALIDATING", "MATCHING", "INDEXING"];

export interface DocumentRow {
  id: string;
  name: string;
  document_type: string;
  status: string;
  current_version_id: string | null;
  created_at: string | null;
  classification?: Record<string, unknown> | null;
  entity_type?: string | null;
  entity_id?: string | null;
}

interface DocumentVersionRow {
  id: string;
  version_number: number;
  file_name: string | null;
  file_size: number | null;
  sha256: string | null;
  page_count: number | null;
  ocr_status: string | null;
  created_at: string | null;
  // W9 W1 (additive, R2 §2): provenance-поля версии
  provenance?: ProvenanceValue | null;
  file_state?: FileStateValue | null;
  verified_at?: string | null;
  verified_sha256?: string | null;
  verified_source?: string | null;
  provenance_basis?: Record<string, unknown> | null;
}

interface EvidenceRow {
  id: string;
  page_number: number | null;
  quoted_text: string | null;
  source_type: string | null;
  entity_type: string | null;
}

/** Страница документа (DocumentPage): текст приходит из GET /documents/{id}/pages. */
interface DocumentPageRow {
  page_number: number;
  text: string;
}

interface ProcessingStatus {
  status: string;
  classification: Record<string, unknown> | null;
  review_required: boolean | null;
  job: { id: string; status: string; progress: number | null; stage: string | null } | null;
}

/** Классификация документа (doc.classification JSON, C-9 schema v2). */
interface ClassificationInfo {
  type?: string;
  confidence?: number;
  probabilities?: Record<string, number>;
  review_required?: boolean;
  origin?: string;
  basis?: { keywords_matched?: string[]; schema_version?: number; preserved_from_review?: boolean };
  entity_candidates?: { entity_type: string; entity_id: string; number: string; origin: string }[];
  confirmed?: { action: string; by: string; at: string; note?: string | null; previous_type?: string } | null;
}

/** Извлечённая строка (document_extracted_rows, C-9). */
interface ExtractedRow {
  id: string;
  row_index: number;
  sheet: string | null;
  page_number: number | null;
  article: string | null;
  name: string;
  quantity: number | null;
  unit: string | null;
  unit_price: number | null;
  origin: string;
}

const CLASSIFICATION_TYPES = [
  { value: "SPECIFICATION", label: "Спецификация" },
  { value: "COMMERCIAL_OFFER", label: "Коммерческое предложение" },
  { value: "CONTRACT", label: "Договор" },
  { value: "INVOICE", label: "Счёт" },
  { value: "WAYBILL", label: "Накладная" },
  { value: "RFQ", label: "Запрос (RFQ)" },
  { value: "RFQ_LETTER", label: "Письмо RFQ" },
  { value: "QUOTE", label: "КП" },
  { value: "ACT", label: "Акт" },
  { value: "TECHNICAL_TASK", label: "Техническое задание" },
  { value: "AS_BUILT", label: "As-built" },
  { value: "OTHER", label: "Прочее" },
];

const ORIGIN_LABELS: Record<string, string> = {
  RULES: "правила",
  LLM: "LLM-провайдер",
};

function fmtConfidence(c: number | undefined | null): string {
  if (c === null || c === undefined) return "—";
  return `${Math.round(c * 100)}%`;
}

function fmtPrice(v: number | null | undefined): string {
  if (v === null || v === undefined) return "—";
  return v.toLocaleString("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function fmtQty(v: number | null | undefined): string {
  if (v === null || v === undefined) return "—";
  return v.toLocaleString("ru-RU");
}

const SOURCE_TYPE_LABELS: Record<string, string> = {
  DIRECT: "Прямая цитата", DERIVED: "Получено расчётом", INFERRED: "Вывод AI", HYPOTHESIS: "Гипотеза",
};

function fmtSize(bytes: number | null | undefined): string {
  if (bytes == null) return "—";
  if (bytes < 1024) return `${bytes} Б`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} КБ`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} МБ`;
}

/** Карточка извлечённой строки — типизированные позиции (C-9). */
function ExtractedRowCard({ row }: { row: ExtractedRow }) {
  return (
    <div className="rounded-lg border border-zinc-200 p-2.5 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        {row.article && <Badge variant="outline" className="font-mono text-[10px]">{row.article}</Badge>}
        <span className="min-w-0 flex-1 truncate font-medium" title={row.name}>{row.name}</span>
        <span className="whitespace-nowrap text-zinc-600">{fmtQty(row.quantity)} {row.unit ?? ""}</span>
        {row.unit_price !== null && row.unit_price !== undefined && (
          <span className="whitespace-nowrap text-zinc-600">{fmtPrice(row.unit_price)} ₽</span>
        )}
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-2 text-[10px] text-zinc-400">
        {row.page_number !== null && row.page_number !== undefined && <span>источник: стр. {row.page_number}</span>}
        {row.sheet && <span>лист: {row.sheet}</span>}
        <span>происхождение: {row.origin === "TEXT_LETTER" ? "текст письма" : "таблица"}</span>
      </div>
    </div>
  );
}

/** Блок классификации: тип, уверенность, происхождение, основание, кандидаты, подтверждение (C-9). */
function ClassificationBlock({ cls, docStatus, canReview, onConfirm, onCorrect, busy }: {
  cls: ClassificationInfo;
  docStatus: string;
  canReview: boolean;
  onConfirm: () => void;
  onCorrect: () => void;
  busy: boolean;
}) {
  const confirmed = cls.confirmed ?? null;
  const candidates = cls.entity_candidates ?? [];
  return (
    <section>
      <h3 className="mb-2 flex items-center gap-2 text-sm font-semibold">
        <Sparkles className="h-3.5 w-3.5 text-zinc-400" /> Классификация
      </h3>
      <div className="space-y-2 rounded-lg border border-zinc-200 p-3">
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <Tag className="h-3.5 w-3.5 text-zinc-400" />
          <span className="font-medium">{cls.type ?? "—"}</span>
          <Badge variant="outline" className="text-[10px]">уверенность: {fmtConfidence(cls.confidence)}</Badge>
          <Badge variant="outline" className="text-[10px]">
            источник: {ORIGIN_LABELS[cls.origin ?? ""] ?? cls.origin ?? "—"}
          </Badge>
          {confirmed && (
            <Badge className="bg-emerald-600 text-[10px] text-white hover:bg-emerald-600">
              {confirmed.action === "CONFIRMED" ? "Подтверждено человеком" : "Исправлено человеком"}
            </Badge>
          )}
          {!confirmed && cls.review_required && (
            <Badge variant="outline" className="border-amber-300 bg-amber-50 text-[10px] text-amber-800">
              Требуется проверка оператором
            </Badge>
          )}
        </div>
        {/* Основание результата (происхождение правила) — ТЗ 54: AI-аннотации */}
        {cls.basis && (
          <p className="text-xs text-zinc-500">
            {cls.basis.preserved_from_review
              ? "Основание сохранено из ручного исправления — автоматика не переписывает подтверждённое"
              : (cls.basis.keywords_matched && cls.basis.keywords_matched.length > 0
                ? `Правило: найденные маркеры — ${cls.basis.keywords_matched.join(", ")}`
                : "Правило: явных маркеров не найдено — низкая уверенность, нужна проверка")}
          </p>
        )}
        {candidates.length > 0 && (
          <div className="text-xs text-zinc-500">
            <p className="mb-1">Предполагаемая связь с сущностью (правило по номерам в тексте — не привязка):</p>
            <div className="flex flex-wrap gap-1.5">
              {candidates.map((c, i) => (
                <Badge key={i} variant="outline" className="text-[10px]" title={`entity_id: ${c.entity_id}`}>
                  {c.entity_type} · {c.number}
                </Badge>
              ))}
            </div>
          </div>
        )}
        {confirmed && (
          <p className="text-xs text-zinc-400">
            {confirmed.action === "CORRECTED" && confirmed.previous_type
              ? `Исправлено с «${confirmed.previous_type}» · ` : ""}
            {confirmed.at ? new Date(confirmed.at).toLocaleString("ru-RU") : ""}
            {confirmed.note ? ` · основание: ${confirmed.note}` : ""}
          </p>
        )}
        {canReview && !confirmed && docStatus !== "FAILED" && (
          <div className="flex flex-wrap gap-2 pt-1">
            <Button size="sm" variant="outline" onClick={onConfirm} disabled={busy}
                    aria-label="Подтвердить классификацию">
              {busy ? <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" /> : <CheckCircle2 className="mr-1.5 h-3.5 w-3.5" />}
              Подтвердить
            </Button>
            <Button size="sm" variant="ghost" onClick={onCorrect} disabled={busy}
                    aria-label="Исправить классификацию">
              <Edit3 className="mr-1.5 h-3.5 w-3.5" /> Исправить
            </Button>
          </div>
        )}
      </div>
    </section>
  );
}

/** Карточка страницы: «Страница N» + распознанный текст (свёрнут до 3 строк, раскрывается по кнопке). */
function PageCard({ page }: { page: DocumentPageRow }) {
  const [expanded, setExpanded] = useState(false);
  const hasText = Boolean(page.text && page.text.trim());
  return (
    <div className="rounded-lg border border-zinc-200 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-sm font-medium">
          <FileText className="h-3.5 w-3.5 text-zinc-400" />
          Страница {page.page_number}
        </div>
        {hasText && (
          <Button size="sm" variant="ghost" className="h-7 px-2 text-xs" onClick={() => setExpanded((v) => !v)}
                  aria-expanded={expanded}
                  aria-label={`${expanded ? "Свернуть" : "Показать полностью"} текст страницы ${page.page_number}`}>
            {expanded ? "Свернуть" : "Показать полностью"}
          </Button>
        )}
      </div>
      {hasText ? (
        <p className={cn("mt-2 whitespace-pre-wrap text-sm text-zinc-700", !expanded && "line-clamp-3")}>
          {page.text}
        </p>
      ) : (
        <p className="mt-2 text-xs text-zinc-400">Текст не распознан</p>
      )}
    </div>
  );
}

export function DocumentViewer({ document, onClose, canReview = false }: {
  document: DocumentRow | null;
  onClose: () => void;
  /** Право document.upload — подтверждение/исправление классификации (C-9, REQ-A040). */
  canReview?: boolean;
}) {
  const { toast } = useToast();
  const [versions, setVersions] = useState<DocumentVersionRow[] | null>(null);
  const [evidence, setEvidence] = useState<EvidenceRow[] | null>(null);
  const [pages, setPages] = useState<DocumentPageRow[] | null>(null);
  const [pagesErr, setPagesErr] = useState<string | null>(null);
  const [processing, setProcessing] = useState<ProcessingStatus | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [downloading, setDownloading] = useState(false);
  // C-9: извлечённые строки + подтверждение/исправление + Compare
  const [extractedRows, setExtractedRows] = useState<ExtractedRow[] | null>(null);
  const [extractionStatus, setExtractionStatus] = useState<string | null>(null);
  const [reviewBusy, setReviewBusy] = useState(false);
  const [correctOpen, setCorrectOpen] = useState(false);
  const [correctedType, setCorrectedType] = useState("");
  const [correctNote, setCorrectNote] = useState("");
  const [correctErr, setCorrectErr] = useState<string | null>(null);
  const [compareOpen, setCompareOpen] = useState(false);
  // C-9-R1: загрузка новой версии существующего документа (право document.upload)
  const [versionBusy, setVersionBusy] = useState(false);
  const versionInputRef = useRef<HTMLInputElement | null>(null);

  const open = Boolean(document);
  const docId = document?.id ?? null;
  const isProcessing = Boolean(document && PIPELINE_STATUSES.includes(document.status));
  const classification: ClassificationInfo | null = (() => {
    const raw = processing?.classification ?? document?.classification;
    return raw && typeof raw === "object" ? (raw as ClassificationInfo) : null;
  })();

  // Версии + evidence + страницы + извлечённые строки (лениво при открытии вьюера)
  useEffect(() => {
    if (!docId) {
      setVersions(null);
      setEvidence(null);
      setPages(null);
      setPagesErr(null);
      setProcessing(null);
      setErr(null);
      setExtractedRows(null);
      setExtractionStatus(null);
      return;
    }
    let alive = true;
    setErr(null);
    api<DocumentVersionRow[]>(`/documents/${docId}/versions`)
      .then((v) => { if (alive) setVersions(v); })
      .catch((e) => { if (alive) setErr(e instanceof Error ? e.message : "Ошибка загрузки версий"); });
    api<EvidenceRow[]>(`/documents/${docId}/evidence`)
      .then((v) => { if (alive) setEvidence(v); })
      .catch(() => { if (alive) setEvidence([]); });
    api<DocumentPageRow[]>(`/documents/${docId}/pages`)
      .then((v) => { if (alive) setPages(v); })
      .catch((e) => { if (alive) setPagesErr(e instanceof Error ? e.message : "Не удалось загрузить страницы"); });
    api<{ version: { extraction_status: string | null } | null; rows: ExtractedRow[] }>(`/documents/${docId}/extracted-rows`)
      .then((r) => {
        if (!alive) return;
        setExtractedRows(r.rows);
        setExtractionStatus(r.version?.extraction_status ?? null);
      })
      .catch(() => { if (alive) { setExtractedRows([]); setExtractionStatus(null); } });
    return () => { alive = false; };
  }, [docId]);

  // Поллинг processing-status, пока документ в pipeline (ТЗ 5.28)
  useEffect(() => {
    if (!docId || !isProcessing) {
      setProcessing(null);
      return;
    }
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const poll = async () => {
      try {
        const st = await api<ProcessingStatus>(`/documents/${docId}/processing-status`);
        if (!alive) return;
        setProcessing(st);
        if (PIPELINE_STATUSES.includes(st.status)) timer = setTimeout(poll, 3000);
      } catch { /* ignore — попробуем на следующем тике */ }
    };
    void poll();
    return () => {
      alive = false;
      if (timer) clearTimeout(timer);
    };
  }, [docId, isProcessing]);

  async function download() {
    if (!docId) return;
    setDownloading(true);
    setErr(null);
    try {
      // GET /documents/{id}/download возвращает подписанный URL с TTL (ТЗ 8.47, 13.25)
      const data = await api<{ url: string; expires_in: number; file_name: string | null }>(`/documents/${docId}/download`);
      // подписанная ссылка относительная (/api/v1/...) — переписываем через прокси /api/mc
      const url = data.url.startsWith("/api/v1") ? apiUrl(data.url) : data.url;
      window.open(url, "_blank", "noopener");
    } catch (e) {
      // W9 W2: ошибки выдачи НЕ маскируются под успех — показываем код контракта (R2 §2.2)
      const code = e instanceof ApiError ? e.code : null;
      const messages: Record<string, string> = {
        DOCUMENT_FILE_CORRUPTED: "409 DOCUMENT_FILE_CORRUPTED: синтетическая seed-заглушка или нарушенная целостность — файл не выдаётся.",
        DOCUMENT_PROVENANCE_UNKNOWN: "403 DOCUMENT_PROVENANCE_UNKNOWN: происхождение файла не доказано — выдача запрещена.",
        DOCUMENT_FILE_MISSING: "404 DOCUMENT_FILE_MISSING: физический файл отсутствует в хранилище.",
        WRITE_LOCKDOWN_ACTIVE: "403 WRITE_LOCKDOWN_ACTIVE: контур в режиме write-lockdown — выдача файлов отключена.",
        FILE_LINK_EXPIRED: "410 FILE_LINK_EXPIRED: подписанная ссылка истекла — обновите страницу и повторите.",
      };
      setErr((code && messages[code]) ?? (e instanceof Error ? e.message : "Не удалось получить ссылку на файл"));
    } finally {
      setDownloading(false);
    }
  }

  /** Подтверждение классификации (C-9, REQ-A040): POST /documents/{id}/classification/review. */
  async function confirmClassification() {
    if (!docId) return;
    setReviewBusy(true);
    try {
      await api(`/documents/${docId}/classification/review`, {
        method: "POST",
        body: JSON.stringify({ action: "CONFIRM" }),
      });
      toast({ title: "Классификация подтверждена" });
      setProcessing(null);
      onCloseSoftReload();
    } catch (e) {
      toast({ title: "Не удалось подтвердить", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally {
      setReviewBusy(false);
    }
  }

  /** Исправление классификации (C-9, ТЗ 56): CORRECT с обязательным основанием. */
  async function correctClassification() {
    if (!docId) return;
    setCorrectErr(null);
    if (!correctedType) { setCorrectErr("Выберите правильный тип документа"); return; }
    if (!correctNote.trim()) { setCorrectErr("Укажите основание исправления"); return; }
    setReviewBusy(true);
    try {
      await api(`/documents/${docId}/classification/review`, {
        method: "POST",
        body: JSON.stringify({ action: "CORRECT", corrected_type: correctedType, note: correctNote.trim() }),
      });
      toast({ title: "Классификация исправлена", description: "Подтверждение и источник записаны" });
      setCorrectOpen(false);
      setCorrectNote("");
      setProcessing(null);
      onCloseSoftReload();
    } catch (e) {
      setCorrectErr(e instanceof Error ? e.message : "Не удалось исправить");
    } finally {
      setReviewBusy(false);
    }
  }

  /** C-9-R1 (REQ-008): загрузка новой версии существующего документа.
   * POST /documents/{id}/versions (multipart): immutable версия MAX+1,
   * pipeline запускается по новой версии; предыдущие версии и оригинал
   * не изменяются.
   *
   * REBUILD W2-12D Этап A (идемпотентность, RECREATED): НОВЫЙ
   * Idempotency-Key создаётся ОДИН раз на намеренную загрузку (одна логическая
   * операция пользователя); повторные сетевые попытки выполняются с ТЕМ ЖЕ
   * ключом внутри apiUpload (новый ключ на каждую HTTP-попытку не создаётся).
   * Конфликт ключа (тот же ключ с другим содержимым) и неопределённый исход
   * обрабатываются явно. Legacy-гарантии повтора без ключа не заявляются.
   * Polling статусов READY/FAILED/SKIPPED сохранён. */
  async function uploadNewVersion(file: File) {
    if (!docId || versionBusy) return;
    setVersionBusy(true);
    const idempotencyKey = crypto.randomUUID();
    try {
      const fd = new FormData();
      fd.append("file", file);
      const created = await apiUpload<{ version?: { version_number?: number } }>(
        `/documents/${docId}/versions`, fd, { idempotencyKey });
      const vNumber = created?.version?.version_number;
      toast({ title: "Версия загружена", description: `Версия v${vNumber ?? "?"} поставлена в обработку — статусы обновятся автоматически` });
      // Перезагружаем список версий, пока новая версия обрабатывается (OCR/извлечение)
      const started = Date.now();
      while (docId && Date.now() - started < 90_000) {
        await new Promise((r) => setTimeout(r, 2000));
        try {
          const vs = await api<DocumentVersionRow[]>(`/documents/${docId}/versions`);
          setVersions(vs);
          const target = vs.find((v) => v.version_number === vNumber);
          if (!target || ["READY", "FAILED", "SKIPPED"].includes(target.ocr_status ?? "")) break;
        } catch { break; }
      }
      onCloseSoftReload();
    } catch (e) {
      const code = e instanceof ApiError ? e.code : "";
      if (code === "IDEMPOTENCY_KEY_CONFLICT") {
        // тот же ключ уже использован с другим содержимым — повтор с этим ключом
        // намеренно не выполняется: операция не подписана новым файлом
        toast({
          title: "Конфликт ключа Idempotency-Key",
          description: "Этот ключ уже использован для документа с другим содержимым. Закройте диалог и загрузите файл заново — будет создан новый ключ.",
          variant: "destructive",
        });
      } else if (code === "VERSION_OUTCOME_INDETERMINATE") {
        // неопределённый исход COMMIT (Этап B): файл мог сохраниться — повтор
        // с тем же ключом безопасен (сервер вернёт ту же версию), новый файл не создаётся
        toast({
          title: "Исход загрузки не определён",
          description: "Сервер не смог подтвердить результат. Проверьте список версий и повторите загрузку тем же файлом — дубликат не будет создан.",
          variant: "destructive",
        });
      } else {
        toast({
          title: "Не удалось загрузить версию",
          description: e instanceof Error ? e.message : "—",
          variant: "destructive",
        });
      }
    } finally {
      setVersionBusy(false);
      if (versionInputRef.current) versionInputRef.current.value = "";
    }
  }

  /** Обновление данных вьюера после review без закрытия диалога. */
  function onCloseSoftReload() {
    if (!docId) return;
    api<ProcessingStatus>(`/documents/${docId}/processing-status`)
      .then((st) => setProcessing(st))
      .catch(() => { /* основной статус обновится по закрытию */ });
    api<{ version: { extraction_status: string | null } | null; rows: ExtractedRow[] }>(`/documents/${docId}/extracted-rows`)
      .then((r) => { setExtractedRows(r.rows); setExtractionStatus(r.version?.extraction_status ?? null); })
      .catch(() => { /* оставляем прежние данные */ });
  }

  const liveStatus = processing?.status ?? document?.status;

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="max-h-[85vh] overflow-hidden sm:max-w-4xl">
        {document && (
          <>
            <DialogHeader>
              <div className="flex flex-wrap items-start justify-between gap-3 pr-6">
                <div className="min-w-0">
                  <DialogTitle className="break-words text-left">{document.name}</DialogTitle>
                  <DialogDescription className="mt-1 flex flex-wrap items-center gap-2">
                    <Badge variant="outline" className="text-[10px]">{document.document_type}</Badge>
                    <Badge variant="outline" className={cn("text-[10px]", toneBadge(liveStatus))}>
                      {isProcessing && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}
                      {statusLabel(liveStatus)}
                    </Badge>
                    <span className="text-xs text-zinc-400">создан {fmtDateTime(document.created_at)}</span>
                  </DialogDescription>
                </div>
                <div className="flex shrink-0 gap-2">
                  {/* R-06-058: пообъектная ссылка #/documents/<id> */}
                  <CopyLinkButton entity="documents" id={document.id} label="Документ" />
                  <Button size="sm" variant="outline" onClick={() => setCompareOpen(true)} disabled={downloading}
                          aria-label="Сравнить с документом">
                    <ArrowLeftRight className="mr-1.5 h-4 w-4" /> Сравнить
                  </Button>
                  <Button size="sm" variant="outline" onClick={download} disabled={downloading} aria-label="Скачать документ">
                  {downloading ? <Loader2 className="mr-1 h-4 w-4 animate-spin" /> : <Download className="mr-1 h-4 w-4" />}
                  Скачать
                </Button>
                </div>
              </div>
            </DialogHeader>

            <ScrollArea className="max-h-[calc(85vh-8rem)] pr-3">
              <div className="space-y-5">
                {err && (
                  <div className="flex items-start gap-2 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-700">
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" /> {err}
                  </div>
                )}

                {/* W9 W1: Происхождение и целостность ТЕКУЩЕЙ версии (R2 §2) */}
                {(() => {
                  const cur = versions?.find((v) => v.id === document.current_version_id)
                    ?? (versions && versions.length === 1 ? versions[0] : null);
                  if (!cur) return null;
                  return (
                    <section aria-label="Происхождение и целостность документа">
                      <h3 className="mb-2 text-sm font-semibold">Происхождение и целостность</h3>
                      <div className="space-y-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <ProvenanceBadge provenance={cur.provenance} fileState={cur.file_state} />
                          {cur.verified_sha256 && (
                            <span className="text-[11px] text-zinc-500">
                              подтверждённый SHA-256: <span className="font-mono">{cur.verified_sha256}</span>
                              {cur.verified_source && <span className="ml-1 text-zinc-400">· источник проверки: {cur.verified_source}</span>}
                            </span>
                          )}
                        </div>
                        <DemoPlaceholderWarning
                          info={{ provenance: cur.provenance, file_state: cur.file_state, provenance_basis: cur.provenance_basis }} />
                      </div>
                    </section>
                  );
                })()}


                {/* Документ ещё обрабатывается */}
                {isProcessing && (
                  <div className="flex items-center gap-3 rounded-lg border border-amber-200 bg-amber-50 p-4">
                    <Loader2 className="h-5 w-5 shrink-0 animate-spin text-amber-600" />
                    <div className="text-sm">
                      <p className="font-medium text-amber-800">Документ обрабатывается</p>
                      <p className="text-xs text-amber-700">
                        Этап: {processing?.job?.stage ? processing.job.stage : statusLabel(liveStatus)}
                        {typeof processing?.job?.progress === "number" ? ` · ${Math.round(processing.job.progress)}%` : ""}
                        {processing?.review_required ? " · требуется проверка оператором" : ""}
                      </p>
                    </div>
                  </div>
                )}

                {/* Классификация: тип, уверенность, происхождение, подтверждение (C-9) */}
                {classification && (
                  <ClassificationBlock
                    cls={classification}
                    docStatus={liveStatus ?? ""}
                    canReview={canReview}
                    busy={reviewBusy}
                    onConfirm={confirmClassification}
                    onCorrect={() => { setCorrectedType(""); setCorrectNote(""); setCorrectErr(null); setCorrectOpen(true); }}
                  />
                )}

                {/* Версии */}
                <section>
                  <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                    <h3 className="text-sm font-semibold">Версии документа</h3>
                    {canReview && (
                      <>
                        <input
                          ref={versionInputRef}
                          type="file"
                          className="hidden"
                          aria-label="Файл новой версии"
                          onChange={(e) => { const f = e.target.files?.[0]; if (f) void uploadNewVersion(f); }}
                        />
                        <Button size="sm" variant="outline" disabled={versionBusy}
                                onClick={() => versionInputRef.current?.click()}
                                aria-label="Загрузить новую версию документа">
                          {versionBusy ? <Loader2 className="mr-1.5 h-4 w-4 animate-spin" /> : <Upload className="mr-1.5 h-4 w-4" />}
                          Новая версия
                        </Button>
                      </>
                    )}
                  </div>
                  <p className="mb-3 text-xs text-zinc-400">
                    Оригинал и предыдущие версии сохраняются; новая версия обрабатывается тем же pipeline.
                    Сравнение версий — кнопка «Сравнить».
                  </p>
                  {versions === null && !err && (
                    <div className="flex items-center gap-2 py-3 text-sm text-zinc-400">
                      <Loader2 className="h-4 w-4 animate-spin" /> Загрузка версий…
                    </div>
                  )}
                  {versions !== null && versions.length === 0 && (
                    <p className="rounded-lg border border-dashed p-4 text-center text-sm text-zinc-400">Нет версий</p>
                  )}
                  {versions !== null && versions.length > 0 && (
                    <div className="space-y-2">
                      {versions.map((v) => {
                        const active = document.current_version_id ? v.id === document.current_version_id : v.version_number === versions.length;
                        return (
                          <div
                            key={v.id}
                            className={cn(
                              "rounded-lg border p-3 text-sm",
                              active ? "border-emerald-300 bg-emerald-50/60" : "border-zinc-200"
                            )}
                          >
                            <div className="flex flex-wrap items-center gap-2">
                              <Badge variant="outline" className={cn("text-[10px]", active && "border-emerald-300 bg-emerald-100 text-emerald-800")}>
                                v{v.version_number}
                              </Badge>
                              {active && <Badge className="bg-emerald-600 text-[10px] text-white hover:bg-emerald-600">Активная</Badge>}
                              <span className="min-w-0 flex-1 truncate" title={v.file_name ?? undefined}>{v.file_name ?? `Версия ${v.version_number}`}</span>
                              <span className="text-xs text-zinc-400">{fmtDateTime(v.created_at)}</span>
                            </div>
                            <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-1 text-xs text-zinc-500">
                              <span>Страниц: {v.page_count ?? "—"}</span>
                              <span>Размер: {fmtSize(v.file_size)}</span>
                              <span>OCR: {statusLabel(v.ocr_status)}</span>
                              {v.sha256 && <span className="font-mono">sha256: {v.sha256.slice(0, 12)}…</span>}
                            </div>
                            {/* W9 W1: provenance версии — две независимые оси (R2 §2) */}
                            <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1">
                              <ProvenanceBadge provenance={v.provenance} fileState={v.file_state} size="sm" />
                              {v.verified_sha256 && (
                                <span className="text-[11px] text-zinc-500">
                                  Проверен: <span className="font-mono">{v.verified_sha256.slice(0, 12)}…</span>
                                  {v.verified_source && <span className="ml-1 text-zinc-400">({v.verified_source})</span>}
                                  {v.verified_at && <span className="ml-1 text-zinc-400">{fmtDateTime(v.verified_at)}</span>}
                                </span>
                              )}
                            </div>
                            <div className="mt-2">
                              <DemoPlaceholderWarning info={{ provenance: v.provenance, file_state: v.file_state }} />
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </section>

                <Separator />

                {/* Извлечённые строки (C-9): типизированные позиции pipeline */}
                <section>
                  <h3 className="mb-2 text-sm font-semibold">Извлечённые строки</h3>
                  <p className="mb-3 text-xs text-zinc-400">
                    Табличные позиции (артикул, количество, цена), извлечённые из документа — основа Compare View
                  </p>
                  {extractionStatus === "EMPTY" && (
                    <div className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-800">
                      Текстовый слой отсутствует (скан без OCR). OCR вне пилота — извлечённые строки недоступны.
                    </div>
                  )}
                  {extractionStatus !== "EMPTY" && extractedRows === null && (
                    <div className="flex items-center gap-2 py-3 text-sm text-zinc-400">
                      <Loader2 className="h-4 w-4 animate-spin" /> Загрузка извлечённых строк…
                    </div>
                  )}
                  {extractionStatus !== "EMPTY" && extractedRows !== null && extractedRows.length === 0 && (
                    <p className="rounded-lg border border-dashed p-4 text-center text-sm text-zinc-400">
                      Табличных позиций в документе не обнаружено
                    </p>
                  )}
                  {extractionStatus !== "EMPTY" && extractedRows !== null && extractedRows.length > 0 && (
                    <div className="max-h-72 space-y-2 overflow-y-auto pr-1">
                      {extractedRows.map((r) => <ExtractedRowCard key={r.id} row={r} />)}
                    </div>
                  )}
                </section>

                <Separator />

                {/* Извлечённые данные (evidence) */}
                <section>
                  <h3 className="mb-2 text-sm font-semibold">Извлечённые данные</h3>
                  <p className="mb-3 text-xs text-zinc-400">
                    Цитаты из документа, на которые опираются AI-агенты и правила контроля
                  </p>
                  {evidence === null && !err && (
                    <div className="flex items-center gap-2 py-3 text-sm text-zinc-400">
                      <Loader2 className="h-4 w-4 animate-spin" /> Загрузка данных…
                    </div>
                  )}
                  {evidence !== null && evidence.length === 0 && (
                    <p className="rounded-lg border border-dashed p-4 text-center text-sm text-zinc-400">
                      Документ не содержит извлечённых данных
                    </p>
                  )}
                  {evidence !== null && evidence.length > 0 && (
                    <div className="space-y-2">
                      {evidence.map((e) => (
                        <div key={e.id} className="rounded-lg border border-zinc-200 bg-zinc-50/60 p-3">
                          <div className="mb-1.5 flex flex-wrap items-center gap-2 text-xs">
                            <Quote className="h-3.5 w-3.5 text-zinc-400" />
                            <Badge variant="outline" className="text-[10px]">стр. {e.page_number ?? "—"}</Badge>
                            <Badge variant="outline" className="text-[10px]">
                              {SOURCE_TYPE_LABELS[e.source_type ?? ""] ?? e.source_type ?? "—"}
                            </Badge>
                            {e.entity_type && <span className="text-zinc-400">сущность: {e.entity_type}</span>}
                          </div>
                          <blockquote className="border-l-2 border-zinc-300 pl-3 text-sm text-zinc-700">
                            {e.quoted_text || "—"}
                          </blockquote>
                        </div>
                      ))}
                    </div>
                  )}
                </section>

                <Separator />

                {/* Страницы документа (DocumentPage) — распознанный текст постранично */}
                <section>
                  <h3 className="mb-2 text-sm font-semibold">Страницы</h3>
                  <p className="mb-3 text-xs text-zinc-400">
                    Распознанный текст по страницам — основа для evidence и поиска по документу
                  </p>
                  {pages === null && !pagesErr && (
                    <div className="flex items-center gap-2 py-3 text-sm text-zinc-400">
                      <Loader2 className="h-4 w-4 animate-spin" /> Загрузка страниц…
                    </div>
                  )}
                  {pagesErr && (
                    <p className="rounded-lg border border-dashed p-4 text-center text-sm text-zinc-400">{pagesErr}</p>
                  )}
                  {pages !== null && pages.length === 0 && (
                    <p className="rounded-lg border border-dashed p-4 text-center text-sm text-zinc-400">
                      Страницы не распознаны — в документе нет текстового слоя
                    </p>
                  )}
                  {pages !== null && pages.length > 0 && (
                    <div className="max-h-96 space-y-2 overflow-y-auto pr-1">
                      {pages.map((p) => <PageCard key={p.page_number} page={p} />)}
                    </div>
                  )}
                </section>

                {versions !== null && versions.length > 0 && (
                  <div className="flex items-center gap-2 pb-2 text-xs text-zinc-400">
                    <FileText className="h-3.5 w-3.5" />
                    Версии неизменяемы: каждая загрузка создаёт новую версию с контрольной суммой sha256
                  </div>
                )}
              </div>
            </ScrollArea>
          </>
        )}

        {/* Диалог исправления классификации (C-9, ТЗ 56) */}
        <Dialog open={correctOpen} onOpenChange={(o) => { if (!reviewBusy) setCorrectOpen(o); }}>
          <DialogContent className="sm:max-w-md">
            <DialogHeader>
              <DialogTitle>Исправить классификацию</DialogTitle>
              <DialogDescription>
                Исправление записывается с автором, временем и основанием; автоматическая классификация не перепишет его повторной обработкой.
              </DialogDescription>
            </DialogHeader>
            <div className="space-y-4">
              <div className="space-y-1.5">
                <Label>Правильный тип документа</Label>
                <Select value={correctedType || undefined} onValueChange={setCorrectedType}>
                  <SelectTrigger aria-label="Тип документа"><SelectValue placeholder="Выберите тип…" /></SelectTrigger>
                  <SelectContent>
                    {CLASSIFICATION_TYPES.map((t) => (
                      <SelectItem key={t.value} value={t.value}>{t.label}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="correct-note">Основание исправления (обязательно)</Label>
                <Textarea id="correct-note" value={correctNote}
                          onChange={(e) => setCorrectNote(e.target.value)} rows={3}
                          placeholder="Например: это КП поставщика, а не спецификация — по содержимому и подписи" />
              </div>
              {correctErr && <p className="text-sm text-red-600">{correctErr}</p>}
              <DialogFooter className="gap-2">
                <Button variant="outline" onClick={() => setCorrectOpen(false)} disabled={reviewBusy}>Отмена</Button>
                <Button onClick={correctClassification} disabled={reviewBusy}>
                  {reviewBusy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Исправить
                </Button>
              </DialogFooter>
            </div>
          </DialogContent>
        </Dialog>

        {/* Compare View (C-9, ТЗ 55) */}
        {document && (
          <DocumentCompareDialog
            document={{ id: document.id, name: document.name }}
            open={compareOpen}
            onOpenChange={setCompareOpen}
          />
        )}
      </DialogContent>
    </Dialog>
  );
}
