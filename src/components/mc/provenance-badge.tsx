"use client";

/**
 * W9 W1/W2 — ProvenanceBadge (Addendum R2 §2).
 *
 * Единое отображение ДВУХ независимых осей версии документа:
 *   - provenance (происхождение записи): ORIGINAL | SYNTHETIC_DEMO | PLACEHOLDER_BACKFILL | UNKNOWN;
 *   - file_state (физическая реальность): NOT_PROVIDED | NOT_VERIFIED | VERIFIED | FILE_MISSING | FILE_CORRUPTED.
 *
 * effective_classification — производный ярлык (R2 §2.3), показывается как
 * сводный статус. Никогда не является единственным источником истины: оси
 * отображаются раздельно. Seed-заглушки помечаются предупреждением
 * DEMO_PLACEHOLDER — их скачивание запрещено backend (409 DOCUMENT_FILE_CORRUPTED).
 */

import { Badge } from "@/components/ui/badge";
import {
  AlertTriangle, BadgeCheck, FileQuestion, FileX2, HelpCircle, PackageOpen, ShieldAlert, Stamp,
} from "lucide-react";
import { cn } from "@/lib/utils";

export type ProvenanceValue = "ORIGINAL" | "SYNTHETIC_DEMO" | "PLACEHOLDER_BACKFILL" | "UNKNOWN";
export type FileStateValue = "NOT_PROVIDED" | "NOT_VERIFIED" | "VERIFIED" | "FILE_MISSING" | "FILE_CORRUPTED";

export interface ProvenanceInfo {
  provenance?: ProvenanceValue | null;
  file_state?: FileStateValue | null;
  effective_classification?: string | null;
  file_expected?: boolean | null;
  verified_at?: string | null;
  verified_sha256?: string | null;
  verified_source?: string | null;
  provenance_basis?: Record<string, unknown> | null;
}

const PROVENANCE_META: Record<ProvenanceValue, { label: string; className: string; icon: typeof Stamp; title: string }> = {
  ORIGINAL: {
    label: "Оригинал",
    className: "border-emerald-200 bg-emerald-50 text-emerald-700",
    icon: BadgeCheck,
    title: "Происхождение доказано каналом регистрации документа; файл сверен по SHA-256",
  },
  SYNTHETIC_DEMO: {
    label: "DEMO-заглушка",
    className: "border-amber-300 bg-amber-50 text-amber-800",
    icon: AlertTriangle,
    title: "Синтетическая seed-заглушка (известный дефект: SHA в БД вычислен от имени файла). Скачивание запрещено",
  },
  PLACEHOLDER_BACKFILL: {
    label: "Placeholder",
    className: "border-amber-200 bg-amber-50 text-amber-700",
    icon: Stamp,
    title: "Placeholder-backfill — присваивается только явным решением владельца",
  },
  UNKNOWN: {
    label: "Происхождение неизвестно",
    className: "border-zinc-200 bg-zinc-50 text-zinc-600",
    icon: HelpCircle,
    title: "Происхождение записи не доказано — файл не выдаётся (403)",
  },
};

const FILE_STATE_META: Record<FileStateValue, { label: string; className: string; icon: typeof FileX2; title: string }> = {
  VERIFIED: {
    label: "Проверен",
    className: "border-emerald-200 bg-emerald-50 text-emerald-700",
    icon: BadgeCheck,
    title: "Физический файл сверен: SHA-256 и размер совпадают с заявленными",
  },
  NOT_VERIFIED: {
    label: "Не проверен",
    className: "border-zinc-200 bg-zinc-50 text-zinc-500",
    icon: FileQuestion,
    title: "Физическая сверка ещё не выполнялась",
  },
  NOT_PROVIDED: {
    label: "Не предусматривался",
    className: "border-zinc-200 bg-zinc-50 text-zinc-500",
    icon: PackageOpen,
    title: "Файл не предусматривался при создании записи (факт создания-времени)",
  },
  FILE_MISSING: {
    label: "Файл отсутствует",
    className: "border-orange-200 bg-orange-50 text-orange-700",
    icon: FileX2,
    title: "Файл ожидался, но физически отсутствует в хранилище",
  },
  FILE_CORRUPTED: {
    label: "Целостность нарушена",
    className: "border-red-200 bg-red-50 text-red-700",
    icon: ShieldAlert,
    title: "Фактические байты не соответствуют заявленным (SHA mismatch) — выдача заблокирована",
  },
};

/** Производный ярлык (R2 §2.3): дублирует серверный effective_classification,
 *  чтобы бейдж работал и без enrichment-блока. */
export function effectiveClassification(
  provenance: ProvenanceValue | null | undefined,
  fileState: FileStateValue | null | undefined,
): string {
  const prov = provenance ?? "UNKNOWN";
  const state = fileState ?? "NOT_VERIFIED";
  if (prov === "SYNTHETIC_DEMO") return "SYNTHETIC_DEMO";
  if (prov === "PLACEHOLDER_BACKFILL") return "PLACEHOLDER_BACKFILL";
  if (state === "FILE_CORRUPTED") return "FILE_CORRUPTED";
  if (state === "FILE_MISSING") return "FILE_MISSING";
  if (state === "NOT_PROVIDED") return "NOT_PROVIDED";
  if (prov === "ORIGINAL" && state === "VERIFIED") return "ORIGINAL";
  return "UNKNOWN";
}

export function ProvenanceBadge({
  provenance,
  fileState,
  size = "default",
}: {
  provenance?: ProvenanceValue | null;
  fileState?: FileStateValue | null;
  size?: "default" | "sm";
}) {
  const prov = provenance ?? "UNKNOWN";
  const state = fileState ?? "NOT_VERIFIED";
  const pMeta = PROVENANCE_META[prov] ?? PROVENANCE_META.UNKNOWN;
  const sMeta = FILE_STATE_META[state] ?? FILE_STATE_META.NOT_VERIFIED;
  const PIcon = pMeta.icon;
  const SIcon = sMeta.icon;
  const sizeCls = size === "sm" ? "text-[9px] px-1 py-0" : "text-[10px]";
  return (
    <span className="inline-flex flex-wrap items-center gap-1" aria-label={`Происхождение: ${pMeta.label}; состояние файла: ${sMeta.label}`}>
      <Badge variant="outline" className={cn(sizeCls, pMeta.className)} title={pMeta.title}>
        <PIcon className="mr-0.5 h-2.5 w-2.5" aria-hidden />
        {pMeta.label}
      </Badge>
      <Badge variant="outline" className={cn(sizeCls, sMeta.className)} title={sMeta.title}>
        <SIcon className="mr-0.5 h-2.5 w-2.5" aria-hidden />
        {sMeta.label}
      </Badge>
    </span>
  );
}

/** Предупреждение для seed-заглушек / повреждённых файлов (R2 §2.2 случай B/E). */
export function DemoPlaceholderWarning({ info }: { info: ProvenanceInfo }) {
  const prov = info.provenance ?? "UNKNOWN";
  const state = info.file_state ?? "NOT_VERIFIED";
  if (prov !== "SYNTHETIC_DEMO" && state !== "FILE_CORRUPTED") return null;
  const isSeed = prov === "SYNTHETIC_DEMO";
  return (
    <div role="alert"
         className={cn("rounded-md border px-3 py-2 text-xs",
           isSeed ? "border-amber-300 bg-amber-50 text-amber-900"
                  : "border-red-200 bg-red-50 text-red-800")}>
      <div className="flex items-start gap-2">
        <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
        <div>
          <p className="font-medium">
            {isSeed
              ? "DEMO_PLACEHOLDER: синтетическая seed-заглушка"
              : "Целостность файла нарушена"}
          </p>
          <p className="mt-0.5">
            {isSeed
              ? "Физический файл — известная 638-байтная заглушка, а не оригинальный документ. Скачивание запрещено (409 DOCUMENT_FILE_CORRUPTED); sha256 в БД вычислен от имени файла (известный дефект seed) и сохранён без изменений."
              : "Фактические байты не соответствуют заявленному SHA-256 — выдача заблокирована (409 DOCUMENT_FILE_CORRUPTED)."}
          </p>
        </div>
      </div>
    </div>
  );
}
