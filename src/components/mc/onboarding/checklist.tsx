"use client";

/**
 * Чеклист «Первые шаги» на дашборде: геймификация онбординга.
 * Шаги отмечаются автоматически по событиям системы (создание записи,
 * открытие проекта, визит в AI-ассистент/Обучение, завершение тура).
 * Прогресс — в localStorage (см. lib/mc-onboarding.ts). Скрывается крестиком
 * или исчезает сам, когда всё выполнено.
 */

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { can, type Me } from "@/lib/mc-api";
import {
  ALL_STEPS, dismissChecklist, getOnboardingProgress, isChecklistDismissed,
  START_TOUR_EVENT, subscribeOnboarding,
  type OnboardingStep,
} from "@/lib/mc-onboarding";
import { cn } from "@/lib/utils";
import { CheckCircle2, Circle, ClipboardList, Play, X } from "lucide-react";

interface Item {
  step: OnboardingStep;
  label: string;
  hint: string;
  action?: { label: string; kind: "tour" | "nav"; view?: NavView };
}

type NavView = "commercial" | "projects" | "assistant" | "learn";

function buildItems(me: Me): Item[] {
  const canCreate = ["lead", "rfq", "project", "issue"].some((r) => can(me.permissions, `${r}.create`));
  const items: Item[] = [
    {
      step: "tour", label: "Пройти вводный тур",
      hint: "Минута по ключевым инструментам интерфейса",
      action: { label: "Запустить", kind: "tour" },
    },
  ];
  if (canCreate) {
    items.push({
      step: "create", label: "Создать первую запись",
      hint: "Лид, RFQ, проект или проблему — через меню «+ Создать»",
      action: { label: "Открыть", kind: "nav", view: "commercial" },
    });
  }
  items.push(
    {
      step: "project", label: "Открыть карточку проекта",
      hint: "Project Truth, финансы, поставки — всё на одном экране",
      action: { label: "Открыть", kind: "nav", view: "projects" },
    },
    {
      step: "assistant", label: "Задать вопрос AI-ассистенту",
      hint: "Ответы с опорой на данные организации",
      action: { label: "Открыть", kind: "nav", view: "assistant" },
    },
    {
      step: "learn", label: "Изучить раздел «Обучение»",
      hint: "Сценарии по ролям, глоссарий и FAQ",
      action: { label: "Открыть", kind: "nav", view: "learn" },
    },
  );
  return items;
}

export function OnboardingChecklist({ me, onNavigate }: {
  me: Me;
  onNavigate: (v: NavView) => void;
}) {
  const [progress, setProgress] = useState<Partial<Record<OnboardingStep, boolean>>>({});
  const [dismissed, setDismissed] = useState(true); // до эффекта — скрыто (SSR-совместимо)

  useEffect(() => {
    const sync = () => {
      setProgress(getOnboardingProgress());
      setDismissed(isChecklistDismissed());
    };
    sync();
    return subscribeOnboarding(sync);
  }, []);

  const items = buildItems(me);
  const doneCount = items.filter((i) => progress[i.step]).length;
  const allDone = doneCount === items.length;
  const visible = !dismissed && !allDone && ALL_STEPS.length > 0;

  if (!visible) return null;

  return (
    <Card className="border-emerald-200 bg-gradient-to-br from-emerald-50/70 to-white">
      <CardHeader className="flex flex-row items-start justify-between gap-2 space-y-0 pb-3">
        <div>
          <CardTitle className="flex items-center gap-2 text-base">
            <ClipboardList className="h-4 w-4 text-emerald-600" />
            Первые шаги
          </CardTitle>
          <p className="mt-1 text-xs text-zinc-500">
            Выполнено {doneCount} из {items.length} — освоьте ключевые инструменты за пять минут
          </p>
        </div>
        <Button
          variant="ghost" size="icon" className="h-7 w-7 shrink-0 text-zinc-400"
          aria-label="Скрыть чеклист" title="Скрыть чеклист"
          onClick={() => { dismissChecklist(); setDismissed(true); }}
        >
          <X className="h-4 w-4" />
        </Button>
      </CardHeader>
      <CardContent>
        <Progress value={(doneCount / items.length) * 100} className="h-1.5" />
        {/* grid-cols-1: неявная auto-колонка на mobile ширится по max-content строк —
            явная base-колонка (minmax(0,1fr)) исключает горизонтальное переполнение 390px */}
        <div className="mt-4 grid grid-cols-1 gap-2 sm:grid-cols-2">
          {items.map((item) => {
            const done = Boolean(progress[item.step]);
            return (
              <div
                key={item.step}
                className={cn(
                  "flex items-start gap-3 rounded-lg border bg-white p-3 transition-colors",
                  done ? "border-emerald-200 opacity-70" : "hover:border-zinc-300"
                )}
              >
                {done
                  ? <CheckCircle2 className="mt-0.5 h-4.5 w-4.5 shrink-0 text-emerald-500" />
                  : <Circle className="mt-0.5 h-4.5 w-4.5 shrink-0 text-zinc-300" />}
                <div className="min-w-0 flex-1">
                  <div className={cn("text-sm font-medium", done && "line-through decoration-zinc-300")}>
                    {item.label}
                  </div>
                  <div className="text-xs text-zinc-500">{item.hint}</div>
                </div>
                {!done && item.action && (
                  <Button
                    variant="outline" size="sm" className="h-7 shrink-0 text-xs"
                    onClick={() => {
                      if (item.action!.kind === "tour") {
                        window.dispatchEvent(new CustomEvent(START_TOUR_EVENT));
                      } else {
                        onNavigate(item.action!.view!);
                      }
                    }}
                  >
                    {item.action.kind === "tour" && <Play className="mr-1 h-3 w-3" />}
                    {item.action.label}
                  </Button>
                )}
              </div>
            );
          })}
        </div>
      </CardContent>
    </Card>
  );
}
