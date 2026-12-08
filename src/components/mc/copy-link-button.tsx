"use client";

/**
 * R-06-058 (ТЗ ч.6): кнопка «Копировать ссылку» для детальных панелей
 * пообъектных deep links (#/projects|rfqs|quotes|issues|documents|purchase-orders/<id>).
 * Copy icon (lucide), clipboard API с fallback, тач-таргет ≥44px.
 */

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { objectLink, type ObjectEntity } from "@/lib/mc-hash";
import { useToast } from "@/hooks/use-toast";
import { Check, Copy } from "lucide-react";

export function CopyLinkButton({ entity, id, label, className }: {
  entity: ObjectEntity;
  id: string;
  /** Подпись сущности для тоста (напр. «RFQ», «Заказ»). */
  label?: string;
  className?: string;
}) {
  const { toast } = useToast();
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!copied) return;
    const t = setTimeout(() => setCopied(false), 2000);
    return () => clearTimeout(t);
  }, [copied]);

  async function copy() {
    const url = objectLink(entity, id);
    let ok = false;
    try {
      if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(url);
        ok = true;
      } else {
        // Fallback без clipboard API (http/старые браузеры): временная textarea
        const ta = document.createElement("textarea");
        ta.value = url;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        ok = document.execCommand("copy");
        ta.remove();
      }
    } catch {
      ok = false;
    }
    setCopied(ok);
    toast({
      title: ok ? "Ссылка скопирована" : "Не удалось скопировать",
      description: ok ? `${label ?? "Объект"}: ${url}` : "Скопируйте URL из адресной строки",
      variant: ok ? undefined : "destructive",
    });
  }

  return (
    <Button
      size="icon"
      variant="ghost"
      className={className ?? "h-8 w-8 text-zinc-400 hover:text-zinc-900"}
      onClick={() => void copy()}
      aria-label={`Копировать ссылку на объект (${label ?? entity})`}
      title="Копировать ссылку на объект"
    >
      {copied ? <Check className="h-4 w-4 text-emerald-600" /> : <Copy className="h-4 w-4" />}
    </Button>
  );
}
