"use client";

/**
 * Wave 3 (направление E): пользовательские инструменты управления AI и
 * интеграциями в разделе «Настройки» (ТЗ §60, 8.54-8.56, 8.39-8.41, 7.43-7.45,
 * 11.47-11.49, 12.42-12.45).
 *
 * E1 API-ключи: список метаданных (никогда хеш/ключ), создание (секрет ровно
 *    один раз), отзыв; admin.* скоупы запрещены на сервере (DEF-023).
 * E2 Webhooks: CRUD, подписки событий, журнал доставок, тестовая отправка,
 *    повторная доставка FAILED/DEAD (DLQ-действие, аудируется на сервере).
 * E3 Prompt Registry: версии, статусы, активация — только через server API.
 * E4 AI Evaluation: golden-кейсы, запуск оценки, реальные результаты и история.
 * E5 Интеграции: журнал обменов (IntegrationEvent) — данные из backend.
 *
 * Все изменяющие действия пишутся сервером в аудит; секреты не логируются.
 */

import { useCallback, useEffect, useState } from "react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { api, can, type Me } from "@/lib/mc-api";
import { fmtDateTime } from "@/lib/mc-format";
import { cn } from "@/lib/utils";
import { useToast } from "@/hooks/use-toast";
import { toneBadge } from "./dashboard";
import { Copy, Eye, KeyRound, Play, Plus, RefreshCw, RotateCcw, Trash2, Webhook } from "lucide-react";

/* =========================== E1. API-ключи =========================== */

interface ApiKeyRow {
  id: string; name: string; key_prefix: string; scopes: string[]; status: string;
  last_used_at: string | null; expires_at: string | null; created_at: string;
}
interface PermissionRow { code: string; name: string; group: string }

export function ApiKeysTab({ me }: { me: Me }) {
  const { toast } = useToast();
  const canManage = can(me.permissions, "admin.users");
  const [keys, setKeys] = useState<ApiKeyRow[] | null>(null);
  const [perms, setPerms] = useState<PermissionRow[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [name, setName] = useState("");
  const [scopes, setScopes] = useState<string[]>([]);
  const [created, setCreated] = useState<{ key: string; name: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [revokeFor, setRevokeFor] = useState<ApiKeyRow | null>(null);

  const load = useCallback(() => {
    api<ApiKeyRow[]>("/api-keys").then((r) => { setKeys(r); setErr(null); })
      .catch((e) => setErr(e instanceof Error ? e.message : "Ошибка загрузки"));
  }, []);
  useEffect(() => {
    if (!canManage) return;
    load();
    api<PermissionRow[]>("/permissions").then(setPerms).catch(() => setPerms([]));
  }, [canManage, load]);

  if (!canManage) {
    return <HonestNoAccess text="Управление API-ключами требует права admin.users." />;
  }

  async function createKey() {
    setBusy(true);
    try {
      const res = await api<{ key: string; name: string }>("/api-keys", {
        method: "POST", body: { name, scopes },
      });
      setCreated({ key: res.key, name: res.name });
      setCreateOpen(false);
      setName("");
      setScopes([]);
      load();
    } catch (e) {
      toast({ title: "Не удалось создать ключ", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally { setBusy(false); }
  }

  async function revokeKey() {
    if (!revokeFor) return;
    setBusy(true);
    try {
      await api(`/api-keys/${revokeFor.id}`, { method: "DELETE" });
      toast({ title: "Ключ отозван", description: revokeFor.name });
      setRevokeFor(null);
      load();
    } catch (e) {
      toast({ title: "Не удалось отозвать ключ", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally { setBusy(false); }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="flex items-center gap-2 text-lg font-semibold"><KeyRound className="h-4 w-4" /> API-ключи</h2>
          <p className="text-sm text-zinc-500">
            Ключи хранятся только хешем; полный секрет показывается один раз при создании (ТЗ 13.36).
            Скоупы = коды прав RBAC; admin.* запрещены (DEF-023).
          </p>
        </div>
        <Button size="sm" onClick={() => setCreateOpen(true)}><Plus className="mr-1 h-3.5 w-3.5" /> Создать ключ</Button>
      </div>
      {err && <Alert variant="destructive"><AlertDescription>{err}</AlertDescription></Alert>}
      {!keys && !err && <Skeleton className="h-40" />}
      {keys && (
        <Card>
          <CardContent className="p-0">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Название</TableHead>
                  <TableHead>Префикс</TableHead>
                  <TableHead>Скоупы</TableHead>
                  <TableHead>Статус</TableHead>
                  <TableHead>Последнее использование</TableHead>
                  <TableHead className="text-right">Действия</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {keys.map((k) => (
                  <TableRow key={k.id}>
                    <TableCell className="font-medium">{k.name}</TableCell>
                    <TableCell className="font-mono text-xs">{k.key_prefix}…</TableCell>
                    <TableCell className="max-w-xs">
                      <div className="flex flex-wrap gap-1">
                        {(k.scopes ?? []).map((s) => <Badge key={s} variant="outline" className="text-[10px]">{s}</Badge>)}
                        {(k.scopes ?? []).length === 0 && <span className="text-xs text-zinc-400">без прав</span>}
                      </div>
                    </TableCell>
                    <TableCell>
                      <Badge variant="outline" className={cn(toneBadge(k.status),
                        k.status === "REVOKED" && "border-red-200 bg-red-50 text-red-700")}>{k.status}</Badge>
                    </TableCell>
                    <TableCell className="text-xs text-zinc-500">{k.last_used_at ? fmtDateTime(k.last_used_at) : "не использовался"}</TableCell>
                    <TableCell className="text-right">
                      {k.status === "ACTIVE" && (
                        <Button size="sm" variant="outline" className="h-7 text-xs"
                                onClick={() => setRevokeFor(k)}>
                          <Trash2 className="mr-1 h-3 w-3" /> Отозвать
                        </Button>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            {keys.length === 0 && <div className="py-6 text-center text-sm text-zinc-400">Ключей нет</div>}
          </CardContent>
        </Card>
      )}

      <Dialog open={createOpen} onOpenChange={setCreateOpen}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>Создать API-ключ</DialogTitle>
            <DialogDescription>Скоупы — коды прав RBAC (например project.read). Ключ получит только их.</DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <div className="space-y-1">
              <Label htmlFor="apikey-name">Название</Label>
              <Input id="apikey-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="Интеграция 1С" />
            </div>
            <div className="space-y-1">
              <Label>Скоупы (права RBAC)</Label>
              <div className="max-h-48 overflow-y-auto rounded-lg border p-2">
                {perms.length === 0 && <div className="text-xs text-zinc-400">Каталог прав недоступен</div>}
                {perms.map((p) => (
                  <label key={p.code} className="flex items-center gap-2 py-0.5 text-xs">
                    <input type="checkbox" checked={scopes.includes(p.code)} disabled={p.code.startsWith("admin.")}
                           onChange={(e) => setScopes((s) => e.target.checked ? [...s, p.code] : s.filter((x) => x !== p.code))} />
                    <span className="font-mono">{p.code}</span>
                    <span className="text-zinc-400">{p.name}{p.code.startsWith("admin.") ? " (запрещён для ключей)" : ""}</span>
                  </label>
                ))}
              </div>
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setCreateOpen(false)}>Отмена</Button>
            <Button disabled={busy || !name.trim()} onClick={createKey}>Создать</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Секрет показывается РОВНО ОДИН РАЗ */}
      <Dialog open={!!created} onOpenChange={(o) => !o && setCreated(null)}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>Ключ «{created?.name}» создан</DialogTitle>
            <DialogDescription>
              Скопируйте секрет сейчас: повторно он НЕ показывается (в БД хранится только sha256-хеш).
            </DialogDescription>
          </DialogHeader>
          <div className="rounded-lg border bg-zinc-50 p-3 font-mono text-xs break-all">{created?.key}</div>
          <DialogFooter>
            <CopyKeyButton value={created?.key ?? ""} />
            <Button variant="outline" onClick={() => setCreated(null)}>Я сохранил ключ</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={!!revokeFor} onOpenChange={(o) => !o && setRevokeFor(null)}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Отозвать ключ «{revokeFor?.name}»?</DialogTitle>
            <DialogDescription>Ключ перестанет проходить аутентификацию (status=REVOKED). Действие аудируется.</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setRevokeFor(null)}>Отмена</Button>
            <Button variant="destructive" disabled={busy} onClick={revokeKey}>Отозвать</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function CopyKeyButton({ value }: { value: string }) {
  const { toast } = useToast();
  return (
    <Button onClick={() => {
      navigator.clipboard?.writeText(value).then(
        () => toast({ title: "Секрет скопирован" }),
        () => toast({ title: "Не удалось скопировать", variant: "destructive" }),
      );
    }}>
      <Copy className="mr-1 h-3.5 w-3.5" /> Скопировать
    </Button>
  );
}

/* =========================== E2. Webhooks =========================== */

interface WebhookRow {
  id: string; url: string; events: string[]; description: string | null; status: string;
  has_secret: boolean; created_at: string;
  deliveries: { total: number; delivered: number; dead: number; pending: number; last_attempt_at: string | null };
}
interface WebhookDeliveryRow {
  id: string; event_id: string; event_type: string; status: string; attempts: number;
  response_code: number | null; error: string | null; last_attempt_at: string | null;
  next_retry_at: string | null; created_at: string;
}

const WEBHOOK_EVENT_SUGGESTIONS = [
  "PROJECT_CREATED", "RFQ_CREATED", "QUOTE_APPROVED", "DELIVERY_RECEIVED", "ISSUE_CREATED",
];

export function WebhooksTab({ me }: { me: Me }) {
  const { toast } = useToast();
  const canManage = can(me.permissions, "integration.manage");
  const [rows, setRows] = useState<WebhookRow[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [url, setUrl] = useState("");
  const [events, setEvents] = useState("");
  const [description, setDescription] = useState("");
  const [created, setCreated] = useState<{ secret: string; notice: string; id: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [deliveriesFor, setDeliveriesFor] = useState<WebhookRow | null>(null);
  const [confirmDeleteFor, setConfirmDeleteFor] = useState<WebhookRow | null>(null);

  const load = useCallback(() => {
    api<WebhookRow[]>("/webhooks").then((r) => { setRows(r); setErr(null); })
      .catch((e) => setErr(e instanceof Error ? e.message : "Ошибка загрузки"));
  }, []);
  useEffect(() => { load(); }, [load]);

  async function createWebhook() {
    setBusy(true);
    try {
      const evList = events.split(/[,\s]+/).map((s) => s.trim()).filter(Boolean);
      const res = await api<{ id: string; secret: string; secret_notice: string }>("/webhooks", {
        method: "POST", body: { url, events: evList, description: description || undefined },
      });
      setCreated({ secret: res.secret, notice: res.secret_notice, id: res.id });
      setCreateOpen(false);
      setUrl(""); setEvents(""); setDescription("");
      load();
    } catch (e) {
      toast({ title: "Не удалось создать webhook", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally { setBusy(false); }
  }

  async function toggleStatus(w: WebhookRow) {
    setBusy(true);
    try {
      await api(`/webhooks/${w.id}`, { method: "PATCH", body: { status: w.status === "ACTIVE" ? "PAUSED" : "ACTIVE" } });
      load();
    } catch (e) {
      toast({ title: "Не удалось изменить статус", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally { setBusy(false); }
  }

  async function testWebhook(w: WebhookRow) {
    setBusy(true);
    try {
      await api(`/webhooks/${w.id}/test`, { method: "POST" });
      toast({ title: "Тестовая отправка поставлена в очередь", description: "Журнал доставок покажет результат" });
      setDeliveriesFor(w);
    } catch (e) {
      toast({ title: "Тест не отправлен", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally { setBusy(false); }
  }

  async function deleteWebhook() {
    if (!confirmDeleteFor) return;
    setBusy(true);
    try {
      await api(`/webhooks/${confirmDeleteFor.id}`, { method: "DELETE" });
      setConfirmDeleteFor(null);
      load();
    } catch (e) {
      toast({ title: "Не удалось удалить", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally { setBusy(false); }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="flex items-center gap-2 text-lg font-semibold"><Webhook className="h-4 w-4" /> Исходящие webhooks</h2>
          <p className="text-sm text-zinc-500">
            Подписки на события; подпись HMAC X-MC-Signature; retry 1м/5м/15м/1ч/6ч, после 6 попыток — DEAD (ТЗ 12.45).
            SSRF-защита: приватные адреса запрещены.
          </p>
        </div>
        <div className="flex gap-2">
          <Button size="sm" variant="outline" onClick={load}><RefreshCw className="mr-1 h-3.5 w-3.5" /> Обновить</Button>
          {canManage && <Button size="sm" onClick={() => setCreateOpen(true)}><Plus className="mr-1 h-3.5 w-3.5" /> Создать</Button>}
        </div>
      </div>
      {err && <Alert variant="destructive"><AlertDescription>{err}</AlertDescription></Alert>}
      {!rows && !err && <Skeleton className="h-40" />}
      {rows && (
        <Card>
          <CardContent className="p-0">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>URL</TableHead>
                  <TableHead>События</TableHead>
                  <TableHead>Статус</TableHead>
                  <TableHead className="text-right">Доставки</TableHead>
                  <TableHead className="text-right">Действия</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((w) => (
                  <TableRow key={w.id}>
                    <TableCell className="max-w-xs">
                      <div className="truncate font-mono text-xs" title={w.url}>{w.url}</div>
                      {w.description && <div className="text-[10px] text-zinc-400">{w.description}</div>}
                    </TableCell>
                    <TableCell>
                      <div className="flex flex-wrap gap-1">
                        {(w.events ?? []).map((e) => <Badge key={e} variant="outline" className="text-[10px]">{e}</Badge>)}
                      </div>
                    </TableCell>
                    <TableCell><Badge variant="outline" className={toneBadge(w.status)}>{w.status}</Badge></TableCell>
                    <TableCell className="text-right text-xs">
                      <div>всего: {w.deliveries.total}</div>
                      <div className={cn("text-[10px]", w.deliveries.dead > 0 && "text-red-600")}>
                        доставлено {w.deliveries.delivered} · dead {w.deliveries.dead} · в очереди {w.deliveries.pending}
                      </div>
                    </TableCell>
                    <TableCell>
                      <div className="flex flex-wrap items-center justify-end gap-1">
                        <Button size="sm" variant="ghost" className="h-7 w-7 p-0" title="Журнал доставок"
                                aria-label="Журнал доставок" onClick={() => setDeliveriesFor(w)}>
                          <Eye className="h-3.5 w-3.5" />
                        </Button>
                        {canManage && (
                          <>
                            <Button size="sm" variant="outline" className="h-7 text-[11px]" disabled={busy}
                                    onClick={() => testWebhook(w)}>Тест</Button>
                            <Button size="sm" variant="outline" className="h-7 text-[11px]" disabled={busy}
                                    onClick={() => toggleStatus(w)}>
                              {w.status === "ACTIVE" ? "Пауза" : "Включить"}
                            </Button>
                            <Button size="sm" variant="ghost" className="h-7 w-7 p-0 text-red-600" title="Удалить"
                                    aria-label="Удалить endpoint" onClick={() => setConfirmDeleteFor(w)}>
                              <Trash2 className="h-3.5 w-3.5" />
                            </Button>
                          </>
                        )}
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            {rows.length === 0 && <div className="py-6 text-center text-sm text-zinc-400">Endpoints не настроены</div>}
          </CardContent>
        </Card>
      )}

      <Dialog open={createOpen} onOpenChange={setCreateOpen}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>Создать webhook endpoint</DialogTitle>
            <DialogDescription>URL должен быть публичным (SSRF-защита). Секрет генерируется автоматически.</DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <div className="space-y-1">
              <Label htmlFor="wh-url">URL</Label>
              <Input id="wh-url" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://example.com/hook" />
            </div>
            <div className="space-y-1">
              <Label htmlFor="wh-events">События (через запятую или *)</Label>
              <Input id="wh-events" value={events} onChange={(e) => setEvents(e.target.value)}
                     placeholder="* или PROJECT_CREATED, ISSUE_CREATED" />
              <div className="flex flex-wrap gap-1">
                {WEBHOOK_EVENT_SUGGESTIONS.map((ev) => (
                  <button key={ev} type="button"
                          className="rounded-full border bg-zinc-50 px-2 py-0.5 text-[10px] text-zinc-600 hover:bg-zinc-100"
                          onClick={() => setEvents((v) => v ? `${v}, ${ev}` : ev)}>
                    + {ev}
                  </button>
                ))}
              </div>
            </div>
            <div className="space-y-1">
              <Label htmlFor="wh-desc">Описание</Label>
              <Input id="wh-desc" value={description} onChange={(e) => setDescription(e.target.value)} />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setCreateOpen(false)}>Отмена</Button>
            <Button disabled={busy || !url.trim() || !events.trim()} onClick={createWebhook}>Создать</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={!!created} onOpenChange={(o) => !o && setCreated(null)}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>Webhook создан</DialogTitle>
            <DialogDescription>{created?.notice}</DialogDescription>
          </DialogHeader>
          <div className="rounded-lg border bg-zinc-50 p-3 font-mono text-xs break-all">{created?.secret}</div>
          <DialogFooter>
            <CopyKeyButton value={created?.secret ?? ""} />
            <Button variant="outline" onClick={() => setCreated(null)}>Я сохранил секрет</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <WebhookDeliveriesDialog key={deliveriesFor?.id ?? "none"} row={deliveriesFor} onClose={() => setDeliveriesFor(null)} canManage={canManage} />

      <Dialog open={!!confirmDeleteFor} onOpenChange={(o) => !o && setConfirmDeleteFor(null)}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Удалить webhook?</DialogTitle>
            <DialogDescription>Endpoint и его доставки будут удалены. Действие не восстановимо.</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirmDeleteFor(null)}>Отмена</Button>
            <Button variant="destructive" disabled={busy} onClick={deleteWebhook}>Удалить</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function WebhookDeliveriesDialog({ row, onClose, canManage }: {
  row: WebhookRow | null; onClose: () => void; canManage: boolean;
}) {
  const { toast } = useToast();
  const [rows, setRows] = useState<WebhookDeliveryRow[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const load = useCallback(() => {
    if (!row) return;
    api<WebhookDeliveryRow[]>(`/webhooks/${row.id}/deliveries`)
      .then((r) => setRows(r))
      .catch((e) => setErr(e instanceof Error ? e.message : "Ошибка загрузки журнала"));
  }, [row]);
  useEffect(() => { load(); }, [load]);

  async function redeliver(d: WebhookDeliveryRow) {
    if (!row) return;
    setBusyId(d.id);
    try {
      await api(`/webhooks/${row.id}/deliveries/${d.id}/redeliver`, { method: "POST" });
      toast({ title: "Повторная доставка поставлена в очередь" });
      load();
    } catch (e) {
      toast({ title: "Не удалось переотправить", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally { setBusyId(null); }
  }

  return (
    <Dialog open={!!row} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-3xl">
        <DialogHeader>
          <DialogTitle>Журнал доставок</DialogTitle>
          <DialogDescription className="truncate font-mono text-xs">{row?.url}</DialogDescription>
        </DialogHeader>
        {err && <Alert variant="destructive"><AlertDescription>{err}</AlertDescription></Alert>}
        {!rows && !err && <Skeleton className="h-40" />}
        {rows && (
          <div className="max-h-96 overflow-y-auto">
            <Table>
              <TableHeader className="sticky top-0 bg-white">
                <TableRow>
                  <TableHead>Событие</TableHead>
                  <TableHead>Статус</TableHead>
                  <TableHead className="text-right">Попытки</TableHead>
                  <TableHead className="text-right">Код</TableHead>
                  <TableHead>Ошибка / последняя попытка</TableHead>
                  {canManage && <TableHead />}
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((d) => (
                  <TableRow key={d.id}>
                    <TableCell className="text-xs">{d.event_type}</TableCell>
                    <TableCell>
                      <Badge variant="outline" className={cn("text-[10px]",
                        d.status === "DELIVERED" && "border-emerald-200 bg-emerald-50 text-emerald-700",
                        (d.status === "DEAD" || d.status === "FAILED") && "border-red-200 bg-red-50 text-red-700",
                        d.status === "RETRYING" && "border-amber-200 bg-amber-50 text-amber-700")}>
                        {d.status}
                      </Badge>
                    </TableCell>
                    <TableCell className="text-right text-xs">{d.attempts}</TableCell>
                    <TableCell className="text-right text-xs">{d.response_code ?? "—"}</TableCell>
                    <TableCell className="text-xs">
                      {d.error && <div className="text-red-600">{d.error}</div>}
                      <div className="text-zinc-400">{d.last_attempt_at ? fmtDateTime(d.last_attempt_at) : "—"}</div>
                    </TableCell>
                    {canManage && (
                      <TableCell className="text-right">
                        {(d.status === "DEAD" || d.status === "FAILED") && (
                          <Button size="sm" variant="outline" className="h-7 text-[11px]" disabled={busyId === d.id}
                                  onClick={() => redeliver(d)} title="Повторная доставка (аудируется)">
                            <RotateCcw className="mr-1 h-3 w-3" /> Повтор
                          </Button>
                        )}
                      </TableCell>
                    )}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            {rows.length === 0 && <div className="py-6 text-center text-sm text-zinc-400">Доставок ещё не было</div>}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

/* =========================== E3. Prompt Registry =========================== */

interface PromptVersion {
  version_number: number; status: string; model_policy: string;
  system_prompt_preview: string; created_at: string;
}
interface PromptRow {
  id: string; name: string; description: string; status: string; versions: PromptVersion[];
}

export function PromptsTab({ me }: { me: Me }) {
  const { toast } = useToast();
  const canManage = can(me.permissions, "admin.ai");
  const [rows, setRows] = useState<PromptRow[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [systemPrompt, setSystemPrompt] = useState("");
  const [busy, setBusy] = useState(false);
  const [expanded, setExpanded] = useState<string | null>(null);

  const load = useCallback(() => {
    api<PromptRow[]>("/ai/prompts").then((r) => { setRows(r); setErr(null); })
      .catch((e) => setErr(e instanceof Error ? e.message : "Ошибка загрузки"));
  }, []);
  useEffect(() => { load(); }, [load]);

  if (!canManage) {
    return <HonestNoAccess text="Prompt Registry требует права admin.ai." />;
  }

  async function createPrompt() {
    setBusy(true);
    try {
      await api("/ai/prompts", { method: "POST", body: { name, description, system_prompt: systemPrompt } });
      setCreateOpen(false); setName(""); setDescription(""); setSystemPrompt("");
      toast({ title: "Промпт создан (версия 1, DRAFT)", description: "Активируйте версию, чтобы она влияла на агентов" });
      load();
    } catch (e) {
      toast({ title: "Не удалось создать промпт", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally { setBusy(false); }
  }

  async function addVersion(p: PromptRow) {
    setBusy(true);
    try {
      const next = Math.max(...p.versions.map((v) => v.version_number), 0) + 1;
      await api(`/ai/prompts/${p.id}/versions`, { method: "POST", body: { system_prompt: systemPrompt || p.versions[p.versions.length - 1]?.system_prompt_preview } });
      toast({ title: `Добавлена версия ${next} (DRAFT)` });
      setSystemPrompt("");
      load();
    } catch (e) {
      toast({ title: "Не удалось добавить версию", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally { setBusy(false); }
  }

  async function activate(p: PromptRow, versionNumber: number) {
    setBusy(true);
    try {
      await api(`/ai/prompts/${p.id}/versions/${versionNumber}/activate`, { method: "POST" });
      toast({ title: `Версия ${versionNumber} активна`, description: "Изменение зафиксировано в аудите" });
      load();
    } catch (e) {
      toast({ title: "Не удалось активировать", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally { setBusy(false); }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-lg font-semibold">Prompt Registry</h2>
          <p className="text-sm text-zinc-500">
            Промпты не заменяются — только версии (ТЗ 7.43-7.44). Активация влияет на работающих агентов и пишется в аудит.
          </p>
        </div>
        <div className="flex gap-2">
          <Button size="sm" variant="outline" onClick={load}><RefreshCw className="mr-1 h-3.5 w-3.5" /> Обновить</Button>
          <Button size="sm" onClick={() => setCreateOpen(true)}><Plus className="mr-1 h-3.5 w-3.5" /> Новый промпт</Button>
        </div>
      </div>
      {err && <Alert variant="destructive"><AlertDescription>{err}</AlertDescription></Alert>}
      {!rows && !err && <Skeleton className="h-40" />}
      {rows && rows.length === 0 && (
        <Alert><AlertDescription className="text-sm">Промптов в реестре нет — агенты используют системные промпты кода.</AlertDescription></Alert>
      )}
      {rows && rows.map((p) => {
        const activeVersion = p.versions.find((v) => v.status === "ACTIVE");
        return (
          <Card key={p.id}>
            <CardHeader className="pb-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle className="text-sm font-semibold">{p.name}</CardTitle>
                  <CardDescription>{p.description || "—"} · активна версия: {activeVersion?.version_number ?? "нет"}</CardDescription>
                </div>
                <Button size="sm" variant="ghost" onClick={() => setExpanded(expanded === p.id ? null : p.id)}>
                  {expanded === p.id ? "Свернуть" : `Версии (${p.versions.length})`}
                </Button>
              </div>
            </CardHeader>
            {expanded === p.id && (
              <CardContent className="space-y-2">
                {p.versions.map((v) => (
                  <div key={v.version_number} className="rounded-lg border p-2 text-xs">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge variant="outline" className="text-[10px]">v{v.version_number}</Badge>
                      <Badge variant="outline" className={cn("text-[10px]", toneBadge(v.status))}>{v.status}</Badge>
                      <span className="text-zinc-400">{v.model_policy} · {fmtDateTime(v.created_at)}</span>
                      {v.status !== "ACTIVE" && (
                        <Button size="sm" variant="outline" className="ml-auto h-6 text-[11px]" disabled={busy}
                                onClick={() => activate(p, v.version_number)}>
                          Активировать
                        </Button>
                      )}
                    </div>
                    <div className="mt-1 whitespace-pre-wrap font-mono text-[10px] text-zinc-500">{v.system_prompt_preview}…</div>
                  </div>
                ))}
                <div className="flex gap-2">
                  <Textarea value={systemPrompt} onChange={(e) => setSystemPrompt(e.target.value)}
                            placeholder="Новый текст system prompt для следующей версии…" className="min-h-16 text-xs" />
                  <Button size="sm" variant="outline" disabled={busy || !systemPrompt.trim()}
                          onClick={() => addVersion(p)}>Добавить версию</Button>
                </div>
              </CardContent>
            )}
          </Card>
        );
      })}

      <Dialog open={createOpen} onOpenChange={setCreateOpen}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>Новый промпт</DialogTitle>
            <DialogDescription>Создаётся версия 1 в статусе DRAFT; активация — отдельным действием.</DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <div className="space-y-1">
              <Label htmlFor="p-name">Имя (уникальное)</Label>
              <Input id="p-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="rfq_extraction" />
            </div>
            <div className="space-y-1">
              <Label htmlFor="p-desc">Описание</Label>
              <Input id="p-desc" value={description} onChange={(e) => setDescription(e.target.value)} />
            </div>
            <div className="space-y-1">
              <Label htmlFor="p-text">System prompt</Label>
              <Textarea id="p-text" value={systemPrompt} onChange={(e) => setSystemPrompt(e.target.value)} className="min-h-32 text-xs" />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setCreateOpen(false)}>Отмена</Button>
            <Button disabled={busy || !name.trim() || !systemPrompt.trim()} onClick={createPrompt}>Создать</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

/* =========================== E4. AI Evaluation =========================== */

interface GoldenCaseRow {
  id: string; agent_code: string; task_type: string; input_context: Record<string, unknown>;
  expected: { path: string; op: string; value?: unknown }[]; notes: string | null; created_at: string;
}
interface EvalRunResult {
  agent_code: string; run_id: string; cases_total: number;
  score: { passed: number; total: number; percent: number };
  per_case: { case_id: string; task_id: string | null; entity_id: string | null; status: string;
              passed: boolean; checks: { path: string; op: string; passed: boolean; expected?: unknown; actual?: unknown }[];
              error: string | null }[];
}

export function EvaluationTab({ me }: { me: Me }) {
  const { toast } = useToast();
  const canRun = can(me.permissions, "ai.run");
  const [cases, setCases] = useState<GoldenCaseRow[] | null>(null);
  const [runs, setRuns] = useState<{ id: string; agent_code: string; cases_total: number; cases_passed: number;
                                     score_percent: number; trigger: string; created_at: string }[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [agentFilter, setAgentFilter] = useState<string>("ALL");
  const [runAgent, setRunAgent] = useState<string>("");
  const [running, setRunning] = useState(false);
  const [lastResult, setLastResult] = useState<EvalRunResult | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [busyGuard, setBusyGuard] = useState(false);
  const [ncAgent, setNcAgent] = useState("");
  const [ncEntity, setNcEntity] = useState("");
  const [ncExpected, setNcExpected] = useState('[{"path": "answer", "op": "nonempty"}]');
  const [ncNotes, setNcNotes] = useState("");

  const load = useCallback(() => {
    const q = agentFilter === "ALL" ? "" : `?agent_code=${agentFilter}`;
    api<GoldenCaseRow[]>(`/ai/evaluation/cases${q}`).then((r) => { setCases(r); setErr(null); })
      .catch((e) => setErr(e instanceof Error ? e.message : "Ошибка загрузки кейсов"));
    api<typeof runs>("/ai/evaluation/runs?limit=20").then(setRuns).catch(() => setRuns([]));
  }, [agentFilter]);
  useEffect(() => { if (canRun) load(); }, [canRun, load]);

  if (!canRun) {
    return <HonestNoAccess text="AI Evaluation требует права ai.run." />;
  }

  async function runEvaluation() {
    if (!runAgent) return;
    setRunning(true);
    setLastResult(null);
    try {
      const res = await api<EvalRunResult>("/ai/evaluation/run", { method: "POST", body: { agent_code: runAgent } });
      setLastResult(res);
      toast({ title: `Прогон завершён: ${res.score.passed}/${res.score.total}`,
              description: `Качество ${res.score.percent}%` });
      load();
    } catch (e) {
      toast({ title: "Прогон не выполнен", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally { setRunning(false); }
  }

  async function createCase() {
    setBusyGuard(true);
    try {
      let expected: unknown;
      try { expected = JSON.parse(ncExpected); } catch { throw new Error("expected — некорректный JSON"); }
      await api("/ai/evaluation/cases", {
        method: "POST",
        body: { agent_code: ncAgent, input_context: { entity_id: ncEntity }, expected, notes: ncNotes || undefined },
      });
      setCreateOpen(false); setNcEntity(""); setNcNotes("");
      toast({ title: "Golden-кейс создан" });
      load();
    } catch (e) {
      toast({ title: "Кейс не создан", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally { setBusyGuard(false); }
  }

  async function deleteCase(c: GoldenCaseRow) {
    setBusyGuard(true);
    try {
      await api(`/ai/evaluation/cases/${c.id}`, { method: "DELETE" });
      load();
    } catch (e) {
      toast({ title: "Не удалось удалить кейс", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally { setBusyGuard(false); }
  }

  const agents = Array.from(new Set([...(cases ?? []).map((c) => c.agent_code), ...(runs ?? []).map((r) => r.agent_code)]));

  return (
    <div className="space-y-4">
      <div>
        <h2 className="text-lg font-semibold">AI Evaluation (golden dataset)</h2>
        <p className="text-sm text-zinc-500">
          Качество подтверждается фактическими прогонами, а не наличием кейсов (ТЗ 7.45, 11.47-11.49).
          Регрессия сравнивается с историей прогонов.
        </p>
      </div>
      {err && <Alert variant="destructive"><AlertDescription>{err}</AlertDescription></Alert>}

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-sm">Запуск оценки</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-wrap items-end gap-3">
          <div className="space-y-1">
            <Label className="text-xs">Агент</Label>
            <Select value={runAgent} onValueChange={setRunAgent}>
              <SelectTrigger className="h-8 w-64"><SelectValue placeholder="Выберите агента" /></SelectTrigger>
              <SelectContent>
                {agents.length === 0 && <SelectItem value="__none" disabled>Кейсов пока нет</SelectItem>}
                {agents.map((a) => <SelectItem key={a} value={a}>{a}</SelectItem>)}
              </SelectContent>
            </Select>
          </div>
          <Button size="sm" disabled={running || !runAgent} onClick={runEvaluation}>
            <Play className="mr-1 h-3.5 w-3.5" /> {running ? "Выполняется…" : "Запустить прогон"}
          </Button>
          <Button size="sm" variant="outline" onClick={() => setCreateOpen(true)}>
            <Plus className="mr-1 h-3.5 w-3.5" /> Добавить кейс
          </Button>
        </CardContent>
      </Card>

      {lastResult && (
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">
              Результат прогона: {lastResult.agent_code} — {lastResult.score.passed}/{lastResult.score.total}
              <Badge variant="outline" className={cn("ml-2",
                lastResult.score.percent >= 90 ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                  : lastResult.score.percent >= 70 ? "border-amber-200 bg-amber-50 text-amber-700"
                    : "border-red-200 bg-red-50 text-red-700")}>
                {lastResult.score.percent}%
              </Badge>
            </CardTitle>
            <CardDescription>Детали по кейсам с проверками expected/actual</CardDescription>
          </CardHeader>
          <CardContent className="max-h-80 space-y-2 overflow-y-auto">
            {lastResult.per_case.map((c) => (
              <div key={c.case_id} className={cn("rounded-lg border p-2 text-xs",
                c.passed ? "border-emerald-200 bg-emerald-50" : "border-red-200 bg-red-50")}>
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant="outline" className="text-[10px]">{c.passed ? "PASS" : "FAIL"}</Badge>
                  <span className="font-mono">{c.case_id.slice(0, 8)}</span>
                  <span className="text-zinc-400">entity: {c.entity_id ?? "—"}</span>
                  {c.task_id && <span className="text-zinc-400">task: {c.task_id.slice(0, 8)}</span>}
                </div>
                {c.error && <div className="mt-1 text-red-600">{c.error}</div>}
                <ul className="mt-1 space-y-0.5">
                  {c.checks.map((chk, i) => (
                    <li key={i}>
                      {chk.passed ? "✓" : "✗"} {chk.path} [{chk.op}]
                      {!chk.passed && <span className="text-zinc-500"> — ожидалось: {JSON.stringify(chk.expected ?? "")}, получено: {JSON.stringify(chk.actual ?? "")}</span>}
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </CardContent>
        </Card>
      )}

      <Card>
        <CardHeader className="flex-row items-center justify-between pb-2">
          <CardTitle className="text-sm">Golden-кейсы</CardTitle>
          <Select value={agentFilter} onValueChange={setAgentFilter}>
            <SelectTrigger className="h-8 w-52"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="ALL">Все агенты</SelectItem>
              {agents.map((a) => <SelectItem key={a} value={a}>{a}</SelectItem>)}
            </SelectContent>
          </Select>
        </CardHeader>
        <CardContent className="p-0">
          {!cases && !err && <div className="p-4"><Skeleton className="h-24" /></div>}
          {cases && (
            <div className="max-h-64 overflow-y-auto">
              <Table>
                <TableHeader className="sticky top-0 bg-white">
                  <TableRow>
                    <TableHead>Агент</TableHead>
                    <TableHead>entity_id</TableHead>
                    <TableHead>Проверки</TableHead>
                    <TableHead />
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {cases.map((c) => (
                    <TableRow key={c.id}>
                      <TableCell className="text-xs font-medium">{c.agent_code}</TableCell>
                      <TableCell className="font-mono text-[10px]">{String((c.input_context ?? {}).entity_id ?? "—").slice(0, 12)}…</TableCell>
                      <TableCell className="text-xs">
                        {(c.expected ?? []).map((e, i) => (
                          <Badge key={i} variant="outline" className="mr-1 text-[10px]">{e.path}:{e.op}</Badge>
                        ))}
                      </TableCell>
                      <TableCell className="text-right">
                        <Button size="sm" variant="ghost" className="h-7 w-7 p-0 text-red-600" aria-label="Удалить кейс"
                                onClick={() => deleteCase(c)}><Trash2 className="h-3.5 w-3.5" /></Button>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              {cases.length === 0 && <div className="py-6 text-center text-sm text-zinc-400">Кейсов нет — добавьте golden-кейсы</div>}
            </div>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-sm">История прогонов (тренд / регрессии)</CardTitle>
        </CardHeader>
        <CardContent className="p-0">
          {runs && (
            <div className="max-h-64 overflow-y-auto">
              <Table>
                <TableHeader className="sticky top-0 bg-white">
                  <TableRow>
                    <TableHead>Дата</TableHead>
                    <TableHead>Агент</TableHead>
                    <TableHead className="text-right">Кейсы</TableHead>
                    <TableHead className="text-right">Score</TableHead>
                    <TableHead>Триггер</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {runs.map((r) => (
                    <TableRow key={r.id}>
                      <TableCell className="text-xs">{fmtDateTime(r.created_at)}</TableCell>
                      <TableCell className="text-xs font-medium">{r.agent_code}</TableCell>
                      <TableCell className="text-right text-xs">{r.cases_passed}/{r.cases_total}</TableCell>
                      <TableCell className={cn("text-right text-xs font-semibold",
                        r.score_percent >= 90 ? "text-emerald-600" : r.score_percent >= 70 ? "text-amber-600" : "text-red-600")}>
                        {r.score_percent}%
                      </TableCell>
                      <TableCell className="text-xs text-zinc-400">{r.trigger}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              {runs.length === 0 && <div className="py-6 text-center text-sm text-zinc-400">Прогонов не было — качество не заявляется</div>}
            </div>
          )}
        </CardContent>
      </Card>

      <Dialog open={createOpen} onOpenChange={setCreateOpen}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>Новый golden-кейс</DialogTitle>
            <DialogDescription>
              input_context.entity_id — реальный id сущности организации; expected — JSON-список проверок.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <div className="space-y-1">
              <Label>Агент</Label>
              <Select value={ncAgent} onValueChange={setNcAgent}>
                <SelectTrigger className="w-full"><SelectValue placeholder="Выберите агента" /></SelectTrigger>
                <SelectContent>
                  {agents.map((a) => <SelectItem key={a} value={a}>{a}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1">
              <Label htmlFor="gc-entity">entity_id</Label>
              <Input id="gc-entity" value={ncEntity} onChange={(e) => setNcEntity(e.target.value)} placeholder="id RFQ/договора/поставки…" />
            </div>
            <div className="space-y-1">
              <Label htmlFor="gc-exp">Expected (JSON)</Label>
              <Textarea id="gc-exp" value={ncExpected} onChange={(e) => setNcExpected(e.target.value)} className="font-mono text-xs" />
            </div>
            <div className="space-y-1">
              <Label htmlFor="gc-notes">Заметки</Label>
              <Input id="gc-notes" value={ncNotes} onChange={(e) => setNcNotes(e.target.value)} />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setCreateOpen(false)}>Отмена</Button>
            <Button disabled={busyGuard || !ncAgent || !ncEntity.trim()} onClick={createCase}>Создать</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

/* =========================== E5. Журнал интеграций =========================== */

interface IntegrationEventRow {
  id: string; direction: string; event_type: string; external_id: string | null;
  status: string; retries: number; error: string | null; created_at: string; processed_at: string | null;
}

/** Журнал обменов конкретной интеграции (ТЗ 8.53, 12.82) — переиспользуется в IntegrationsTab. */
export function IntegrationJournal({ integrationId, integrationName }: {
  integrationId: string; integrationName?: string;
}) {
  const [rows, setRows] = useState<IntegrationEventRow[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let alive = true;
    api<IntegrationEventRow[]>(`/integrations/${integrationId}/events?limit=30`)
      .then((r) => { if (alive) { setRows(r); setErr(null); } })
      .catch((e) => { if (alive) setErr(e instanceof Error ? e.message : "Журнал недоступен"); });
    return () => { alive = false; };
  }, [integrationId, retry]);

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <div className="text-xs font-semibold text-zinc-500">
          Журнал обменов{integrationName ? ` — ${integrationName}` : ""} (последние 30)
        </div>
        <Button size="sm" variant="ghost" className="h-6 text-[11px]" onClick={() => setRetry((n) => n + 1)}>
          <RefreshCw className="mr-1 h-3 w-3" /> Обновить
        </Button>
      </div>
      {err && <div className="text-xs text-zinc-400">{err}</div>}
      {!rows && !err && <Skeleton className="h-16" />}
      {rows && (rows.length === 0
        ? <div className="text-xs text-zinc-400">Обменов ещё не было (test/sync появятся в журнале)</div>
        : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Дата</TableHead>
                <TableHead>Направление</TableHead>
                <TableHead>Событие</TableHead>
                <TableHead>Статус</TableHead>
                <TableHead className="text-right">Повторы</TableHead>
                <TableHead>Ошибка</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((ev) => (
                <TableRow key={ev.id}>
                  <TableCell className="whitespace-nowrap text-xs">{fmtDateTime(ev.created_at)}</TableCell>
                  <TableCell className="text-xs">{ev.direction}</TableCell>
                  <TableCell className="text-xs">{ev.event_type}</TableCell>
                  <TableCell>
                    <Badge variant="outline" className={cn("text-[10px]", toneBadge(ev.status))}>{ev.status}</Badge>
                  </TableCell>
                  <TableCell className="text-right text-xs">{ev.retries}</TableCell>
                  <TableCell className="max-w-xs truncate text-xs text-red-600" title={ev.error ?? ""}>{ev.error ?? "—"}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        ))}
    </div>
  );
}

function HonestNoAccess({ text }: { text: string }) {
  return (
    <div className="rounded-xl border border-amber-200 bg-amber-50 p-6 text-center">
      <p className="text-sm font-medium text-amber-800">Раздел недоступен</p>
      <p className="mt-1 text-xs text-amber-700">{text}</p>
    </div>
  );
}
