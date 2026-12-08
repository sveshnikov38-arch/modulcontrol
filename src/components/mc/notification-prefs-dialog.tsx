"use client";

/**
 * Диалог предпочтений уведомлений (ТЗ 6.43 Notification Preferences; W15-B2 R-06-044).
 *
 * Контракт бэкенда (app/api/v1/notification_prefs.py, без изменений):
 *   GET/PATCH /notifications/preferences → { muted_types: string[], channels: {in_app,email}, digest }
 *   muted_types — JSON-список заглушённых кодов (заменяется целиком), каждый ≤48 символов.
 *
 * R-06-044: матрица «каналы × категории» из ТЗ (категории: Critical Issues, Procurement,
 * Finance, Approvals, AI, Deadlines, Documents; каналы: In-app, Email, Telegram, Webhook).
 *
 * Честная семантика сохранения на существующих контрактах:
 *  - In-app: функционален — реальные коды типов событий (app/events/subscribers.py) пишутся
 *    в muted_types; notify() (app/core/audit) пропускает заглушённые типы.
 *  - Email/Telegram/Webhook: доставка внешними каналами управляется НА УРОВНЕ ОРГАНИЗАЦИИ
 *    (GET /notification-channels, право integration.read; очередь queue_channel_deliveries
 *    фильтрует по channel.categories). Пользовательские переключатели по категориям для этих
 *    каналов сохраняются как предпочтения в том же JSON-поле muted_types кодами
 *    "КАНАЛ:КАТЕГОРИЯ" (напр. "EMAIL:FINANCE") — коды с ':' никогда не совпадают с реальными
 *    типами событий, поэтому доставка и in-app mute не затрагиваются. Это предпочтения-заметки,
 *    а не серверное правило доставки (без миграций бэкенда).
 *  - Категории без собственного типа in-app (Deadlines, Documents) — ячейка In-app выключена
 *    честно: сервер не эмитит отдельный тип этих событий.
 */

import { useCallback, useEffect, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from "@/components/ui/select";
import { Separator } from "@/components/ui/separator";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { api, can, type Me } from "@/lib/mc-api";
import { useToast } from "@/hooks/use-toast";
import { Loader2 } from "lucide-react";

interface Preferences {
  muted_types: string[];
  channels: { in_app: boolean; email: boolean };
  digest: string;
}

/** Org-канал (GET /notification-channels; право integration.read). */
interface OrgChannel {
  id: string;
  type: string;
  status: string;
  categories: string[];
}

/** Категории ТЗ 6.43 + реальные типы in-app (app/events/subscribers.py), которые они покрывают. */
const PREF_CATEGORIES: { code: string; label: string; inAppTypes: string[] }[] = [
  { code: "CRITICAL_ISSUES", label: "Критические проблемы", inAppTypes: ["CRITICAL_ISSUE", "ISSUE"] },
  { code: "PROCUREMENT", label: "Закупки", inAppTypes: ["PROCUREMENT", "SHORTAGE"] },
  { code: "FINANCE", label: "Финансы", inAppTypes: ["FINANCE"] },
  { code: "APPROVALS", label: "Согласования", inAppTypes: ["APPROVAL", "APPROVAL_REQUESTED"] },
  { code: "AI", label: "AI", inAppTypes: ["AI_ANALYSIS"] },
  // Нет собственного типа событий in-app — ячейка выключена честно (без выдуманных кодов)
  { code: "DEADLINES", label: "Дедлайны", inAppTypes: [] },
  { code: "DOCUMENTS", label: "Документы", inAppTypes: [] },
];

/** Внешние каналы матрицы (коды совпадают с типами org-каналов EMAIL/TELEGRAM/WEBHOOK). */
const PREF_EXTERNAL_CHANNELS: { code: string; label: string }[] = [
  { code: "EMAIL", label: "Email" },
  { code: "TELEGRAM", label: "Telegram" },
  { code: "WEBHOOK", label: "Webhook" },
];

/** Код глушения внешнего канала по категории в muted_types ("EMAIL:FINANCE"). */
function externalMuteCode(channel: string, category: string): string {
  return `${channel}:${category}`;
}

/** Типы in-app вне матричных категорий (сохраняют прежнее поведение «не уведомлять»). */
const OTHER_IN_APP_TYPES: { code: string; label: string }[] = [
  { code: "CONTRACT", label: "Договоры" },
  { code: "PROJECT", label: "Проекты" },
  { code: "NEW_RFQ", label: "Новые RFQ и клиенты" },
  { code: "SPECIFICATION", label: "Спецификации" },
  { code: "SYSTEM_ALERT", label: "Системные алерты" },
];

const DEFAULTS: Preferences = { muted_types: [], channels: { in_app: true, email: false }, digest: "NONE" };

export function NotificationPrefsDialog({ open, onOpenChange, me }: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  me?: Me;
}) {
  const { toast } = useToast();
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [prefs, setPrefs] = useState<Preferences>(DEFAULTS);
  const [orgChannels, setOrgChannels] = useState<OrgChannel[] | null>(null);
  // Нет права integration.read — статус org-каналов недоступен: колонки внешних каналов
  // показываются нейтрально («управляет администратор»), без ложного «требует подключения».
  const canReadChannels = me ? can(me.permissions, "integration.read") : false;

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const data = await api<Preferences>("/notifications/preferences");
      setPrefs({
        muted_types: data.muted_types ?? [],
        channels: { in_app: data.channels?.in_app ?? true, email: data.channels?.email ?? false },
        digest: data.digest ?? "NONE",
      });
    } catch {
      toast({ title: "Не удалось загрузить настройки уведомлений", variant: "destructive" });
    } finally {
      setLoading(false);
    }
  }, [toast]);

  useEffect(() => {
    if (!open) return;
    load();
    if (!canReadChannels) { setOrgChannels(null); return; }
    // Статус подключения внешних каналов организации (бейджи «требует подключения»)
    api<OrgChannel[]>("/notification-channels")
      .then((rows) => setOrgChannels(rows))
      .catch(() => setOrgChannels([]));
  }, [open, load, canReadChannels]);

  /** In-app ячейка категории: «уведомлять» = ни один покрытый тип не заглушён. */
  function inAppEnabled(cat: { inAppTypes: string[] }): boolean {
    if (cat.inAppTypes.length === 0) return false;
    return !cat.inAppTypes.every((t) => prefs.muted_types.includes(t));
  }

  function toggleInApp(cat: { code: string; inAppTypes: string[] }, notify: boolean) {
    setPrefs((p) => {
      const rest = p.muted_types.filter((t) => !cat.inAppTypes.includes(t));
      return { ...p, muted_types: notify ? rest : [...rest, ...cat.inAppTypes] };
    });
  }

  /** Внешний канал × категория: «уведомлять» = код-глушение отсутствует (по умолчанию вкл). */
  function externalEnabled(channel: string, catCode: string): boolean {
    return !prefs.muted_types.includes(externalMuteCode(channel, catCode));
  }

  function toggleExternal(channel: string, catCode: string, notify: boolean) {
    const code = externalMuteCode(channel, catCode);
    setPrefs((p) => ({
      ...p,
      muted_types: notify ? p.muted_types.filter((t) => t !== code) : [...p.muted_types, code],
    }));
  }

  function toggleOtherMuted(code: string, muted: boolean) {
    setPrefs((p) => ({
      ...p,
      muted_types: muted ? [...p.muted_types, code] : p.muted_types.filter((t) => t !== code),
    }));
  }

  /** Канал организации активен? null — статус неизвестен (нет права/не загружено). */
  function orgChannelActive(type: string): boolean | null {
    if (orgChannels === null) return null;
    return orgChannels.some((ch) => ch.type === type && ch.status === "ACTIVE");
  }

  async function save() {
    setBusy(true);
    try {
      const data = await api<Preferences>("/notifications/preferences", {
        method: "PATCH",
        body: {
          muted_types: [...new Set(prefs.muted_types)],
          channels: prefs.channels,
          digest: prefs.digest,
        },
      });
      setPrefs({
        muted_types: data.muted_types ?? [],
        channels: { in_app: data.channels?.in_app ?? true, email: data.channels?.email ?? false },
        digest: data.digest ?? "NONE",
      });
      toast({ title: "Настройки уведомлений сохранены" });
      onOpenChange(false);
    } catch (e) {
      toast({
        title: "Не удалось сохранить настройки",
        description: e instanceof Error ? e.message : undefined,
        variant: "destructive",
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Настройки уведомлений</DialogTitle>
          <DialogDescription>
            Матрица «каналы × категории» (ТЗ 6.43): что доставлять в In-app и внешние каналы
          </DialogDescription>
        </DialogHeader>

        {loading ? (
          <Skeleton className="h-64 w-full" />
        ) : (
          <div className="space-y-5">
            {/* Матрица: категории (ТЗ) × каналы */}
            <div className="space-y-2">
              <Label className="text-sm font-semibold">Каналы × категории</Label>
              <div className="overflow-x-auto rounded-lg border">
                <table className="w-full min-w-[560px] text-sm">
                  <thead>
                    <tr className="border-b bg-zinc-50 text-left text-xs uppercase tracking-wide text-zinc-500">
                      <th className="px-3 py-2 font-medium">Категория</th>
                      <th className="px-3 py-2 text-center font-medium">In-app</th>
                      {PREF_EXTERNAL_CHANNELS.map((ch) => {
                        const active = orgChannelActive(ch.code);
                        return (
                          <th key={ch.code} className="px-3 py-2 text-center font-medium">
                            <div className="flex flex-col items-center gap-1">
                              <span>{ch.label}</span>
                              {active === true && (
                                <Badge variant="outline" className="border-emerald-200 bg-emerald-50 text-[10px] text-emerald-700">подключён</Badge>
                              )}
                              {active === false && (
                                <Badge variant="outline" className="border-amber-200 bg-amber-50 text-[10px] text-amber-700">требует подключения</Badge>
                              )}
                              {active === null && (
                                <Badge variant="outline" className="text-[10px]">управляет администратор</Badge>
                              )}
                            </div>
                          </th>
                        );
                      })}
                    </tr>
                  </thead>
                  <tbody>
                    {PREF_CATEGORIES.map((cat) => (
                      <tr key={cat.code} className="border-b last:border-b-0">
                        <td className="px-3 py-2.5 font-medium">{cat.label}</td>
                        <td className="px-3 py-2.5 text-center">
                          {cat.inAppTypes.length > 0 ? (
                            <Checkbox
                              checked={inAppEnabled(cat)}
                              onCheckedChange={(v) => toggleInApp(cat, v === true)}
                              aria-label={`Уведомлять in-app: ${cat.label}`}
                            />
                          ) : (
                            <span className="text-xs text-zinc-300" title="Сервер не эмитит отдельный тип in-app для этой категории">—</span>
                          )}
                        </td>
                        {PREF_EXTERNAL_CHANNELS.map((ch) => {
                          const active = orgChannelActive(ch.code);
                          return (
                            <td key={ch.code} className="px-3 py-2.5 text-center">
                              {active === false ? (
                                <span className="text-xs text-zinc-300" title={`Канал ${ch.label} не подключён в организации`}>—</span>
                              ) : (
                                <Checkbox
                                  checked={externalEnabled(ch.code, cat.code)}
                                  onCheckedChange={(v) => toggleExternal(ch.code, cat.code, v === true)}
                                  aria-label={`Уведомлять ${ch.label}: ${cat.label}`}
                                />
                              )}
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="text-xs text-zinc-400">
                In-app — функционально (заглушённые категории не доставляются в колокольчик). Выбор
                Email/Telegram/Webhook сохраняется как предпочтение (код «КАНАЛ:КАТЕГОРИЯ» в настройках профиля);
                фактическая доставка внешними каналами определяется каналами организации — настраивает
                администратор (Настройки → Интеграции). «Дедлайны»/«Документы» не имеют отдельного типа
                in-app — приходят в рамках других категорий.
              </p>
            </div>

            <Separator />

            {/* Каналы: общие переключатели (существующий функциональный контракт channels) */}
            <div className="space-y-3">
              <Label className="text-sm font-semibold">Каналы (общие переключатели)</Label>
              <div className="flex items-center justify-between">
                <div className="space-y-0.5">
                  <p className="text-sm">In-app</p>
                  <p className="text-xs text-zinc-400">Колокольчик в интерфейсе</p>
                </div>
                <Switch
                  checked={prefs.channels.in_app}
                  onCheckedChange={(v) => setPrefs((p) => ({ ...p, channels: { ...p.channels, in_app: v } }))}
                  aria-label="Канал In-app"
                />
              </div>
              <div className="flex items-center justify-between">
                <div className="space-y-0.5">
                  <p className="text-sm">Email</p>
                  <p className="text-xs text-zinc-400">Дублировать на почту</p>
                </div>
                <Switch
                  checked={prefs.channels.email}
                  onCheckedChange={(v) => setPrefs((p) => ({ ...p, channels: { ...p.channels, email: v } }))}
                  aria-label="Канал Email"
                />
              </div>
              <div className="flex items-center justify-between opacity-60">
                <div className="space-y-0.5">
                  <p className="text-sm">Telegram</p>
                  <p className="text-xs text-zinc-400">Настраивается на уровне организации (Настройки → Интеграции)</p>
                </div>
                <Switch disabled checked={false} aria-label="Канал Telegram — на уровне организации" title="Управляется администратором организации" />
              </div>
              <div className="flex items-center justify-between opacity-60">
                <div className="space-y-0.5">
                  <p className="text-sm">Webhook</p>
                  <p className="text-xs text-zinc-400">Настраивается на уровне организации (Настройки → Интеграции)</p>
                </div>
                <Switch disabled checked={false} aria-label="Канал Webhook — на уровне организации" title="Управляется администратором организации" />
              </div>
            </div>

            <Separator />

            {/* In-app типы вне матрицы ТЗ — прежняя семантика «не уведомлять» */}
            <div className="space-y-2">
              <Label className="text-sm font-semibold">Не уведомлять in-app о событиях (вне матрицы)</Label>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                {OTHER_IN_APP_TYPES.map((t) => (
                  <label
                    key={t.code}
                    className="flex cursor-pointer items-center gap-2 rounded-md border px-3 py-2 text-sm transition-colors hover:bg-zinc-50"
                  >
                    <Checkbox
                      checked={prefs.muted_types.includes(t.code)}
                      onCheckedChange={(v) => toggleOtherMuted(t.code, v === true)}
                      aria-label={`Заглушить ${t.label}`}
                    />
                    {t.label}
                  </label>
                ))}
              </div>
            </div>

            <Separator />

            <div className="flex items-center justify-between gap-4">
              <div className="space-y-0.5">
                <Label className="text-sm font-semibold">Дайджест</Label>
                <p className="text-xs text-zinc-400">Сводка событий на почту</p>
              </div>
              <Select value={prefs.digest} onValueChange={(v) => setPrefs((p) => ({ ...p, digest: v }))}>
                <SelectTrigger className="w-44"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="NONE">Выключен</SelectItem>
                  <SelectItem value="DAILY">Ежедневно</SelectItem>
                </SelectContent>
              </Select>
            </div>
          </div>
        )}

        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>Отмена</Button>
          <Button onClick={save} disabled={loading || busy}>
            {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            Сохранить
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
