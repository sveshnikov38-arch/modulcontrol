"use client";

/**
 * Биллинг UI (запрос 12): счётчик пробного периода, тарифы в личном кабинете,
 * предупреждение за 24 ч до окончания, подключение платного тарифа.
 * Платные планы: месячная подписка и годовая со скидкой (экономия видна сразу).
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Progress } from "@/components/ui/progress";
import { Skeleton } from "@/components/ui/skeleton";
import { api, type BillingStatus, type Me, type PlanOffer } from "@/lib/mc-api";
import { fmtDate } from "@/lib/mc-format";
import { cn } from "@/lib/utils";
import { AlertTriangle, BadgeCheck, Check, Crown, Loader2, X } from "lucide-react";
import { useToast } from "@/hooks/use-toast";

const DISMISS_TTL_MS = 12 * 3600 * 1000; // напоминание показываем не чаще раза в 12 часов

/** Остаток периода человекочитаемо: «3 дн. 4 ч» / «7 ч» / «истёк». */
export function trialCounterText(billing: { hours_left: number | null; expired: boolean }): string {
  if (billing.expired) return "истёк";
  if (billing.hours_left == null) return "бессрочно";
  const h = billing.hours_left;
  if (h >= 48) {
    const d = Math.floor(h / 24);
    return `${d} дн. ${Math.floor(h - d * 24)} ч`;
  }
  if (h >= 1) return `${Math.floor(h)} ч`;
  return `${Math.max(1, Math.round(h * 60))} мин`;
}

const PLAN_TONE: Record<string, string> = {
  TRIAL: "bg-sky-50 text-sky-700 border-sky-200",
  FREE: "bg-zinc-100 text-zinc-600 border-zinc-200",
  PRO_MONTHLY: "bg-emerald-50 text-emerald-700 border-emerald-200",
  PRO_YEARLY: "bg-emerald-100 text-emerald-800 border-emerald-300",
};

export function PlanBadge({ me, className }: { me: Me; className?: string }) {
  const b = me.organization.billing;
  if (me.organization.is_demo) {
    return <Badge variant="outline" className={cn("text-[10px]", className)}>ДЕМО-СТЕНД</Badge>;
  }
  const urgent = b.expired || b.expires_soon;
  return (
    <Badge variant="outline" className={cn("text-[10px]", urgent ? "border-amber-300 bg-amber-50 text-amber-700" : PLAN_TONE[b.plan], className)}>
      {b.plan_label_short}
      {(b.plan === "TRIAL" || b.plan.startsWith("PRO")) && !b.expired && b.hours_left != null &&
        ` · ${trialCounterText(b)}`}
      {b.expired && " · истёк"}
    </Badge>
  );
}

const LIMIT_LABELS: Record<string, string> = {
  users: "Пользователи",
  custom_roles: "Собственные роли",
  projects: "Проекты",
  leads: "Лиды",
  rfqs: "RFQ",
  quotes: "КП",
  clients: "Клиенты",
  suppliers: "Поставщики",
  documents: "Документы",
  ai_runs_month: "AI-запросы в месяц",
};

const FREE_FEATURES_TRUE: Record<string, string> = {
  users: "пользователя",
  custom_roles: "своя роль",
  projects: "проекта",
  leads: "лидов",
  rfqs: "RFQ",
  quotes: "КП",
  clients: "клиентов",
  suppliers: "поставщиков",
  documents: "документов",
  ai_runs_month: "AI-запросов/мес",
};

function PlanFeatures({ offer, dense }: { offer: PlanOffer; dense?: boolean }) {
  const listCls = dense ? "space-y-1 text-[13px]" : "space-y-1.5 text-sm";
  if (offer.code === "FREE") {
    return (
      <ul className={listCls}>
        {Object.entries(offer.limits).map(([key, value]) => (
          <li key={key} className="flex items-start gap-2">
            {value === false
              ? <X className="mt-0.5 h-4 w-4 shrink-0 text-zinc-300" />
              : <Check className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />}
            <span className={value === false ? "text-zinc-400" : "text-zinc-700"}>
              {value === false
                ? ({ integrations: "Интеграции и webhooks", api_keys: "Внешние API-ключи", import_export: "Импорт/экспорт", local_edition: "Локальная версия" } as Record<string, string>)[key] ?? key
                : typeof value === "number"
                  ? `${value} ${FREE_FEATURES_TRUE[key] ?? key}`
                  : key}
            </span>
          </li>
        ))}
      </ul>
    );
  }
  return (
    <ul className={listCls}>
      {[
        "Всё из бесплатного тарифа — без лимитов",
        "Неограниченные пользователи и свои роли",
        "Интеграции, webhooks, API-ключи",
        "Импорт/экспорт данных",
        "Неограниченные AI-анализ и ассистент",
        "Локальная версия установки",
        offer.code === "PRO_YEARLY" ? "Приоритетная поддержка" : "Поддержка по email",
      ].map((f) => (
        <li key={f} className="flex items-start gap-2">
          <Check className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
          <span className="text-zinc-700">{f}</span>
        </li>
      ))}
    </ul>
  );
}

function UsageSection({ status }: { status: BillingStatus }) {
  const rows = useMemo(() => {
    const limits = status.limits ?? {};
    return Object.keys(LIMIT_LABELS)
      .filter((k) => k in limits || k in (status.usage ?? {}))
      .map((k) => ({
        key: k,
        label: LIMIT_LABELS[k],
        used: status.usage?.[k] ?? 0,
        limit: typeof limits[k] === "number" ? (limits[k] as number) : null,
      }));
  }, [status]);
  return (
    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
      {rows.map((r) => {
        const percent = r.limit ? Math.min(100, Math.round((r.used / r.limit) * 100)) : 0;
        return (
          <div key={r.key} className="rounded-lg border p-3">
            <div className="flex items-center justify-between text-sm">
              <span className="text-zinc-600">{r.label}</span>
              <span className={cn("font-medium", r.limit && percent >= 100 && "text-red-600")}>
                {r.used}{r.limit ? ` / ${r.limit}` : " · без лимита"}
              </span>
            </div>
            {r.limit != null && (
              <Progress value={percent} className={cn("mt-2 h-1.5", percent >= 100 && "[&>div]:bg-red-500")} />
            )}
          </div>
        );
      })}
    </div>
  );
}

/** Полная панель тарифа: статус, счётчик, потребление, карточки предложений. */
export function BillingPanel({ me, onChanged, compact }: {
  me: Me;
  onChanged?: () => void;
  compact?: boolean;
}) {
  const { toast } = useToast();
  const [status, setStatus] = useState<BillingStatus | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  // Период оплаты: «Месяц» — базовые цены, «Год» — годовая скидка на оба платных тарифа.
  const [cycle, setCycle] = useState<"month" | "year">("month");
  const isDemo = me.organization.is_demo;

  const load = useCallback(() => {
    api<BillingStatus>("/billing/status").then(setStatus).catch(() => setStatus(null));
  }, []);
  useEffect(() => { load(); }, [load]);

  async function subscribe(plan: PlanOffer["code"]) {
    setBusy(plan);
    try {
      const next = await api<BillingStatus>("/billing/subscribe", { method: "POST", body: { plan } });
      setStatus(next);
      onChanged?.();
      toast({
        title: plan === "FREE" ? "Перешли на бесплатный тариф" : "Тариф подключён",
        description: plan === "FREE"
          ? "Действуют лимиты бесплатного тарифа."
          : `«${next.plan_label}» активен до ${next.plan_ends_at ? fmtDate(next.plan_ends_at) : "—"}. Оплата в демо-режиме.`,
      });
    } catch (e) {
      toast({
        title: "Не удалось подключить тариф",
        description: e instanceof Error ? e.message : "Ошибка",
        variant: "destructive",
      });
    } finally {
      setBusy(null);
    }
  }

  if (!status) {
    return <Skeleton className="h-64" />;
  }

  const b = status;
  const currentOffer = b.plan;
  const trialMode = b.plan === "TRIAL";
  const yearlyOffer = b.catalog.find((o) => o.code === "PRO_YEARLY");
  const monthlyOffer = b.catalog.find((o) => o.code === "PRO_MONTHLY");
  const savingsRub = monthlyOffer && yearlyOffer ? monthlyOffer.price * 12 - yearlyOffer.price : 0;

  return (
    <div className="space-y-6">
      {/* Статус + счётчик */}
      <div className="flex flex-wrap items-center gap-3 rounded-xl border bg-gradient-to-r from-zinc-50 to-white p-4">
        <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-zinc-900 text-white">
          <Crown className="h-5 w-5" />
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-semibold">{b.plan_label}</span>
            <Badge variant="outline" className={PLAN_TONE[b.plan]}>
              {trialMode ? `осталось ${trialCounterText(b)}` : b.expired ? "истёк" : b.plan_ends_at ? `до ${fmtDate(b.plan_ends_at)}` : "активен"}
            </Badge>
          </div>
          <p className="mt-0.5 text-xs text-zinc-500">
            {isDemo && "Демо-организация работает на безлимитном стенде — подключать тариф не нужно."}
            {!isDemo && trialMode && `Пробный период — все функции PRO. Закончится ${b.trial_ends_at ? fmtDate(b.trial_ends_at) : "—"}, затем автоматический переход на бесплатный тариф.`}
            {!isDemo && b.expired && "Пробный период закончился — действует бесплатный тариф с лимитами. Подключите платный тариф, чтобы вернуть полный функционал."}
            {!isDemo && !trialMode && !b.expired && currentOffer === "FREE" && "Бесплатный тариф: базовый функционал с лимитами. Подключение платного тарифа снимает ограничения."}
            {!isDemo && !trialMode && !b.expired && currentOffer !== "FREE" && `Организация: ${me.organization.name}. Тариф активен, оплату можно сменить в любой момент.`}
          </p>
        </div>
      </div>

      {/* Потребление лимитов */}
      <div>
        <h3 className="mb-3 text-sm font-semibold text-zinc-700">Использование</h3>
        <UsageSection status={status} />
      </div>

      {/* Тарифные предложения */}
      {!isDemo && (
        <div>
          <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
            <h3 className="text-sm font-semibold text-zinc-700">Тарифы</h3>
            {/* Плашка периода: «Месяц» — базовые цены; «Год» — скидка, применяемая к обоим платным тарифам */}
            <div className="inline-flex items-center rounded-full border bg-zinc-100 p-1 text-sm" role="group" aria-label="Период оплаты">
              <button
                type="button"
                onClick={() => setCycle("month")}
                aria-pressed={cycle === "month"}
                className={cn(
                  "rounded-full px-4 py-1 font-medium transition-colors",
                  cycle === "month" ? "bg-white text-zinc-900 shadow-sm" : "text-zinc-500 hover:text-zinc-700",
                )}
              >
                Месяц
              </button>
              <button
                type="button"
                onClick={() => setCycle("year")}
                aria-pressed={cycle === "year"}
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-full px-4 py-1 font-medium transition-colors",
                  cycle === "year" ? "bg-emerald-600 text-white shadow-sm" : "text-zinc-500 hover:text-zinc-700",
                )}
              >
                Год
                <span
                  className={cn(
                    "rounded-full px-1.5 py-px text-[10px] font-semibold",
                    cycle === "year" ? "bg-white/20 text-white" : "bg-emerald-100 text-emerald-700",
                  )}
                >
                  −{yearlyOffer?.savings_percent ?? 0}%
                </span>
              </button>
            </div>
          </div>
          <div className="grid gap-4 lg:grid-cols-3">
            {b.catalog.map((offer) => {
              const isMonthlyOffer = offer.code === "PRO_MONTHLY";
              const isYearlyOffer = offer.code === "PRO_YEARLY";
              const yearMode = cycle === "year";
              // «Год»: скидка приравнивается к обоим платным тарифам — карточка
              // «PRO · месяц» показывает эквивалент при годовой оплате и ведёт на годовой план.
              const targetCode = isMonthlyOffer && yearMode ? "PRO_YEARLY" : offer.code;
              const isCurrent = !trialMode && !b.expired && targetCode === currentOffer;
              const isRecommended = isYearlyOffer || (isMonthlyOffer && yearMode);
              const featuresOffer = isMonthlyOffer && yearMode && yearlyOffer ? yearlyOffer : offer;
              const badgePercent = isYearlyOffer ? offer.savings_percent : yearlyOffer?.savings_percent ?? 0;
              return (
                <Card key={offer.code} className={cn("relative flex flex-col", isRecommended && "border-emerald-300 shadow-sm")}>
                  {yearMode && (isYearlyOffer || isMonthlyOffer) && (
                    <Badge className="absolute -top-2.5 right-3 border-emerald-600 bg-emerald-600 text-white hover:bg-emerald-600">
                      Выгода {badgePercent}%
                    </Badge>
                  )}
                  <CardHeader className="pb-3">
                    <CardTitle className="text-base">{offer.name}</CardTitle>
                    <CardDescription>{offer.description}</CardDescription>
                  </CardHeader>
                  <CardContent className="flex flex-1 flex-col">
                    {offer.code === "FREE" && (
                      <>
                        <div className="mb-1 flex items-baseline gap-1">
                          <span className="text-3xl font-bold tracking-tight">0 ₽</span>
                          <span className="text-sm text-zinc-400">/ навсегда</span>
                        </div>
                        <p className="mb-3 text-xs text-zinc-400">без карты и обязательств</p>
                      </>
                    )}
                    {isMonthlyOffer && !yearMode && (
                      <>
                        <div className="mb-1 flex items-baseline gap-1">
                          <span className="text-3xl font-bold tracking-tight">{offer.price.toLocaleString("ru-RU")} ₽</span>
                          <span className="text-sm text-zinc-400">/ мес</span>
                        </div>
                        <p className="mb-3 text-xs text-zinc-400">базовая стоимость · отмена в любой момент</p>
                      </>
                    )}
                    {isMonthlyOffer && yearMode && yearlyOffer && (
                      <>
                        <div className="mb-1 flex items-baseline gap-2">
                          <span className="text-xl font-semibold text-zinc-400 line-through">
                            {offer.price.toLocaleString("ru-RU")} ₽
                          </span>
                          <span className="text-3xl font-bold tracking-tight">
                            {yearlyOffer.monthly_equivalent.toLocaleString("ru-RU")} ₽
                          </span>
                          <span className="text-sm text-zinc-400">/ мес</span>
                        </div>
                        <p className="mb-3 text-xs text-emerald-700">
                          при оплате за год — скидка {yearlyOffer.savings_percent}%
                        </p>
                      </>
                    )}
                    {isYearlyOffer && (
                      <>
                        <div className="mb-1 flex items-baseline gap-1">
                          <span className="text-3xl font-bold tracking-tight">{offer.price.toLocaleString("ru-RU")} ₽</span>
                          <span className="text-sm text-zinc-400">/ год</span>
                        </div>
                        <p className={cn("mb-3 text-xs", yearMode ? "text-emerald-700" : "text-zinc-400")}>
                          ≈ {offer.monthly_equivalent.toLocaleString("ru-RU")} ₽ в месяц
                          {yearMode && savingsRub > 0
                            ? ` · экономия ${savingsRub.toLocaleString("ru-RU")} ₽ в год`
                            : " при оплате за год"}
                        </p>
                      </>
                    )}
                    <div className="mb-4 flex-1"><PlanFeatures offer={featuresOffer} dense={compact} /></div>
                    <Button
                      className="w-full"
                      variant={isCurrent ? "outline" : isRecommended ? "default" : "secondary"}
                      disabled={isCurrent || busy !== null}
                      onClick={() => subscribe(targetCode)}
                    >
                      {busy === offer.code && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                      {isCurrent
                        ? <><BadgeCheck className="mr-1.5 h-4 w-4" /> Текущий тариф</>
                        : offer.code === "FREE"
                          ? "Перейти на Free"
                          : isMonthlyOffer && yearMode
                            ? "Перейти на годовую оплату"
                            : "Подключить"}
                    </Button>
                  </CardContent>
                </Card>
              );
            })}
          </div>
          <p className="mt-3 text-xs text-zinc-400">
            Оплата подключается в демо-режиме песочницы: подписка активируется сразу, платёжный провайдер подключается в облачной версии.
          </p>
        </div>
      )}
      {compact ? null : null}
    </div>
  );
}

/** Диалог «Тариф и оплата» (меню пользователя и баннеры). */
export function BillingDialog({ open, onOpenChange, me, onChanged }: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  me: Me;
  onChanged?: () => void;
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[92vh] overflow-y-auto sm:max-w-6xl">
        <DialogHeader>
          <DialogTitle>Тариф и оплата</DialogTitle>
          <DialogDescription>
            Управление подпиской организации «{me.organization.name}»
          </DialogDescription>
        </DialogHeader>
        <BillingPanel me={me} onChanged={onChanged} compact />
      </DialogContent>
    </Dialog>
  );
}

/**
 * Предложение перейти на платный тариф: всплывает за 24 ч до конца пробного
 * периода (и после истечения), не чаще раза в 12 часов (запрос 12.1).
 */
export function TrialReminder({ me, onChanged }: { me: Me; onChanged?: () => void }) {
  const { toast } = useToast();
  const [open, setOpen] = useState(false);
  const [billingOpen, setBillingOpen] = useState(false);
  const b = me.organization.billing;
  const relevant = !!b && !b.is_demo && (b.expires_soon || b.expired);

  useEffect(() => {
    if (!relevant) return;
    const key = `mc_billing_reminder_${me.organization.id}`;
    let last = 0;
    try { last = Number(localStorage.getItem(key) ?? 0); } catch { /* noop */ }
    if (Date.now() - last < DISMISS_TTL_MS) return;
    const t = setTimeout(() => setOpen(true), 1200);
    return () => clearTimeout(t);
  }, [relevant, me.organization.id]);

  const dismiss = () => {
    setOpen(false);
    try { localStorage.setItem(`mc_billing_reminder_${me.organization.id}`, String(Date.now())); } catch { /* noop */ }
  };

  if (!relevant) return null;
  const expired = b.expired;

  return (
    <>
      <Dialog open={open} onOpenChange={(v) => (v ? setOpen(true) : dismiss())}>
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              {expired
                ? <><AlertTriangle className="h-5 w-5 text-amber-500" /> Пробный период закончился</>
                : <><Crown className="h-5 w-5 text-emerald-600" /> Пробный период заканчивается</>}
            </DialogTitle>
            <DialogDescription>
              {expired
                ? "Пять дней пробного периода прошли. Сейчас действует бесплатный тариф с лимитами: 2 пользователя, 3 проекта, 25 лидов и др. Подключите тариф, чтобы вернуть полный функционал."
                : `До конца пробного периода осталось ${trialCounterText(b)}. После окончания система автоматически перейдёт на бесплатный тариф с ограничениями. Подключите тариф сейчас, чтобы не терять функции.`}
            </DialogDescription>
          </DialogHeader>
          <div className="flex flex-col gap-2 sm:flex-row-reverse">
            <Button
              className="sm:w-auto"
              onClick={() => { dismiss(); setBillingOpen(true); }}
            >
              <Crown className="mr-2 h-4 w-4" /> Выбрать тариф
            </Button>
            <Button variant="ghost" onClick={dismiss}>Позже</Button>
          </div>
        </DialogContent>
      </Dialog>
      <BillingDialog open={billingOpen} onOpenChange={setBillingOpen} me={me} onChanged={() => { onChanged?.(); toast({ title: "Тариф обновлён" }); }} />
    </>
  );
}

/** Постоянный баннер, когда пробный период истёк (над контентом, с CTA). */
export function TrialBanner({ me, onOpenBilling }: { me: Me; onOpenBilling: () => void }) {
  const b = me.organization.billing;
  if (!b || b.is_demo || !b.expired) return null;
  return (
    <div className="flex flex-wrap items-center justify-center gap-2 border-b border-amber-200 bg-amber-50 px-4 py-1.5 text-xs text-amber-900">
      <AlertTriangle className="h-3.5 w-3.5" />
      <span>
        Пробный период истёк — действует бесплатный тариф (лимиты: 2 пользователя, 3 проекта, 25 лидов).
      </span>
      <button type="button" onClick={onOpenBilling} className="font-semibold underline underline-offset-2 hover:text-amber-700">
        Подключить тариф
      </button>
    </div>
  );
}

/** Мини-апселл для разделов, недоступных на FREE (интеграции, AI governance и т.п.). */
export function UpgradeNote({ me, text, onOpenBilling }: {
  me: Me;
  text: string;
  onOpenBilling: () => void;
}) {
  const b = me.organization.billing;
  if (!b || b.is_demo || b.plan !== "FREE") return null;
  return (
    <div className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-sm text-emerald-900">
      <span className="flex items-center gap-2"><Crown className="h-4 w-4" /> {text}</span>
      <Button size="sm" variant="outline" className="border-emerald-300 bg-white hover:bg-emerald-100" onClick={onOpenBilling}>
        Смотреть тарифы
      </Button>
    </div>
  );
}
