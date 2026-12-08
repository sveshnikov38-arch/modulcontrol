"use client";

/**
 * C-14 (roadmap кр.1, GAP-011): кнопка экспорта списка в CSV.
 *
 * - показывается только при праве export.run (серверная проверка export.run +
 *   {resource}.read выполняется backend'ом; UI лишь не показывает лишнее);
 * - экспорт передаёт ТЕКУЩИЙ запрос списка (q/фильтры/сортировка) — выгрузка
 *   соответствует результату пользовательского запроса (§12 задания);
 * - пустая выборка — валидный CSV с заголовком (соответствует результату);
 * - усечение по bulk-лимиту сервера помечается предупреждением (X-Export-Truncated);
 * - ошибки — toast с причиной (живой err-контракт, §11 задания).
 */
import { useState } from "react";
import { Download, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { apiBlob, can, type Me } from "@/lib/mc-api";
import { useToast } from "@/hooks/use-toast";

export function ExportButton({ resource, query, me, label = "Экспорт CSV" }: {
  resource: string;
  /** Текущие параметры списка (q, фильтры, sort) — без page/page_size. */
  query?: string;
  me?: Me;
  label?: string;
}) {
  const { toast } = useToast();
  const [busy, setBusy] = useState(false);
  if (!me || !can(me.permissions, "export.run")) return null;

  async function run() {
    setBusy(true);
    try {
      const qs = query ? `&${query.replace(/^[?&]+/, "")}` : "";
      const { blob, filename, truncated } = await apiBlob(`/export/${resource}?format=csv${qs}`);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      toast({
        title: "Экспорт готов",
        description: truncated
          ? `${filename} — выгружены первые 10 000 строк (лимит объёма)`
          : filename,
      });
    } catch (e) {
      toast({
        title: "Экспорт не выполнен",
        description: e instanceof Error ? e.message : "Ошибка",
        variant: "destructive",
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Button size="sm" variant="outline" disabled={busy} onClick={() => void run()} aria-label={label}>
      {busy ? <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" /> : <Download className="mr-1 h-3.5 w-3.5" />}
      {label}
    </Button>
  );
}
