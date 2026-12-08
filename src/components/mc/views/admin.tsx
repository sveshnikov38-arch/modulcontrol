"use client";

/**
 * Настройки и администрирование.
 * Запрос 12: вкладка «Тариф» (пробный период/подписки), управление сотрудниками
 * (доступ по ID компании + логину, отзыв доступа) и гибкие роли с матрицей прав.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle, AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { api, apiList, can, type Me } from "@/lib/mc-api";
import { fmtDateTime, fmtMoney, fmtNum, statusLabel } from "@/lib/mc-format";
import { aiSourceLabel, useAiProvider } from "@/hooks/use-ai-provider";
import { BillingDialog, BillingPanel, UpgradeNote } from "@/components/mc/billing";
import { MfaSetupDialog } from "@/components/mc/mfa-setup-dialog";
import { cn } from "@/lib/utils";
import {
  Bell, BookOpen, Bot, Boxes, Building2, Check, Copy, Crown, Database, Flag, KeyRound, ListChecks, Loader2, Mail,
  Network, Play, PlugZap, Plus, Puzzle, RefreshCw, ScrollText, ShieldAlert, ShieldCheck, Trash2, UserPlus, Users, Workflow,
} from "lucide-react";
import { toneBadge } from "./dashboard";
import { useToast } from "@/hooks/use-toast";

/* ---------- Типы ---------- */

interface UserRow {
  id: string;
  email: string;
  username: string | null;
  first_name: string;
  last_name: string;
  status: string;
  last_login_at: string | null;
  roles: { id: string; name: string }[];
}

interface RoleRow {
  id: string;
  name: string;
  description: string;
  is_system: boolean;
  permissions: string[];
  users_count: number;
}

interface PermissionRow {
  code: string;
  name: string;
  group: string;
}

interface RuleRow {
  id: string; name: string; scope: string; entity_type: string; status: string;
  priority: number; condition: Record<string, unknown>; action: Record<string, unknown>;
}
interface WorkflowRow {
  entity_type: string; initial: string; transitions: Record<string, string[]>;
}
interface FlagRow {
  id: string; code: string; enabled: boolean; description: string | null;
}
interface IntegrationRow {
  id: string; provider: string; name: string; status: string; type: string;
  sandbox: boolean; health: string; last_sync_at: string | null;
  has_credentials: boolean; last_error: string | null;
  auto_sync_minutes?: number | null;
  is_stale?: boolean;
}
interface ProviderFieldMeta {
  key: string; label: string; required: boolean; secret: boolean;
  placeholder: string; hint: string;
}
interface ProviderMeta {
  provider: string; name: string; type: string; description: string;
  sync_target: string; sync_label: string; instructions: string;
  fields: ProviderFieldMeta[];
}
interface AuditRow {
  id: string; actor_type: string; entity_type: string; entity_id: string; action: string;
  source: string; created_at: string;
}
interface AiRunsInfo {
  runs: { id: string; agent: string | null; provider: string; model: string; status: string; tokens: number; cost: number | null; latency_ms: number | null; prompt_name?: string | null; prompt_version?: number | null }[];
  total_cost: number;
  cost_by_agent: Record<string, number>;
}

/** Человекочитаемые названия типов сущностей workflows (ТЗ 16 ч.1). */
const ENTITY_TYPE_LABELS: Record<string, string> = {
  LEAD: "Лид", RFQ: "RFQ", QUOTE: "КП", CONTRACT: "Договор", PROJECT: "Проект",
  CHANGE_REQUEST: "Изменение", PROCUREMENT_REQUEST: "Закупка", PURCHASE_ORDER: "Заказ",
  DELIVERY: "Поставка", WORK_PACKAGE: "Пакет работ", ISSUE: "Проблема", RISK: "Риск",
};

const PERMISSION_GROUP_LABELS: Record<string, string> = {
  project: "Проекты", lead: "Лиды", rfq: "RFQ", requirement: "Требования", quote: "КП",
  contract: "Договоры", specification: "Спецификации", change: "Изменения",
  procurement: "Закупки", supply: "Поставки", warehouse: "Склад", execution: "Исполнение",
  finance: "Финансы", issue: "Проблемы", risk: "Риски", document: "Документы",
  equipment: "Оборудование", client: "Клиенты", supplier: "Поставщики",
  ai: "AI", analytics: "Аналитика", search: "Поиск", knowledge: "База знаний",
  rules: "Правила", workflow: "Workflows", export: "Экспорт", import: "Импорт",
  integration: "Интеграции", webhook: "Webhooks", admin: "Администрирование", task: "Задачи",
};

export function AdminView({ me, onRefresh }: { me: Me; onRefresh?: () => void }) {
  const canManageUsers = can(me.permissions, "admin.users");
  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Настройки и администрирование</h1>
        <p className="text-sm text-zinc-500">Тариф, организация, сотрудники, роли, правила, workflows, интеграции, флаги, аудит, безопасность и AI governance</p>
      </div>
      <Tabs defaultValue={canManageUsers ? "tariff" : "rules"} className="space-y-4">
        <TabsList className="flex h-auto flex-wrap justify-start gap-1">
          {canManageUsers && (
            <TabsTrigger value="tariff"><Crown className="mr-1 h-3.5 w-3.5" /> Тариф</TabsTrigger>
          )}
          {canManageUsers && (
            <TabsTrigger value="users"><Users className="mr-1 h-3.5 w-3.5" /> Пользователи</TabsTrigger>
          )}
          {canManageUsers && (
            <TabsTrigger value="roles"><ShieldCheck className="mr-1 h-3.5 w-3.5" /> Роли</TabsTrigger>
          )}
          <TabsTrigger value="organization"><Building2 className="mr-1 h-3.5 w-3.5" /> Организация</TabsTrigger>
          <TabsTrigger value="holding"><Network className="mr-1 h-3.5 w-3.5" /> Холдинг</TabsTrigger>
          <TabsTrigger value="industry"><Boxes className="mr-1 h-3.5 w-3.5" /> Отрасль</TabsTrigger>
          <TabsTrigger value="rules"><ScrollText className="mr-1 h-3.5 w-3.5" /> Правила</TabsTrigger>
          <TabsTrigger value="workflows"><Workflow className="mr-1 h-3.5 w-3.5" /> Workflows</TabsTrigger>
          <TabsTrigger value="integrations"><Database className="mr-1 h-3.5 w-3.5" /> Интеграции</TabsTrigger>
          <TabsTrigger value="channels"><Bell className="mr-1 h-3.5 w-3.5" /> Каналы уведомлений</TabsTrigger>
          <TabsTrigger value="knowledge"><BookOpen className="mr-1 h-3.5 w-3.5" /> Знания</TabsTrigger>
          <TabsTrigger value="jobs"><ListChecks className="mr-1 h-3.5 w-3.5" /> Задания</TabsTrigger>
          <TabsTrigger value="mail"><Mail className="mr-1 h-3.5 w-3.5" /> Почта</TabsTrigger>
          <TabsTrigger value="flags"><Flag className="mr-1 h-3.5 w-3.5" /> Флаги</TabsTrigger>
          <TabsTrigger value="ai"><Bot className="mr-1 h-3.5 w-3.5" /> AI Governance</TabsTrigger>
          <TabsTrigger value="audit"><Puzzle className="mr-1 h-3.5 w-3.5" /> Аудит</TabsTrigger>
          <TabsTrigger value="security"><ShieldAlert className="mr-1 h-3.5 w-3.5" /> Безопасность</TabsTrigger>
        </TabsList>
        {canManageUsers && <TabsContent value="tariff"><BillingPanel me={me} onChanged={onRefresh} /></TabsContent>}
        {canManageUsers && <TabsContent value="users"><UsersTab me={me} /></TabsContent>}
        {canManageUsers && <TabsContent value="roles"><RolesTab me={me} /></TabsContent>}
        <TabsContent value="organization"><OrgTab me={me} onRefresh={onRefresh} /></TabsContent>
        <TabsContent value="holding"><HoldingTab me={me} /></TabsContent>
        <TabsContent value="industry"><IndustriesTab me={me} /></TabsContent>
        <TabsContent value="rules"><RulesTab /></TabsContent>
        <TabsContent value="workflows"><WorkflowsTab /></TabsContent>
        <TabsContent value="integrations"><IntegrationsTab me={me} /></TabsContent>
        <TabsContent value="channels"><NotificationChannelsTab me={me} /></TabsContent>
        <TabsContent value="knowledge"><KnowledgeTab me={me} /></TabsContent>
        <TabsContent value="jobs"><JobsTab me={me} /></TabsContent>
        <TabsContent value="mail"><MailTab me={me} /></TabsContent>
        <TabsContent value="flags"><FlagsTab me={me} /></TabsContent>
        <TabsContent value="ai"><AiTab me={me} /></TabsContent>
        <TabsContent value="audit"><AuditTab /></TabsContent>
        <TabsContent value="security"><SecurityTab me={me} /></TabsContent>
      </Tabs>
    </div>
  );
}

/* ================= Пользователи / сотрудники (запрос 12.2) ================= */

function useCopy() {
  const { toast } = useToast();
  return useCallback((text: string, label = "Скопировано") => {
    navigator.clipboard?.writeText(text).then(
      () => toast({ title: label, description: text }),
      () => toast({ title: "Не удалось скопировать", variant: "destructive" }),
    );
  }, [toast]);
}

function UsersTab({ me }: { me: Me }) {
  const { toast } = useToast();
  const copy = useCopy();
  const [users, setUsers] = useState<UserRow[] | null>(null);
  const [roles, setRoles] = useState<RoleRow[] | null>(null);
  const [inviteOpen, setInviteOpen] = useState(false);
  const [created, setCreated] = useState<{ username: string; password: string; company_code: string } | null>(null);

  const orgCode = me.organization.org_code ?? "";
  const canWrite = can(me.permissions, "admin.users"); // endpoint требует admin.users на запись

  const load = useCallback(() => {
    api<UserRow[]>("/users").then(setUsers).catch(() => setUsers([]));
    api<RoleRow[]>("/roles").then(setRoles).catch(() => setRoles([]));
  }, []);
  useEffect(() => { load(); }, [load]);

  async function patchUser(id: string, body: Record<string, unknown>, okMsg: string) {
    try {
      await api(`/users/${id}`, { method: "PATCH", body });
      toast({ title: okMsg });
      load();
    } catch (e) {
      toast({ title: "Ошибка", description: e instanceof Error ? e.message : "Не удалось изменить", variant: "destructive" });
    }
  }

  async function removeUser(u: UserRow) {
    try {
      await api(`/users/${u.id}`, { method: "DELETE" });
      toast({ title: "Доступ отозван", description: `${u.first_name} ${u.last_name} (${u.username ?? u.email})` });
      load();
    } catch (e) {
      toast({ title: "Не удалось удалить", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    }
  }

  if (!users || !roles) return <Skeleton className="h-64" />;

  const roleOptions = roles;

  return (
    <div className="space-y-4">
      {/* ID компании: сотрудники вводят его при входе */}
      <Card className="border-dashed">
        <CardContent className="flex flex-wrap items-center justify-between gap-3 p-4">
          <div>
            <div className="text-sm font-medium">ID компании для входа сотрудников</div>
            <p className="mt-0.5 text-xs text-zinc-500">
              Сотрудники входят на странице «Вход» → вкладка «Сотрудник»: ID компании + выданный логин + пароль.
              Уволенному сотруднику достаточно отозвать доступ здесь — вход перестанет работать.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <code className="rounded-md bg-zinc-900 px-3 py-1.5 font-mono text-sm font-bold text-white">{orgCode || "—"}</code>
            {orgCode && (
              <Button size="sm" variant="outline" onClick={() => copy(orgCode, "ID компании скопирован")}>
                <Copy className="mr-1 h-3.5 w-3.5" /> Копировать
              </Button>
            )}
            {canWrite && (
              <Button size="sm" onClick={() => { setCreated(null); setInviteOpen(true); }}>
                <UserPlus className="mr-1.5 h-4 w-4" /> Добавить сотрудника
              </Button>
            )}
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Сотрудники организации</CardTitle>
          <CardDescription>Доступ выдаётся на организацию; роль определяет права в системе</CardDescription>
        </CardHeader>
        <CardContent className="p-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Сотрудник</TableHead>
                <TableHead>Логин</TableHead>
                <TableHead>Роль</TableHead>
                <TableHead>Статус</TableHead>
                <TableHead>Последний вход</TableHead>
                <TableHead className="w-28">Действия</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {users.map((u) => {
                const isSelf = u.id === me.user.id;
                const currentRole = u.roles?.[0]?.id ?? "";
                return (
                  <TableRow key={u.id}>
                    <TableCell>
                      <div className="font-medium">{u.first_name} {u.last_name}</div>
                      {!u.username && <div className="text-xs text-zinc-400">{u.email}</div>}
                    </TableCell>
                    <TableCell className="font-mono text-xs">{u.username ?? "—"}</TableCell>
                    <TableCell>
                      {canWrite && !isSelf ? (
                        <Select
                          value={currentRole || "__none__"}
                          onValueChange={(roleId) => roleId !== "__none__" && patchUser(u.id, { role_id: roleId }, "Роль обновлена")}
                        >
                          <SelectTrigger className="h-8 w-44" aria-label="Роль сотрудника">
                            <SelectValue placeholder="Роль не назначена" />
                          </SelectTrigger>
                          <SelectContent>
                            <SelectItem value="__none__" className="hidden">Роль не назначена</SelectItem>
                            {roleOptions.map((r) => (
                              <SelectItem key={r.id} value={r.id}>
                                {r.name}{r.is_system ? "" : " · своя"}
                              </SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                      ) : (
                        <div className="flex flex-wrap gap-1">
                          {u.roles?.length
                            ? u.roles.map((r) => <Badge key={r.id} variant="outline" className="text-xs">{r.name}</Badge>)
                            : "—"}
                        </div>
                      )}
                    </TableCell>
                    <TableCell>
                      <div className="flex items-center gap-2">
                        <Switch
                          checked={u.status === "ACTIVE"}
                          disabled={!canWrite || isSelf}
                          onCheckedChange={(on) =>
                            patchUser(u.id, { status: on ? "ACTIVE" : "INACTIVE" },
                              on ? "Доступ включён" : "Доступ отключён")}
                          aria-label={u.status === "ACTIVE" ? "Отключить доступ" : "Включить доступ"}
                        />
                        <span className={cn("text-xs", u.status === "ACTIVE" ? "text-emerald-700" : "text-zinc-400")}>
                          {u.status === "ACTIVE" ? "Доступ есть" : "Отключён"}
                        </span>
                      </div>
                    </TableCell>
                    <TableCell className="text-xs text-zinc-500">{u.last_login_at ? fmtDateTime(u.last_login_at) : "ещё не входил"}</TableCell>
                    <TableCell>
                      {canWrite && !isSelf && (
                        <div className="flex items-center gap-1">
                          <ResetPasswordButton
                            onConfirm={(password) => patchUser(u.id, { password }, "Пароль обновлён")}
                          />
                          <AlertDialog>
                            <AlertDialogTrigger asChild>
                              <Button size="icon" variant="ghost" className="h-8 w-8 text-red-500 hover:bg-red-50 hover:text-red-600"
                                      aria-label={`Отозвать доступ ${u.first_name} ${u.last_name}`} title="Отозвать доступ">
                                <Trash2 className="h-3.5 w-3.5" />
                              </Button>
                            </AlertDialogTrigger>
                            <AlertDialogContent>
                              <AlertDialogHeader>
                                <AlertDialogTitle>Отозвать доступ сотруднику?</AlertDialogTitle>
                                <AlertDialogDescription>
                                  «{u.first_name} {u.last_name}» ({u.username ?? u.email}) больше не сможет войти в систему
                                  под этой организацией — логин и привязка будут удалены.
                                </AlertDialogDescription>
                              </AlertDialogHeader>
                              <AlertDialogFooter>
                                <AlertDialogCancel>Отмена</AlertDialogCancel>
                                <AlertDialogAction className="bg-red-600 hover:bg-red-700" onClick={() => removeUser(u)}>
                                  Отозвать доступ
                                </AlertDialogAction>
                              </AlertDialogFooter>
                            </AlertDialogContent>
                          </AlertDialog>
                        </div>
                      )}
                    </TableCell>
                  </TableRow>
                );
              })}
              {users.length === 0 && (
                <TableRow><TableCell colSpan={6} className="text-center text-sm text-zinc-400">Сотрудников пока нет</TableCell></TableRow>
              )}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      <InviteDialog
        open={inviteOpen}
        onOpenChange={setInviteOpen}
        roles={roleOptions}
        companyCode={orgCode}
        onCreated={(info) => { setCreated(info); load(); }}
      />

      {/* Выданные доступы после создания */}
      <Dialog open={!!created} onOpenChange={(v) => !v && setCreated(null)}>
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2"><Check className="h-5 w-5 text-emerald-600" /> Сотрудник добавлен</DialogTitle>
            <DialogDescription>
              Передайте сотруднику эти данные для входа (вкладка «Сотрудник» на странице входа):
            </DialogDescription>
          </DialogHeader>
          {created && (
            <div className="space-y-2 rounded-lg border bg-zinc-50 p-4 text-sm">
              <div className="flex items-center justify-between gap-2">
                <span className="text-zinc-500">ID компании</span>
                <button type="button" className="flex items-center gap-1.5 font-mono font-bold hover:text-emerald-700" onClick={() => copy(created.company_code, "ID скопирован")}>
                  {created.company_code} <Copy className="h-3.5 w-3.5" />
                </button>
              </div>
              <div className="flex items-center justify-between gap-2">
                <span className="text-zinc-500">Логин</span>
                <button type="button" className="flex items-center gap-1.5 font-mono hover:text-emerald-700" onClick={() => copy(created.username, "Логин скопирован")}>
                  {created.username} <Copy className="h-3.5 w-3.5" />
                </button>
              </div>
              <div className="flex items-center justify-between gap-2">
                <span className="text-zinc-500">Пароль</span>
                <button type="button" className="flex items-center gap-1.5 font-mono hover:text-emerald-700" onClick={() => copy(created.password, "Пароль скопирован")}>
                  {created.password} <Copy className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>
          )}
          <DialogFooter>
            <Button onClick={() => setCreated(null)}>Готово</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function ResetPasswordButton({ onConfirm }: { onConfirm: (password: string) => void }) {
  const [open, setOpen] = useState(false);
  const [password, setPassword] = useState("");
  return (
    <Dialog open={open} onOpenChange={(v) => { setOpen(v); if (!v) setPassword(""); }}>
      <DialogTrigger asChild>
        <Button size="icon" variant="ghost" className="h-8 w-8" aria-label="Сменить пароль" title="Сменить пароль">
          <KeyRound className="h-3.5 w-3.5" />
        </Button>
      </DialogTrigger>
      <DialogContent className="max-w-sm">
        <DialogHeader>
          <DialogTitle>Сменить пароль сотруднику</DialogTitle>
          <DialogDescription>Новый пароль — минимум 8 символов. Сообщите его сотруднику.</DialogDescription>
        </DialogHeader>
        <Input type="text" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="Новый пароль" minLength={8} />
        <DialogFooter>
          <Button variant="outline" onClick={() => setOpen(false)}>Отмена</Button>
          <Button
            disabled={password.length < 8}
            onClick={() => { onConfirm(password); setOpen(false); setPassword(""); }}
          >
            Сохранить
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function InviteDialog({ open, onOpenChange, roles, companyCode, onCreated }: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  roles: RoleRow[];
  companyCode: string;
  onCreated: (info: { username: string; password: string; company_code: string }) => void;
}) {
  const { toast } = useToast();
  const [firstName, setFirstName] = useState("");
  const [lastName, setLastName] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [roleId, setRoleId] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api("/users", {
        method: "POST",
        body: {
          first_name: firstName, last_name: lastName,
          username: username.trim().toLowerCase(), password,
          role_id: roleId || undefined,
        },
      });
      onCreated({ username: username.trim().toLowerCase(), password, company_code: companyCode });
      setFirstName(""); setLastName(""); setUsername(""); setPassword(""); setRoleId("");
      onOpenChange(false);
    } catch (err) {
      toast({ title: "Не удалось добавить сотрудника", description: err instanceof Error ? err.message : "Ошибка", variant: "destructive" });
      setError(err instanceof Error ? err.message : null);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>Добавить сотрудника</DialogTitle>
          <DialogDescription>
            Сотрудник получит доступ к организации: вход по ID компании «{companyCode}», логину и паролю.
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-1.5">
              <Label htmlFor="invFirst">Имя</Label>
              <Input id="invFirst" value={firstName} onChange={(e) => setFirstName(e.target.value)} placeholder="Иван" />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="invLast">Фамилия</Label>
              <Input id="invLast" value={lastName} onChange={(e) => setLastName(e.target.value)} placeholder="Петров" />
            </div>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="invLogin">Логин *</Label>
            <Input id="invLogin" required value={username}
                   onChange={(e) => setUsername(e.target.value)}
                   placeholder="ivan.petrov" pattern="[a-zA-Z0-9][a-zA-Z0-9._-]{2,}" />
            <p className="text-xs text-zinc-400">Латиница, цифры, точка, дефис. Используется вместе с ID компании.</p>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="invPassword">Пароль *</Label>
            <Input id="invPassword" type="text" required minLength={8} value={password}
                   onChange={(e) => setPassword(e.target.value)} placeholder="Минимум 8 символов" />
          </div>
          <div className="space-y-1.5">
            <Label>Роль</Label>
            <Select value={roleId || "__none__"} onValueChange={(v) => v !== "__none__" && setRoleId(v)}>
              <SelectTrigger aria-label="Роль нового сотрудника">
                <SelectValue placeholder="Выберите роль" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="__none__" className="hidden">Выберите роль</SelectItem>
                {roles.map((r) => (
                  <SelectItem key={r.id} value={r.id}>
                    {r.name}{r.is_system ? "" : " · своя"}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          {error && <p className="text-sm text-red-600">{error}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>Отмена</Button>
            <Button type="submit" disabled={busy || !username || password.length < 8}>
              {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Добавить
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/* ================= Роли: гибкие, с матрицей прав (запрос 12.2) ================= */

function RoleEditorDialog({ open, onOpenChange, role, permissions, onSaved }: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  role: RoleRow | null; // null = создание
  permissions: PermissionRow[];
  onSaved: () => void;
}) {
  const { toast } = useToast();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (open) {
      setName(role?.name ?? "");
      setDescription(role?.description ?? "");
      setSelected(new Set(role?.permissions ?? []));
    }
  }, [open, role]);

  const grouped = useMemo(() => {
    const map = new Map<string, PermissionRow[]>();
    for (const p of permissions) {
      const list = map.get(p.group) ?? [];
      list.push(p);
      map.set(p.group, list);
    }
    return [...map.entries()];
  }, [permissions]);

  function toggle(code: string, on: boolean) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (on) next.add(code); else next.delete(code);
      return next;
    });
  }

  async function submit() {
    setBusy(true);
    try {
      const body = { name: name.trim(), description: description.trim(), permissions: [...selected] };
      if (role) await api(`/roles/${role.id}`, { method: "PATCH", body });
      else await api("/roles", { method: "POST", body });
      toast({ title: role ? "Роль обновлена" : "Роль создана", description: name });
      onSaved();
      onOpenChange(false);
    } catch (e) {
      toast({ title: "Ошибка сохранения роли", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[90vh] max-w-2xl flex-col">
        <DialogHeader>
          <DialogTitle>{role ? `Роль «${role.name}»` : "Новая роль"}</DialogTitle>
          <DialogDescription>
            Отметьте права <code className="text-xs">resource.action</code>, которые получат сотрудники с этой ролью.
          </DialogDescription>
        </DialogHeader>
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-1.5">
            <Label htmlFor="roleName">Название роли</Label>
            <Input id="roleName" value={name} onChange={(e) => setName(e.target.value)} placeholder="Например: Менеджер закупок" />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="roleDesc">Описание</Label>
            <Input id="roleDesc" value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Что может эта роль" />
          </div>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto rounded-lg border p-3" style={{ maxHeight: "44vh" }}>
          {grouped.map(([group, perms]) => {
            const allOn = perms.every((p) => selected.has(p.code));
            return (
              <div key={group} className="mb-3">
                <div className="mb-1.5 flex items-center justify-between">
                  <span className="text-xs font-semibold uppercase tracking-wide text-zinc-500">
                    {PERMISSION_GROUP_LABELS[group] ?? group}
                  </span>
                  <button
                    type="button"
                    className="text-xs text-emerald-700 hover:underline"
                    onClick={() => perms.forEach((p) => toggle(p.code, !allOn))}
                  >
                    {allOn ? "снять все" : "выбрать все"}
                  </button>
                </div>
                <div className="grid gap-1.5 sm:grid-cols-2">
                  {perms.map((p) => (
                    <label key={p.code} className="flex cursor-pointer items-start gap-2 rounded px-1.5 py-1 text-sm hover:bg-zinc-50">
                      <Checkbox
                        checked={selected.has(p.code)}
                        onCheckedChange={(v) => toggle(p.code, v === true)}
                        aria-label={p.name}
                        className="mt-0.5"
                      />
                      <span>
                        <span className="text-zinc-700">{p.name}</span>
                        <span className="block font-mono text-[10px] text-zinc-400">{p.code}</span>
                      </span>
                    </label>
                  ))}
                </div>
              </div>
            );
          })}
        </div>
        <DialogFooter className="items-center">
          <span className="mr-auto text-xs text-zinc-500">Выбрано прав: {selected.size}</span>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Отмена</Button>
          <Button disabled={busy || !name.trim()} onClick={submit}>
            {role ? "Сохранить" : "Создать роль"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function RolesTab({ me }: { me: Me }) {
  const { toast } = useToast();
  const [roles, setRoles] = useState<RoleRow[] | null>(null);
  const [permissions, setPermissions] = useState<PermissionRow[]>([]);
  const [editorOpen, setEditorOpen] = useState(false);
  const [editing, setEditing] = useState<RoleRow | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);

  const load = useCallback(() => {
    api<RoleRow[]>("/roles").then(setRoles).catch(() => setRoles([]));
    api<PermissionRow[]>("/permissions").then(setPermissions).catch(() => setPermissions([]));
  }, []);
  useEffect(() => { load(); }, [load]);

  async function removeRole(r: RoleRow) {
    try {
      await api(`/roles/${r.id}`, { method: "DELETE" });
      toast({ title: "Роль удалена", description: r.name });
      load();
    } catch (e) {
      toast({ title: "Не удалось удалить роль", description: e instanceof Error ? e.message : "Ошибка", variant: "destructive" });
    }
  }

  if (!roles) return <Skeleton className="h-64" />;

  const system = roles.filter((r) => r.is_system);
  const custom = roles.filter((r) => !r.is_system);

  const roleCard = (r: RoleRow) => (
    <Card key={r.id} className="mb-3">
      <CardContent className="p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium">{r.name}</span>
              {r.is_system
                ? <Badge variant="secondary" className="text-[10px]">Системная</Badge>
                : <Badge className="bg-emerald-100 text-emerald-800 hover:bg-emerald-100 text-[10px]">Своя</Badge>}
              <Badge variant="outline" className="text-[10px]">{r.users_count} {r.users_count === 1 ? "сотрудник" : "сотрудников"}</Badge>
            </div>
            {r.description && <p className="mt-0.5 text-xs text-zinc-500">{r.description}</p>}
          </div>
          <div className="flex items-center gap-1">
            <Button size="sm" variant="ghost" onClick={() => setExpanded((v) => (v === r.id ? null : r.id))}>
              {expanded === r.id ? "Скрыть права" : `Права: ${r.permissions.length}`}
            </Button>
            {!r.is_system && (
              <>
                <Button size="sm" variant="outline" onClick={() => { setEditing(r); setEditorOpen(true); }}>Изменить</Button>
                <AlertDialog>
                  <AlertDialogTrigger asChild>
                    <Button size="icon" variant="ghost" className="h-8 w-8 text-red-500 hover:bg-red-50 hover:text-red-600"
                            aria-label={`Удалить роль ${r.name}`} title="Удалить роль">
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  </AlertDialogTrigger>
                  <AlertDialogContent>
                    <AlertDialogHeader>
                      <AlertDialogTitle>Удалить роль «{r.name}»?</AlertDialogTitle>
                      <AlertDialogDescription>
                        Сотрудники с этой ролью потеряют её права. Системные роли удалить нельзя.
                      </AlertDialogDescription>
                    </AlertDialogHeader>
                    <AlertDialogFooter>
                      <AlertDialogCancel>Отмена</AlertDialogCancel>
                      <AlertDialogAction className="bg-red-600 hover:bg-red-700" onClick={() => removeRole(r)}>Удалить</AlertDialogAction>
                    </AlertDialogFooter>
                  </AlertDialogContent>
                </AlertDialog>
              </>
            )}
          </div>
        </div>
        {expanded === r.id && (
          <div className="mt-3 flex flex-wrap gap-1.5 border-t pt-3">
            {r.permissions.length === 0 && <span className="text-xs text-zinc-400">Прав нет — роль без доступа</span>}
            {r.permissions.map((p) => (
              <Badge key={p} variant="outline" className="font-mono text-[10px]">{p}</Badge>
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  );

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold">Роли и права</h2>
          <p className="text-xs text-zinc-500">
            Гибкие роли: создавайте свои наборы прав — они сразу применяются к сотрудникам. Системные роли доступны всегда.
          </p>
        </div>
        <Button onClick={() => { setEditing(null); setEditorOpen(true); }}>
          <Plus className="mr-1.5 h-4 w-4" /> Создать роль
        </Button>
      </div>
      {custom.length > 0 && custom.map(roleCard)}
      {custom.length === 0 && (
        <div className="rounded-lg border border-dashed p-6 text-center text-sm text-zinc-500">
          Своих ролей пока нет — создайте роль под конкретную должность (например «Логист» с правами только на поставки).
        </div>
      )}
      <div>
        <h3 className="mb-3 mt-6 text-sm font-semibold text-zinc-700">Системные роли</h3>
        {system.map(roleCard)}
      </div>
      <RoleEditorDialog
        open={editorOpen}
        onOpenChange={setEditorOpen}
        role={editing}
        permissions={permissions}
        onSaved={load}
      />
    </div>
  );
}

/* ================= Прочие вкладки ================= */

function RulesTab() {
  const [rules, setRules] = useState<RuleRow[] | null>(null);
  useEffect(() => {
    apiList<RuleRow>("/rules?page_size=50").then((r) => setRules(r.rows)).catch(() => setRules([]));
  }, []);
  if (!rules) return <Skeleton className="h-64" />;
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Бизнес-правила</CardTitle>
        <CardDescription>
          Декларативные правила: условие (JSON) → действие. Работают детерминированно; dry-run и симуляция — через API.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {rules.map((r) => (
          <div key={r.id} className="rounded-lg border p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="font-medium">{r.name}</div>
              <div className="flex gap-2">
                <Badge variant="outline">{r.scope}</Badge>
                <Badge variant="outline">{r.entity_type}</Badge>
                <Badge variant="outline" className={toneBadge(r.status)}>{statusLabel(r.status)}</Badge>
                <Badge variant="outline">приоритет {r.priority}</Badge>
              </div>
            </div>
            <div className="mt-2 grid gap-2 text-xs lg:grid-cols-2">
              <div className="rounded bg-zinc-900 p-3 font-mono text-zinc-100">ЕСЛИ {JSON.stringify(r.condition)}</div>
              <div className="rounded bg-zinc-100 p-3 font-mono text-zinc-800">ТО {JSON.stringify(r.action)}</div>
            </div>
          </div>
        ))}
      </CardContent>
    </Card>
  );
}

function WorkflowsTab() {
  const [workflows, setWorkflows] = useState<WorkflowRow[] | null>(null);
  useEffect(() => {
    apiList<WorkflowRow>("/workflows?page_size=50").then((r) => setWorkflows(r.rows)).catch(() => setWorkflows([]));
  }, []);
  if (!workflows) return <Skeleton className="h-64" />;
  return (
    <div className="grid gap-4 md:grid-cols-2">
      {workflows.map((w) => {
        const transitions = w.transitions ?? {};
        // Состояния = ключи (источники) + все цели переходов (терминальные тоже).
        const states = [...new Set([...Object.keys(transitions), ...Object.values(transitions).flat()])];
        const entries = Object.entries(transitions);
        return (
          <Card key={w.entity_type}>
            <CardHeader className="pb-2">
              <CardTitle className="text-base">{ENTITY_TYPE_LABELS[w.entity_type] ?? w.entity_type}</CardTitle>
              <CardDescription>
                {w.entity_type} · начальный статус: {statusLabel(w.initial)}
              </CardDescription>
            </CardHeader>
            <CardContent>
              <div className="flex flex-wrap items-center gap-1.5 text-xs">
                {states.map((s, i) => (
                  <span key={s} className="flex items-center gap-1.5">
                    <span className={cn("rounded-md px-2 py-1",
                      s === w.initial ? "bg-zinc-900 text-white" : "bg-zinc-100 text-zinc-700")}>
                      {statusLabel(s)}
                    </span>
                    {i < states.length - 1 && <span className="text-zinc-300">→</span>}
                  </span>
                ))}
              </div>
              {entries.length > 0 && (
                <div className="mt-3 space-y-1 text-xs text-zinc-500">
                  {entries.slice(0, 4).map(([from, tos]) => (
                    <div key={from}>{statusLabel(from)} → {tos.map((t) => statusLabel(t)).join(", ")}</div>
                  ))}
                  {entries.length > 4 && (
                    <div className="text-zinc-400">…и ещё {entries.length - 4} переходов</div>
                  )}
                </div>
              )}
            </CardContent>
          </Card>
        );
      })}
      {workflows.length === 0 && (
        <div className="text-sm text-zinc-400 md:col-span-2">Workflows не найдены</div>
      )}
    </div>
  );
}

function IntegrationsTab({ me }: { me: Me }) {
  const { toast } = useToast();
  const [rows, setRows] = useState<IntegrationRow[] | null>(null);
  const [providers, setProviders] = useState<ProviderMeta[]>([]);
  const [billingOpen, setBillingOpen] = useState(false);
  const [connectProvider, setConnectProvider] = useState<ProviderMeta | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const canManage = can(me.permissions, "integration.manage");
  const canRead = can(me.permissions, "integration.read");

  const load = useCallback(() => {
    apiList<IntegrationRow>("/integrations").then((r) => setRows(r.rows)).catch(() => setRows([]));
  }, []);

  useEffect(() => {
    if (!canRead) return;
    load();
    api<ProviderMeta[]>("/integrations/providers").then(setProviders).catch(() => setProviders([]));
  }, [canRead, load]);

  const testConnection = async (row: IntegrationRow) => {
    setBusyId(row.id);
    try {
      const res = await api<{ ok: boolean; message: string }>(`/integrations/${row.id}/test`, { method: "POST" });
      toast({
        title: res.ok ? "Соединение установлено" : "Проверка не пройдена",
        description: res.message,
        variant: res.ok ? "default" : "destructive",
      });
      load();
    } catch (e) {
      toast({ title: "Ошибка проверки", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally {
      setBusyId(null);
    }
  };

  const syncIntegration = async (row: IntegrationRow) => {
    setBusyId(row.id);
    try {
      const res = await api<{ ok: boolean; message: string }>(`/integrations/${row.id}/sync`, { method: "POST" });
      toast({
        title: res.ok ? "Синхронизация выполнена" : "Синхронизация с ошибками",
        description: res.message,
        variant: res.ok ? "default" : "destructive",
      });
      load();
    } catch (e) {
      toast({ title: "Ошибка синхронизации", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally {
      setBusyId(null);
    }
  };

  const deleteIntegration = async (row: IntegrationRow) => {
    try {
      await api(`/integrations/${row.id}`, { method: "DELETE" });
      toast({ title: "Интеграция удалена", description: row.name });
      load();
    } catch (e) {
      toast({ title: "Не удалось удалить", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    }
  };

  if (!canRead) {
    return (
      <Card>
        <CardContent className="py-8 text-center text-sm text-zinc-500">
          Нет права на просмотр интеграций (integration.read)
        </CardContent>
      </Card>
    );
  }
  if (rows === null) return <Skeleton className="h-64" />;

  return (
    <div className="space-y-4">
      <UpgradeNote
        me={me}
        text="Подключение интеграций недоступно на бесплатном тарифе — доступно на пробном и платных."
        onOpenBilling={() => setBillingOpen(true)}
      />
      <BillingDialog open={billingOpen} onOpenChange={setBillingOpen} me={me} />

      {/* Подключение новых: карточки провайдеров */}
      <div>
        <h3 className="mb-2 text-sm font-semibold">Подключить интеграцию</h3>
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          {providers.map((p) => (
            <Card key={p.provider} className="flex flex-col">
              <CardHeader className="pb-2">
                <div className="flex items-center justify-between gap-2">
                  <CardTitle className="text-sm">{p.name}</CardTitle>
                  <Badge variant="outline">{p.type}</Badge>
                </div>
                <CardDescription className="text-xs leading-snug">{p.description}</CardDescription>
              </CardHeader>
              <CardContent className="mt-auto pt-0">
                <Button
                  size="sm"
                  className="w-full"
                  disabled={!canManage}
                  onClick={() => setConnectProvider(p)}
                >
                  <PlugZap className="mr-1.5 h-3.5 w-3.5" /> Подключить
                </Button>
              </CardContent>
            </Card>
          ))}
        </div>
      </div>

      {/* Подключённые интеграции */}
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Подключённые интеграции</CardTitle>
          <CardDescription>
            Реальное соединение с внешними системами; секреты шифруются и не возвращаются через API
          </CardDescription>
        </CardHeader>
        <CardContent className="p-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Интеграция</TableHead>
                <TableHead>Тип</TableHead>
                <TableHead>Статус</TableHead>
                <TableHead>Последняя синхронизация</TableHead>
                <TableHead className="text-right">Действия</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((i) => {
                const meta = providers.find((p) => p.provider === i.provider);
                return (
                  <TableRow key={i.id}>
                    <TableCell>
                      <div className="font-medium">{i.name}</div>
                      {i.last_error && (
                        <div className="mt-0.5 max-w-md truncate text-xs text-red-600" title={i.last_error}>
                          {i.last_error}
                        </div>
                      )}
                    </TableCell>
                    <TableCell><Badge variant="outline">{i.type}</Badge></TableCell>
                    <TableCell>
                      <Badge variant="outline" className={toneBadge(i.status)}>{statusLabel(i.status)}</Badge>
                    </TableCell>
                    <TableCell className="text-xs text-zinc-500">
                      {i.last_sync_at ? fmtDateTime(i.last_sync_at) : "—"}
                      {i.sandbox && <Badge variant="secondary" className="ml-2">Sandbox</Badge>}
                    </TableCell>
                    <TableCell className="text-right">
                      <div className="flex justify-end gap-1">
                        <Button
                          size="sm" variant="outline" disabled={!canManage || busyId === i.id}
                          onClick={() => testConnection(i)}
                          title="Проверить соединение"
                        >
                          {busyId === i.id ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Check className="mr-1 h-3.5 w-3.5" />}
                          Проверить
                        </Button>
                        {meta?.sync_target && (
                          <Button
                            size="sm" variant="outline" disabled={!canManage || busyId === i.id}
                            onClick={() => syncIntegration(i)}
                            title={meta.sync_label}
                          >
                            <RefreshCw className="mr-1 h-3.5 w-3.5" /> Синхронизировать
                          </Button>
                        )}
                        <ConfirmDeleteIntegration onConfirm={() => deleteIntegration(i)} disabled={!canManage} />
                      </div>
                    </TableCell>
                  </TableRow>
                );
              })}
              {rows.length === 0 && (
                <TableRow>
                  <TableCell colSpan={5} className="py-6 text-center text-sm text-zinc-400">
                    Пока нет подключённых интеграций — выберите провайдера выше
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      <ConnectIntegrationDialog
        provider={connectProvider}
        onClose={() => setConnectProvider(null)}
        onDone={() => { load(); }}
      />
    </div>
  );
}

function ConfirmDeleteIntegration({ onConfirm, disabled }: { onConfirm: () => void; disabled?: boolean }) {
  return (
    <AlertDialog>
      <AlertDialogTrigger asChild>
        <Button size="sm" variant="outline" disabled={disabled} aria-label="Удалить интеграцию">
          <Trash2 className="h-3.5 w-3.5 text-red-600" />
        </Button>
      </AlertDialogTrigger>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Удалить интеграцию?</AlertDialogTitle>
          <AlertDialogDescription>
            Учётные данные будут стёрты. Импортированные данные (лиды, каталог) останутся в системе.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Отмена</AlertDialogCancel>
          <AlertDialogAction className="bg-red-600 hover:bg-red-700" onClick={onConfirm}>Удалить</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

function ConnectIntegrationDialog({ provider, onClose, onDone }: {
  provider: ProviderMeta | null;
  onClose: () => void;
  onDone: () => void;
}) {
  const { toast } = useToast();
  const [values, setValues] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    setValues({});
    setErr(null);
  }, [provider]);

  if (!provider) return null;

  const set = (key: string, v: string) => setValues((s) => ({ ...s, [key]: v }));
  const missing = provider.fields.filter((f) => f.required && !values[f.key]?.trim());

  const submit = async () => {
    if (missing.length > 0) {
      setErr("Заполните обязательные поля: " + missing.map((f) => f.label).join(", "));
      return;
    }
    setBusy(true);
    setErr(null);
    try {
      const configuration: Record<string, string> = {};
      const credentials: Record<string, string> = {};
      for (const f of provider.fields) {
        const v = values[f.key]?.trim();
        if (!v) continue;
        if (f.secret) credentials[f.key] = v;
        else configuration[f.key] = v;
      }
      const created = await api<{ id: string }>("/integrations", {
        method: "POST",
        body: { provider: provider.provider, integration_type: provider.type, name: provider.name, configuration, credentials },
      });
      // Сразу реальная проверка соединения; при неудаче — откат и понятная причина
      const test = await api<{ ok: boolean; message: string }>(`/integrations/${created.id}/test`, { method: "POST" });
      if (test.ok) {
        toast({ title: "Интеграция подключена", description: test.message });
        onDone();
        onClose();
      } else {
        await api(`/integrations/${created.id}`, { method: "DELETE" }).catch(() => {});
        setErr(test.message);
        toast({ title: "Подключение не удалось", description: test.message, variant: "destructive" });
      }
    } catch (e) {
      const msg = e instanceof Error ? e.message : "Ошибка";
      setErr(msg);
      toast({ title: "Не удалось подключить", description: msg, variant: "destructive" });
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={!!provider} onOpenChange={(open) => { if (!open) onClose(); }}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Подключение — {provider.name}</DialogTitle>
          <DialogDescription>{provider.description}</DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          {provider.instructions && (
            <div className="rounded-lg bg-zinc-50 p-3 text-xs leading-relaxed text-zinc-600">
              {provider.instructions}
            </div>
          )}
          {provider.fields.map((f) => (
            <div key={f.key} className="space-y-1">
              <Label htmlFor={`int-${f.key}`}>
                {f.label}{f.required && <span className="text-red-500"> *</span>}
              </Label>
              <Input
                id={`int-${f.key}`}
                type={f.secret ? "password" : "text"}
                placeholder={f.placeholder}
                value={values[f.key] ?? ""}
                onChange={(e) => set(f.key, e.target.value)}
                autoComplete="off"
              />
              {f.hint && <p className="text-xs text-zinc-400">{f.hint}</p>}
            </div>
          ))}
          {err && (
            <div className="rounded-lg border border-red-200 bg-red-50 p-3 text-xs text-red-700">{err}</div>
          )}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={busy}>Отмена</Button>
          <Button onClick={submit} disabled={busy}>
            {busy ? <Loader2 className="mr-1.5 h-4 w-4 animate-spin" /> : <PlugZap className="mr-1.5 h-4 w-4" />}
            Подключить и проверить
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/* ---------------- Почта: почтовый ящик организации + журнал писем ---------------- */

interface EmailRow {
  id: string;
  direction: string; // IN | OUT
  sender: string | null;
  subject: string | null;
  classification: Record<string, unknown> | null;
  status: string;
  entity_type: string | null;
  entity_id: string | null;
}

function MailTab({ me }: { me: Me }) {
  const { toast } = useToast();
  const [integrations, setIntegrations] = useState<IntegrationRow[] | null>(null);
  const [providers, setProviders] = useState<ProviderMeta[]>([]);
  const [emails, setEmails] = useState<EmailRow[] | null>(null);
  const [connectOpen, setConnectOpen] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [inboundOpen, setInboundOpen] = useState(false);

  const canManage = can(me.permissions, "integration.manage");
  const canRead = can(me.permissions, "integration.read");

  const load = useCallback(() => {
    apiList<IntegrationRow>("/integrations").then((r) => setIntegrations(r.rows)).catch(() => setIntegrations([]));
    api<EmailRow[]>("/emails").then(setEmails).catch(() => setEmails([]));
  }, []);

  useEffect(() => {
    if (!canRead) return;
    load();
    api<ProviderMeta[]>("/integrations/providers").then(setProviders).catch(() => setProviders([]));
  }, [canRead, load]);

  // SMTP-ящик (исходящая почта) — отдельный провайдер mailbox; email_imap — входящий приёмник
  const mailbox = useMemo(
    () => (integrations ?? []).find((i) => i.provider === "mailbox"),
    [integrations],
  );
  const inboundReceiver = useMemo(
    () => (integrations ?? []).find((i) => i.provider === "email_imap" || (i.type === "EMAIL" && i.provider !== "mailbox")),
    [integrations],
  );
  const mailboxMeta = useMemo(
    () => providers.find((p) => p.provider === "mailbox") ?? null,
    [providers],
  );

  const testMailbox = async () => {
    if (!mailbox) return;
    setBusyId(mailbox.id);
    try {
      const res = await api<{ ok: boolean; message: string }>(`/integrations/${mailbox.id}/test`, { method: "POST" });
      toast({
        title: res.ok ? "SMTP-соединение установлено" : "Проверка не пройдена",
        description: res.message,
        variant: res.ok ? "default" : "destructive",
      });
      load();
    } catch (e) {
      toast({ title: "Ошибка проверки", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally {
      setBusyId(null);
    }
  };

  const deleteMailbox = async () => {
    if (!mailbox) return;
    try {
      await api(`/integrations/${mailbox.id}`, { method: "DELETE" });
      toast({ title: "Почтовый ящик отключён" });
      load();
    } catch (e) {
      toast({ title: "Не удалось отключить", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    }
  };

  if (!canRead) {
    return (
      <Card>
        <CardContent className="py-8 text-center text-sm text-zinc-500">
          Нет права на просмотр почты (integration.read)
        </CardContent>
      </Card>
    );
  }

  return (
    <div className="space-y-4">
      {/* Статус ящика */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base">
            <Mail className="h-4 w-4" /> Почтовый ящик организации
          </CardTitle>
          <CardDescription>
            Отсюда система отправляет письма клиентам: КП по кнопке «Отправить клиенту» уходит реально, с DOCX-вложением.
            Пароль хранится зашифрованным и не возвращается через API.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {integrations === null ? (
            <Skeleton className="h-16 w-full" />
          ) : mailbox ? (
            <div className="flex flex-wrap items-center gap-3">
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{mailbox.name}</span>
                  <Badge variant="outline" className={toneBadge(mailbox.status)}>{statusLabel(mailbox.status)}</Badge>
                  {mailbox.sandbox && <Badge variant="secondary">Sandbox</Badge>}
                </div>
                <p className="mt-1 text-xs text-zinc-500">
                  Последняя проверка: {mailbox.last_sync_at ? fmtDateTime(mailbox.last_sync_at) : "—"}
                  {mailbox.last_error ? <span className="ml-2 text-red-600">{mailbox.last_error}</span> : null}
                </p>
              </div>
              <div className="flex gap-2">
                <Button size="sm" variant="outline" disabled={!canManage || busyId === mailbox.id} onClick={testMailbox}>
                  {busyId === mailbox.id ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Check className="mr-1 h-3.5 w-3.5" />}
                  Проверить
                </Button>
                <ConfirmDeleteIntegration onConfirm={deleteMailbox} disabled={!canManage} />
              </div>
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-3">
              <p className="min-w-48 flex-1 text-sm text-zinc-500">
                Ящик не подключён: КП отправляется как черновик (DOCX скачивается рядом с кнопкой отправки),
                а входящие письма можно доставлять вручную.
              </p>
              <Button size="sm" disabled={!canManage || !mailboxMeta} onClick={() => setConnectOpen(true)}>
                <PlugZap className="mr-1.5 h-3.5 w-3.5" /> Подключить почтовый ящик
              </Button>
            </div>
          )}
          <p className="mt-3 text-xs text-zinc-400">
            Поддерживаются SMTP Яндекс 360, VK WorkMail, Mail.ru для бизнеса, корпоративный Exchange/Postfix.
            Для многих провайдеров нужен «пароль приложения».
          </p>
          {inboundReceiver && (
            <p className="mt-2 flex flex-wrap items-center gap-2 text-xs text-zinc-400">
              <span>Приём входящих писем (коннектор «{inboundReceiver.name}»):</span>
              <Badge variant="outline" className={toneBadge(inboundReceiver.status)}>
                {statusLabel(inboundReceiver.status)}
              </Badge>
              <span>управляется во вкладке «Интеграции»</span>
            </p>
          )}
        </CardContent>
      </Card>

      <ConnectIntegrationDialog
        provider={connectOpen ? mailboxMeta : null}
        onClose={() => setConnectOpen(false)}
        onDone={load}
      />

      {/* Журнал писем */}
      <Card>
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
          <div className="space-y-1">
            <CardTitle className="text-base">Письма</CardTitle>
            <CardDescription>
              Входящие (от клиентов, с привязкой к RFQ) и исходящие (КП) — журнал системы
            </CardDescription>
          </div>
          <Button size="sm" variant="outline" onClick={() => setInboundOpen(true)}>
            <Plus className="mr-1.5 h-3.5 w-3.5" /> Вставить письмо вручную
          </Button>
        </CardHeader>
        <CardContent className="p-0">
          {emails === null ? (
            <div className="flex items-center gap-2 p-6 text-sm text-zinc-400">
              <Loader2 className="h-4 w-4 animate-spin" /> Загрузка писем…
            </div>
          ) : emails.length === 0 ? (
            <p className="p-8 text-center text-sm text-zinc-400">
              Писем пока нет. Отправьте КП клиенту или вставьте входящее письмо вручную.
            </p>
          ) : (
            <div className="max-h-96 overflow-y-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-16">Тип</TableHead>
                    <TableHead>Отправитель</TableHead>
                    <TableHead>Тема</TableHead>
                    <TableHead>Классификация</TableHead>
                    <TableHead>Статус</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {emails.map((e) => (
                    <TableRow key={e.id}>
                      <TableCell>
                        <Badge variant="outline" className={cn(
                          "text-[10px]",
                          e.direction === "IN" ? "border-sky-200 bg-sky-50 text-sky-700" : "border-emerald-200 bg-emerald-50 text-emerald-700",
                        )}>
                          {e.direction === "IN" ? "Входящее" : "Исходящее"}
                        </Badge>
                      </TableCell>
                      <TableCell className="max-w-48 truncate text-sm">{e.sender ?? "—"}</TableCell>
                      <TableCell className="max-w-72 truncate text-sm">{e.subject ?? "—"}</TableCell>
                      <TableCell className="text-xs text-zinc-500">
                        {(e.classification as { type?: string } | null)?.type ?? "—"}
                        {e.entity_type ? ` → ${ENTITY_TYPE_LABELS[e.entity_type.toUpperCase()] ?? e.entity_type}` : ""}
                      </TableCell>
                      <TableCell>
                        <Badge variant="outline" className={toneBadge(e.status)}>{statusLabel(e.status)}</Badge>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
        </CardContent>
      </Card>

      <InboundEmailDialog open={inboundOpen} onOpenChange={setInboundOpen} onDone={load} />
    </div>
  );
}

/** Ручная доставка входящего письма: та же цепочка, что и у почтового коннектора
 *  (дедупликация по sha256, классификация темы, автопривязка к RFQ по номеру). */
function InboundEmailDialog({ open, onOpenChange, onDone }: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onDone: () => void;
}) {
  const { toast } = useToast();
  const [sender, setSender] = useState("");
  const [subject, setSubject] = useState("");
  const [bodyText, setBodyText] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (open) { setSender(""); setSubject(""); setBodyText(""); setErr(null); }
  }, [open]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!sender.trim()) { setErr("Укажите отправителя"); return; }
    setBusy(true);
    setErr(null);
    try {
      const res = await api<{ status: string; linked?: string | null }>("/emails/inbound", {
        method: "POST",
        body: { sender: sender.trim(), subject: subject.trim(), body_text: bodyText },
      });
      toast({
        title: res.status === "DUPLICATE" ? "Дубликат письма" : "Письмо доставлено",
        description: res.status === "DUPLICATE"
          ? "Такое письмо уже есть в журнале (дедупликация по контрольной сумме)"
          : "Классификация выполнена, при наличии RFQ-номера в теме письмо привязано к запросу",
      });
      onDone();
      onOpenChange(false);
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось доставить письмо");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!busy) onOpenChange(o); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Вставить входящее письмо</DialogTitle>
          <DialogDescription>
            Ручная доставка — та же обработка, что и у автоматического коннектора: дедупликация,
            классификация темы и автопривязка к RFQ (упомяните номер RFQ в теме).
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-3">
          <div className="space-y-1">
            <Label htmlFor="inb-sender">Отправитель *</Label>
            <Input id="inb-sender" value={sender} onChange={(e) => setSender(e.target.value)}
                   placeholder="client@company.ru" autoComplete="off" />
          </div>
          <div className="space-y-1">
            <Label htmlFor="inb-subject">Тема</Label>
            <Input id="inb-subject" value={subject} onChange={(e) => setSubject(e.target.value)}
                   placeholder="Запрос по RFQ-2026-0002" />
          </div>
          <div className="space-y-1">
            <Label htmlFor="inb-body">Текст письма</Label>
            <textarea
              id="inb-body"
              value={bodyText}
              onChange={(e) => setBodyText(e.target.value)}
              rows={5}
              className="flex w-full rounded-md border border-zinc-200 bg-white px-3 py-2 text-sm placeholder:text-zinc-400 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-zinc-900"
              placeholder="Текст письма клиента…"
            />
          </div>
          {err && <div className="rounded-lg border border-red-200 bg-red-50 p-3 text-xs text-red-700">{err}</div>}
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy}>
              {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Доставить
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function FlagsTab({ me }: { me: Me }) {
  const { toast } = useToast();
  const [flags, setFlags] = useState<FlagRow[] | null>(null);
  const [busyCode, setBusyCode] = useState<string | null>(null);
  const canManageFlags = can(me.permissions, "admin.settings");
  useEffect(() => {
    api<Record<string, boolean>>("/feature-flags").then((map) => {
      setFlags(Object.entries(map).map(([code, enabled], i) => ({
        id: String(i), code, enabled, description: null,
      })));
    }).catch(() => setFlags([]));
  }, []);
  if (!flags) return <Skeleton className="h-48" />;
  const toggle = async (code: string, enabled: boolean) => {
    setBusyCode(code);
    try {
      await api("/feature-flags", { method: "POST", body: { code, enabled } });
      setFlags((s) => (s ?? []).map((f) => (f.code === code ? { ...f, enabled } : f)));
      toast({ title: "Флаг обновлён", description: `${code}: ${enabled ? "включён" : "выключен"}` });
    } catch (e) {
      toast({ title: "Не удалось изменить флаг", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally {
      setBusyCode(null);
    }
  };
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Feature flags</CardTitle>
        <CardDescription>Управление функциональностью без деплоя (canary rollout — в enterprise)</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {flags.map((f) => (
          <div key={f.id} className="flex items-center justify-between rounded-lg border px-4 py-3">
            <div>
              <div className="font-mono text-sm">{f.code}</div>
              {f.description && <div className="text-xs text-zinc-500">{f.description}</div>}
            </div>
            <Switch
              checked={f.enabled}
              disabled={!canManageFlags || busyCode === f.code}
              onCheckedChange={(v) => toggle(f.code, v)}
              aria-label={f.enabled ? `Выключить ${f.code}` : `Включить ${f.code}`}
            />
          </div>
        ))}
        {!canManageFlags && (
          <p className="text-xs text-zinc-400">Переключение флагов требует права admin.settings</p>
        )}
      </CardContent>
    </Card>
  );
}

/** MASTER SPEC W6 (ТЗ 19-20 ч.2, 48-50; Part 11 11.24-11.49): AI Governance —
 *  прогоны/стоимость, Prompt Registry с версионированием, Evaluation с golden dataset. */
function AiTab({ me }: { me: Me }) {
  const [billingOpen, setBillingOpen] = useState(false);
  const canAdminAi = can(me.permissions, "admin.ai");
  const canRunAi = can(me.permissions, "ai.run");
  return (
    <div>
      <UpgradeNote
        me={me}
        text="На бесплатном тарифе — 30 AI-запросов в месяц. Платные тарифы снимают ограничение."
        onOpenBilling={() => setBillingOpen(true)}
      />
      <BillingDialog open={billingOpen} onOpenChange={setBillingOpen} me={me} />
      <Tabs defaultValue="runs" className="space-y-4">
        <TabsList className="flex h-auto flex-wrap gap-1">
          <TabsTrigger value="runs">Прогоны и стоимость</TabsTrigger>
          <TabsTrigger value="prompts">Prompt Registry</TabsTrigger>
          <TabsTrigger value="evaluation">Evaluation</TabsTrigger>
          <TabsTrigger value="chains">Цепочки</TabsTrigger>
        </TabsList>
        <TabsContent value="runs" className="mt-4">
          <AiRunsContent canAdminAi={canAdminAi} />
        </TabsContent>
        <TabsContent value="prompts" className="mt-4">
          {canAdminAi ? <PromptRegistryTab /> : <p className="text-sm text-zinc-500">Реестр промптов доступен с правом admin.ai.</p>}
        </TabsContent>
        <TabsContent value="evaluation" className="mt-4">
          {canRunAi ? <EvaluationTab /> : <p className="text-sm text-zinc-500">Evaluation доступен с правом ai.run.</p>}
        </TabsContent>
        <TabsContent value="chains" className="mt-4">
          {canRunAi ? <ChainsTab /> : <p className="text-sm text-zinc-500">Цепочки агентов доступны с правом ai.run.</p>}
        </TabsContent>
      </Tabs>
    </div>
  );
}

function AiRunsContent({ canAdminAi }: { canAdminAi: boolean }) {
  const [info, setInfo] = useState<AiRunsInfo | null>(null);
  const providerInfo = useAiProvider();
  useEffect(() => {
    if (!canAdminAi) return;
    api<AiRunsInfo>("/ai/runs").then(setInfo).catch(() => setInfo({ runs: [], total_cost: 0, cost_by_agent: {} }));
  }, [canAdminAi]);
  if (!canAdminAi) return <p className="text-sm text-zinc-500">Журнал прогонов (ai_runs) доступен с правом admin.ai.</p>;
  if (!info) return <Skeleton className="h-48" />;
  return (
    <div className="grid gap-4 lg:grid-cols-3">
      <Card className="lg:col-span-2">
        <CardHeader>
          <CardTitle className="text-base">Прогоны AI</CardTitle>
          <CardDescription>Связь с Prompt Registry: агент + провайдер + промпт/версия</CardDescription>
        </CardHeader>
        <CardContent className="p-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Агент</TableHead>
                <TableHead>Провайдер</TableHead>
                <TableHead>Модель</TableHead>
                <TableHead>Промпт</TableHead>
                <TableHead className="text-right">Токены</TableHead>
                <TableHead className="text-right">Latency</TableHead>
                <TableHead>Статус</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {info.runs.map((r) => (
                <TableRow key={r.id}>
                  <TableCell className="font-medium">{r.agent}</TableCell>
                  <TableCell><Badge variant="secondary">{r.provider}</Badge></TableCell>
                  <TableCell className="text-xs">{r.model}</TableCell>
                  <TableCell className="text-xs text-zinc-500">
                    {r.prompt_name ? `${r.prompt_name} · v${r.prompt_version ?? "?"}` : "—"}
                  </TableCell>
                  <TableCell className="text-right">{fmtNum(r.tokens)}</TableCell>
                  <TableCell className="text-right">{r.latency_ms} мс</TableCell>
                  <TableCell><Badge variant="outline" className={toneBadge(r.status)}>{statusLabel(r.status)}</Badge></TableCell>
                </TableRow>
              ))}
              {info.runs.length === 0 && (
                <TableRow><TableCell colSpan={7} className="text-center text-sm text-zinc-400">Прогонов пока нет</TableCell></TableRow>
              )}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Стоимость</CardTitle>
          <CardDescription>Бюджет и учёт по агентам</CardDescription>
        </CardHeader>
        <CardContent>
          <div className="text-3xl font-bold">{fmtMoney(info.total_cost, "USD")}</div>
          <div className="mt-4 space-y-2">
            {Object.entries(info.cost_by_agent).map(([agent, cost]) => (
              <div key={agent} className="flex items-center justify-between text-sm">
                <span className="text-zinc-500">{agent}</span>
                <span className="font-medium">{fmtMoney(cost, "USD")}</span>
              </div>
            ))}
          </div>
          <div className="mt-4 rounded-lg bg-zinc-50 p-3 text-xs text-zinc-500">
            Источник ответов AI: {aiSourceLabel(providerInfo)}. Переключение провайдера — через переменные окружения.
          </div>
        </CardContent>
      </Card>
    </div>
  );
}

/* ---------- Prompt Registry (ТЗ 19-20 ч.2; 11.24-11.25) ---------- */

interface PromptVersionRow {
  version_number: number;
  status: string;
  model_policy: string;
  system_prompt_preview: string;
  is_active: boolean;
}
interface PromptRow {
  id: string;
  name: string;
  description: string | null;
  status: string;
  versions: PromptVersionRow[];
}

/** Зеркало MODEL_POLICIES backend (app/ai/gateway.py). */
const MODEL_POLICIES = ["FAST", "BALANCED", "REASONING", "VISION", "LONG_CONTEXT", "EMBEDDING", "OCR"];

function PromptRegistryTab() {
  const { toast } = useToast();
  const [prompts, setPrompts] = useState<PromptRow[] | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [versionPrompt, setVersionPrompt] = useState<PromptRow | null>(null);
  const [activateTarget, setActivateTarget] = useState<{ prompt: PromptRow; v: PromptVersionRow } | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api<PromptRow[]>("/ai/prompts").then(setPrompts).catch(() => setPrompts([]));
  }, []);
  useEffect(() => { load(); }, [load]);

  async function activate(prompt: PromptRow, v: PromptVersionRow) {
    setBusy(true);
    try {
      await api(`/ai/prompts/${prompt.id}/versions/${v.version_number}/activate`, { method: "POST" });
      toast({ title: `Активирована версия v${v.version_number}`, description: `«${prompt.name}»: gateway будет подставлять её вместо hardcoded при выполнении агентов.` });
      setActivateTarget(null);
      load();
    } catch (e) {
      toast({ title: "Не удалось активировать", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally { setBusy(false); }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold">Prompt Registry</h2>
          <p className="text-xs text-zinc-500">
            Версионированные промпты агентов. Активная версия (ACTIVE) подставляется gateway при выполнении;
            прежние активные становятся ARCHIVED — история не теряется.
          </p>
        </div>
        <Button onClick={() => setCreateOpen(true)}><Bot className="mr-2 h-4 w-4" /> Новый промпт</Button>
      </div>
      {prompts === null && <Skeleton className="h-40" />}
      {prompts !== null && prompts.length === 0 && (
        <Card><CardContent className="p-8 text-center text-sm text-zinc-500">Промптов пока нет. Создайте первый — версия 1 создаётся в статусе DRAFT.</CardContent></Card>
      )}
      {prompts !== null && prompts.map((p) => (
        <Card key={p.id}>
          <CardHeader className="pb-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <CardTitle className="text-sm font-semibold">{p.name}</CardTitle>
                {p.description && <CardDescription className="text-xs">{p.description}</CardDescription>}
              </div>
              <div className="flex items-center gap-2">
                <Badge variant="outline" className="text-[10px]">{p.versions.length} верси{(p.versions.length % 10 === 1 && p.versions.length !== 11) ? "я" : (p.versions.length % 10 >= 2 && p.versions.length % 10 <= 4 && (p.versions.length < 10 || p.versions.length > 20)) ? "и" : "й"}</Badge>
                <Button variant="outline" size="sm" onClick={() => setVersionPrompt(p)}><Plus className="mr-1 h-3.5 w-3.5" /> Версия</Button>
              </div>
            </div>
          </CardHeader>
          <CardContent className="p-0">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Версия</TableHead>
                  <TableHead>Статус</TableHead>
                  <TableHead>Политика</TableHead>
                  <TableHead className="hidden sm:table-cell">Начало текста</TableHead>
                  <TableHead className="text-right">Действие</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {p.versions.map((v) => (
                  <TableRow key={v.version_number}>
                    <TableCell className="font-medium">v{v.version_number}</TableCell>
                    <TableCell>
                      <Badge variant="outline" className={cn("text-[10px]",
                        v.status === "ACTIVE" && "border-emerald-200 bg-emerald-50 text-emerald-700",
                        v.status === "DRAFT" && "border-amber-200 bg-amber-50 text-amber-700",
                        v.status === "ARCHIVED" && "border-zinc-200 bg-zinc-50 text-zinc-500")}>
                        {v.status}
                      </Badge>
                    </TableCell>
                    <TableCell className="text-xs">{v.model_policy}</TableCell>
                    <TableCell className="hidden max-w-72 truncate text-xs text-zinc-400 sm:table-cell" title={v.system_prompt_preview}>
                      {v.system_prompt_preview || "—"}
                    </TableCell>
                    <TableCell className="text-right">
                      {!v.is_active && (
                        <Button variant="outline" size="sm" disabled={busy} onClick={() => setActivateTarget({ prompt: p, v })}>
                          Активировать
                        </Button>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
                {p.versions.length === 0 && (
                  <TableRow><TableCell colSpan={5} className="text-center text-xs text-zinc-400">Версий нет</TableCell></TableRow>
                )}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      ))}

      <PromptCreateDialog open={createOpen} onOpenChange={setCreateOpen} onSaved={() => { setCreateOpen(false); load(); }} />
      <PromptVersionDialog prompt={versionPrompt} onOpenChange={(o) => { if (!o) setVersionPrompt(null); }} onSaved={() => { setVersionPrompt(null); load(); }} />

      <AlertDialog open={activateTarget !== null} onOpenChange={(o) => { if (!o) setActivateTarget(null); }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Активировать версию v{activateTarget?.v.version_number}?</AlertDialogTitle>
            <AlertDialogDescription>
              Промпт «{activateTarget?.prompt.name}»: версия v{activateTarget?.v.version_number} станет ACTIVE
              и начнёт влиять на выполнение AI-агентов немедленно. Текущая активная версия перейдёт в ARCHIVED.
              Откат — повторной активацией прежней версии.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Отмена</AlertDialogCancel>
            <AlertDialogAction disabled={busy} onClick={() => activateTarget && activate(activateTarget.prompt, activateTarget.v)}>
              Активировать
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

function PromptCreateDialog({ open, onOpenChange, onSaved }: {
  open: boolean; onOpenChange: (o: boolean) => void; onSaved: () => void;
}) {
  const { toast } = useToast();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [text, setText] = useState("");
  const [policy, setPolicy] = useState("BALANCED");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setErr(null);
    try {
      await api("/ai/prompts", { method: "POST", body: { name: name.trim(), description: description.trim(), system_prompt: text, model_policy: policy } });
      toast({ title: "Промпт создан", description: "Версия 1 в статусе DRAFT — активируйте её, когда готова." });
      setName(""); setDescription(""); setText("");
      onSaved();
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось создать промпт");
    } finally { setBusy(false); }
  }

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!busy) onOpenChange(o); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Новый промпт</DialogTitle>
          <DialogDescription>Создаётся версия 1 (DRAFT). Активация — отдельным действием.</DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <div className="space-y-1.5">
            <Label htmlFor="prompt-name">Имя (уникальное)</Label>
            <Input id="prompt-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="rfq_analyzer_v2" required />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="prompt-desc">Описание</Label>
            <Input id="prompt-desc" value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Что делает промпт" />
          </div>
          <div className="space-y-1.5">
            <Label>Политика модели</Label>
            <Select value={policy} onValueChange={setPolicy}>
              <SelectTrigger aria-label="Политика модели"><SelectValue /></SelectTrigger>
              <SelectContent>
                {MODEL_POLICIES.map((p) => <SelectItem key={p} value={p}>{p}</SelectItem>)}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="prompt-text">System prompt</Label>
            <Textarea id="prompt-text" value={text} onChange={(e) => setText(e.target.value)} rows={8} className="font-mono text-xs" required />
          </div>
          {err && <p className="text-sm text-red-600">{err}</p>}
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy}>{busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Создать</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function PromptVersionDialog({ prompt, onOpenChange, onSaved }: {
  prompt: PromptRow | null; onOpenChange: (o: boolean) => void; onSaved: () => void;
}) {
  const { toast } = useToast();
  const [text, setText] = useState("");
  const [policy, setPolicy] = useState("BALANCED");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => { setText(""); setPolicy("BALANCED"); setErr(null); }, [prompt]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!prompt) return;
    setBusy(true); setErr(null);
    try {
      const res = await api<{ version_number: number }>(`/ai/prompts/${prompt.id}/versions`, { method: "POST", body: { system_prompt: text, model_policy: policy } });
      toast({ title: `Добавлена версия v${res.version_number}`, description: "Статус DRAFT — активируйте после проверки." });
      onSaved();
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось добавить версию");
    } finally { setBusy(false); }
  }

  return (
    <Dialog open={prompt !== null} onOpenChange={(o) => { if (!busy) onOpenChange(o); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Новая версия: {prompt?.name}</DialogTitle>
          <DialogDescription>Номер присваивается автоматически (MAX+1), статус — DRAFT.</DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <div className="space-y-1.5">
            <Label>Политика модели</Label>
            <Select value={policy} onValueChange={setPolicy}>
              <SelectTrigger aria-label="Политика модели"><SelectValue /></SelectTrigger>
              <SelectContent>
                {MODEL_POLICIES.map((p) => <SelectItem key={p} value={p}>{p}</SelectItem>)}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="prompt-version-text">System prompt</Label>
            <Textarea id="prompt-version-text" value={text} onChange={(e) => setText(e.target.value)} rows={8} className="font-mono text-xs" required />
          </div>
          {err && <p className="text-sm text-red-600">{err}</p>}
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy}>{busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Добавить версию</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/* ---------- AI Evaluation / Golden Dataset (ТЗ 48-50 ч.2; Part 11 11.47-11.49) ---------- */

interface AgentRow {
  id: string; code: string; name: string; description: string | null;
  agent_type: string; status: string; autonomy_level: number | null;
}
interface GoldenCaseRow {
  id: string; agent_code: string; task_type: string | null;
  input_context: Record<string, unknown>;
  expected: { path: string; op: string; value?: unknown }[];
  notes: string | null; created_at: string;
}
interface EvalRunRow {
  id: string; agent_code: string; cases_total: number; cases_passed: number;
  score_percent: number; trigger: string; created_at: string; created_by: string;
}

const EXPECTED_OPS = ["nonempty", "eq", "ne", "len_gte", "len_lte", "len_eq", "gt", "gte", "lt", "lte", "contains", "exists"];

function EvaluationTab() {
  const { toast } = useToast();
  const [agents, setAgents] = useState<AgentRow[]>([]);
  const [cases, setCases] = useState<GoldenCaseRow[] | null>(null);
  const [runs, setRuns] = useState<EvalRunRow[]>([]);
  const [createOpen, setCreateOpen] = useState(false);
  const [runOpen, setRunOpen] = useState(false);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    apiList<AgentRow>("/ai/agents?page_size=100").then((r) => setAgents(r.rows)).catch(() => setAgents([]));
    api<GoldenCaseRow[]>("/ai/evaluation/cases").then(setCases).catch(() => setCases([]));
    api<EvalRunRow[]>("/ai/evaluation/runs").then(setRuns).catch(() => setRuns([]));
  }, []);
  useEffect(() => { load(); }, [load]);

  const agentName = (code: string) => agents.find((a) => a.code === code)?.name ?? code;

  async function runEvaluation(agentCode: string) {
    setBusy(true);
    try {
      await api("/ai/evaluation/run", { method: "POST", body: { agent_code: agentCode } });
      toast({ title: "Прогон завершён", description: `Агент ${agentCode}: результаты в истории прогонов.` });
      setRunOpen(false);
      load();
    } catch (e) {
      toast({ title: "Прогон не выполнен", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally { setBusy(false); }
  }

  async function deleteCase(c: GoldenCaseRow) {
    if (!window.confirm(`Удалить golden-кейс для ${c.agent_code}?`)) return;
    setBusy(true);
    try {
      await api(`/ai/evaluation/cases/${c.id}`, { method: "DELETE" });
      toast({ title: "Кейс удалён" });
      load();
    } catch (e) {
      toast({ title: "Не удалось удалить", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally { setBusy(false); }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold">AI Evaluation (golden dataset)</h2>
          <p className="text-xs text-zinc-500">
            Кейсы: реальная сущность + ожидания к structured output. Прогон выполняет агента через Orchestrator
            и сверяет вывод с expected. Каждый прогон — реальная AiTask с журналом в «Прогонах AI».
          </p>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" onClick={() => setRunOpen(true)}><Play className="mr-2 h-4 w-4" /> Прогон</Button>
          <Button onClick={() => setCreateOpen(true)}><Plus className="mr-2 h-4 w-4" /> Новый кейс</Button>
        </div>
      </div>

      <Card>
        <CardHeader className="pb-3"><CardTitle className="text-sm">Golden-кейсы</CardTitle></CardHeader>
        <CardContent className="p-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Агент</TableHead>
                <TableHead>Task type</TableHead>
                <TableHead className="hidden sm:table-cell">entity_id</TableHead>
                <TableHead className="text-right">Проверок</TableHead>
                <TableHead className="hidden md:table-cell">Заметка</TableHead>
                <TableHead className="text-right">Действия</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {cases === null && (
                <TableRow><TableCell colSpan={6}><Skeleton className="h-20" /></TableCell></TableRow>
              )}
              {cases !== null && cases.length === 0 && (
                <TableRow><TableCell colSpan={6} className="text-center text-sm text-zinc-400">Кейсов нет — добавьте первый golden-кейс</TableCell></TableRow>
              )}
              {cases !== null && cases.map((c) => (
                <TableRow key={c.id}>
                  <TableCell className="font-medium">{agentName(c.agent_code)}</TableCell>
                  <TableCell className="text-xs">{c.task_type ?? "—"}</TableCell>
                  <TableCell className="hidden max-w-40 truncate font-mono text-xs text-zinc-400 sm:table-cell" title={String(c.input_context?.entity_id ?? "")}>
                    {String(c.input_context?.entity_id ?? "—")}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">{c.expected?.length ?? 0}</TableCell>
                  <TableCell className="hidden max-w-48 truncate text-xs text-zinc-400 md:table-cell" title={c.notes ?? ""}>{c.notes ?? "—"}</TableCell>
                  <TableCell className="text-right">
                    <Button variant="ghost" size="icon" className="h-7 w-7 text-red-500 hover:text-red-600" title="Удалить кейс"
                            disabled={busy} onClick={() => void deleteCase(c)}>
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="pb-3">
          <CardTitle className="text-sm">История прогонов</CardTitle>
          <CardDescription className="text-xs">Регрессионная защита: сравнение score между прогонами (ТЗ 49-50 ч.2)</CardDescription>
        </CardHeader>
        <CardContent className="p-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Время</TableHead>
                <TableHead>Агент</TableHead>
                <TableHead className="text-right">Score</TableHead>
                <TableHead className="text-right">Прошло</TableHead>
                <TableHead>Триггер</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {runs.length === 0 && (
                <TableRow><TableCell colSpan={5} className="text-center text-sm text-zinc-400">Прогонов ещё не было</TableCell></TableRow>
              )}
              {runs.map((r) => (
                <TableRow key={r.id}>
                  <TableCell className="whitespace-nowrap text-xs">{fmtDateTime(r.created_at)}</TableCell>
                  <TableCell className="font-medium">{agentName(r.agent_code)}</TableCell>
                  <TableCell className="text-right">
                    <Badge variant="outline" className={cn("text-[10px]",
                      r.score_percent >= 90 && "border-emerald-200 bg-emerald-50 text-emerald-700",
                      r.score_percent >= 60 && r.score_percent < 90 && "border-amber-200 bg-amber-50 text-amber-700",
                      r.score_percent < 60 && "border-red-200 bg-red-50 text-red-700")}>
                      {r.score_percent}%
                    </Badge>
                  </TableCell>
                  <TableCell className="text-right tabular-nums">{r.cases_passed}/{r.cases_total}</TableCell>
                  <TableCell className="text-xs text-zinc-500">{r.trigger}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      <EvalCaseCreateDialog open={createOpen} onOpenChange={setCreateOpen} agents={agents} onSaved={() => { setCreateOpen(false); load(); }} />
      <EvalRunDialog open={runOpen} onOpenChange={setRunOpen} agents={agents} busy={busy} onRun={runEvaluation} />
    </div>
  );
}

function EvalCaseCreateDialog({ open, onOpenChange, agents, onSaved }: {
  open: boolean; onOpenChange: (o: boolean) => void; agents: AgentRow[]; onSaved: () => void;
}) {
  const { toast } = useToast();
  const [agentCode, setAgentCode] = useState("");
  const [entityId, setEntityId] = useState("");
  const [taskType, setTaskType] = useState("");
  const [notes, setNotes] = useState("");
  const [checks, setChecks] = useState<{ path: string; op: string; value: string }[]>([{ path: "", op: "nonempty", value: "" }]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  // Сброс формы при открытии — React-паттерн "adjust state during render"
  const [prevOpen, setPrevOpen] = useState(false);
  if (open !== prevOpen) {
    setPrevOpen(open);
    if (open) {
      setAgentCode(agents[0]?.code ?? ""); setEntityId(""); setTaskType(""); setNotes("");
      setChecks([{ path: "", op: "nonempty", value: "" }]); setErr(null);
    }
  }

  function updateCheck(i: number, patch: Partial<{ path: string; op: string; value: string }>) {
    setChecks((prev) => prev.map((c, idx) => (idx === i ? { ...c, ...patch } : c)));
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setErr(null);
    const expected = checks
      .filter((c) => c.path.trim())
      .map((c) => {
        const base: { path: string; op: string; value?: unknown } = { path: c.path.trim(), op: c.op };
        if (!["nonempty", "exists"].includes(c.op)) {
          const num = Number(c.value);
          base.value = c.value !== "" && !Number.isNaN(num) ? num : c.value;
        }
        return base;
      });
    try {
      await api("/ai/evaluation/cases", {
        method: "POST",
        body: { agent_code: agentCode, task_type: taskType.trim() || null, input_context: { entity_id: entityId.trim() }, expected, notes: notes.trim() || null },
      });
      toast({ title: "Golden-кейс создан", description: "Запустите прогон, чтобы проверить агента на реальной сущности." });
      onSaved();
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : "Не удалось создать кейс");
    } finally { setBusy(false); }
  }

  const needsValue = (op: string) => !["nonempty", "exists"].includes(op);

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!busy) onOpenChange(o); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Новый golden-кейс</DialogTitle>
          <DialogDescription>
            entity_id — реальный id сущности организации (например id RFQ из раздела Commercial).
            expected — проверки structured output агента: путь в JSON, операция, значение.
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label>Агент</Label>
              <Select value={agentCode} onValueChange={setAgentCode} required>
                <SelectTrigger aria-label="Агент"><SelectValue placeholder="Выберите агента" /></SelectTrigger>
                <SelectContent>
                  {agents.map((a) => <SelectItem key={a.id} value={a.code}>{a.name} ({a.code})</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="case-entity">entity_id (обязателен)</Label>
              <Input id="case-entity" value={entityId} onChange={(e) => setEntityId(e.target.value)} placeholder="id реальной сущности" required />
            </div>
          </div>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="case-task-type">Task type (необязательно)</Label>
              <Input id="case-task-type" value={taskType} onChange={(e) => setTaskType(e.target.value)} placeholder="по умолчанию — от агента" />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="case-notes">Заметка</Label>
              <Input id="case-notes" value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="Что проверяем" />
            </div>
          </div>
          <div className="space-y-2">
            <Label>Ожидания (expected)</Label>
            {checks.map((c, i) => (
              <div key={i} className="flex flex-wrap items-center gap-2">
                <Input value={c.path} onChange={(e) => updateCheck(i, { path: e.target.value })} placeholder="путь, напр. recommendation" className="min-w-32 flex-1" />
                <Select value={c.op} onValueChange={(op) => updateCheck(i, { op })}>
                  <SelectTrigger className="w-28" aria-label="Операция"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    {EXPECTED_OPS.map((op) => <SelectItem key={op} value={op}>{op}</SelectItem>)}
                  </SelectContent>
                </Select>
                <Input value={c.value} onChange={(e) => updateCheck(i, { value: e.target.value })}
                       placeholder={needsValue(c.op) ? "значение" : "—"} disabled={!needsValue(c.op)} className="w-32" />
                <Button type="button" variant="ghost" size="icon" className="h-8 w-8 text-red-500" title="Убрать проверку"
                        onClick={() => setChecks((prev) => prev.filter((_, idx) => idx !== i))} disabled={checks.length === 1}>
                  <Trash2 className="h-3.5 w-3.5" />
                </Button>
              </div>
            ))}
            <Button type="button" variant="outline" size="sm" onClick={() => setChecks((prev) => [...prev, { path: "", op: "nonempty", value: "" }])}>
              <Plus className="mr-1 h-3.5 w-3.5" /> Добавить проверку
            </Button>
          </div>
          {err && <p className="text-sm text-red-600">{err}</p>}
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy}>{busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Создать кейс</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function EvalRunDialog({ open, onOpenChange, agents, busy, onRun }: {
  open: boolean; onOpenChange: (o: boolean) => void; agents: AgentRow[]; busy: boolean;
  onRun: (agentCode: string) => void;
}) {
  const [agentCode, setAgentCode] = useState("");
  const [prevOpen, setPrevOpen] = useState(false);
  if (open !== prevOpen) {
    setPrevOpen(open);
    if (open) setAgentCode(agents[0]?.code ?? "");
  }
  return (
    <Dialog open={open} onOpenChange={(o) => { if (!busy) onOpenChange(o); }}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Прогон Evaluation</DialogTitle>
          <DialogDescription>
            Агент выполняется на всех golden-кейсах выбранного агента (реальные вызовы Orchestrator).
            Результаты появятся в истории прогонов и в «Прогонах AI».
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-4">
          <div className="space-y-1.5">
            <Label>Агент</Label>
            <Select value={agentCode} onValueChange={setAgentCode}>
              <SelectTrigger aria-label="Агент для прогона"><SelectValue placeholder="Выберите агента" /></SelectTrigger>
              <SelectContent>
                {agents.map((a) => <SelectItem key={a.id} value={a.code}>{a.name} ({a.code})</SelectItem>)}
              </SelectContent>
            </Select>
          </div>
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>Отмена</Button>
            <Button disabled={busy || !agentCode} onClick={() => onRun(agentCode)}>
              {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Запустить прогон
            </Button>
          </DialogFooter>
        </div>
      </DialogContent>
    </Dialog>
  );
}

/* ---------- Цепочки агентов (ТЗ 7.38-7.39; W13-5) ---------- */

interface ChainInfo {
  code: string; name: string; description: string; entity_type: string;
  steps: { agent: string; name: string }[];
}
interface ChainRunResult {
  chain: string; name: string; entity_id: string | null;
  steps: { step: number; agent: string; task_id: string; status: string;
           output_preview?: Record<string, unknown>; error?: string | null }[];
  steps_total: number; steps_completed: number;
  failed_step: string | null; completed: boolean;
}

function ChainsTab() {
  const { toast } = useToast();
  const [chains, setChains] = useState<ChainInfo[] | null>(null);
  const [runFor, setRunFor] = useState<ChainInfo | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api<ChainInfo[]>("/ai/chains").then(setChains).catch(() => setChains([]));
  }, []);
  useEffect(() => { load(); }, [load]);

  return (
    <div className="space-y-4">
      <div>
        <h2 className="text-sm font-semibold">Цепочки агентов (оркестратор)</h2>
        <p className="text-xs text-zinc-500">
          Последовательности агентов над одной сущностью (ТЗ 7.38-7.39): каждый шаг — полноценная
          AiTask с журналом в «Прогонах AI»; вывод предыдущего шага передаётся следующему как
          контекстуальная подсказка, факты каждый агент читает сам (Evidence Engine). FAILED-шаг
          останавливает цепочку честно.
        </p>
      </div>
      {chains === null && <Skeleton className="h-32" />}
      {chains !== null && chains.length === 0 && (
        <Card><CardContent className="p-8 text-center text-sm text-zinc-500">Цепочки не объявлены.</CardContent></Card>
      )}
      {chains !== null && chains.map((c) => (
        <Card key={c.code}>
          <CardHeader className="pb-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <CardTitle className="text-sm font-semibold">{c.name}</CardTitle>
                <CardDescription className="text-xs">{c.description}</CardDescription>
              </div>
              <Button variant="outline" size="sm" onClick={() => setRunFor(c)}>
                <Play className="mr-1 h-3.5 w-3.5" /> Запустить
              </Button>
            </div>
          </CardHeader>
          <CardContent>
            <div className="flex flex-wrap items-center gap-1.5 text-xs">
              <Badge variant="outline" className="text-[10px]">{c.entity_type}</Badge>
              {c.steps.map((s, i) => (
                <span key={s.agent} className="flex items-center gap-1.5">
                  {i > 0 && <span className="text-zinc-300">→</span>}
                  <Badge variant="secondary" className="text-[10px]">{s.name}</Badge>
                </span>
              ))}
            </div>
          </CardContent>
        </Card>
      ))}

      {runFor && (
        <ChainRunDialog
          chain={runFor}
          onClose={() => setRunFor(null)}
          onDone={(res) => {
            setRunFor(null);
            setBusy(false);
            toast({
              title: res.completed ? "Цепочка выполнена полностью" : `Цепочка остановлена на шаге: ${res.failed_step}`,
              description: `Шагов завершено: ${res.steps_completed}/${res.steps_total}. Каждый шаг виден в «Прогонах AI».`,
              variant: res.completed ? "default" : "destructive",
            });
          }}
          onBusy={setBusy}
          busy={busy}
        />
      )}
    </div>
  );
}

function ChainRunDialog({ chain, onClose, onDone, onBusy, busy }: {
  chain: ChainInfo;
  onClose: () => void;
  onDone: (res: ChainRunResult) => void;
  onBusy: (b: boolean) => void;
  busy: boolean;
}) {
  const { toast } = useToast();
  const [entityId, setEntityId] = useState("");
  const [err, setErr] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!entityId.trim()) { setErr("Укажите id сущности (например id документа или проекта)"); return; }
    onBusy(true); setErr(null);
    try {
      const res = await api<ChainRunResult>(`/ai/chains/${chain.code}/run`, {
        method: "POST", body: { entity_id: entityId.trim() },
      });
      onDone(res);
    } catch (e2) {
      toast({ title: "Прогон цепочки не выполнен", description: e2 instanceof Error ? e2.message : "—", variant: "destructive" });
    } finally { onBusy(false); }
  }

  return (
    <Dialog open onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Запуск: {chain.name}</DialogTitle>
          <DialogDescription>
            Целевая сущность: {chain.entity_type}. Укажите её id — цепочка выполнит шаги
            последовательно ({chain.steps.map((s) => s.name).join(" → ")}).
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <div className="space-y-1.5">
            <Label htmlFor={`chain-entity-${chain.code}`}>id сущности ({chain.entity_type})</Label>
            <Input id={`chain-entity-${chain.code}`} value={entityId} onChange={(e) => setEntityId(e.target.value)}
                   placeholder="id из раздела, где открыта сущность" />
          </div>
          {err && <p className="text-sm text-red-600">{err}</p>}
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>Отмена</Button>
            <Button type="submit" disabled={busy}>{busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Запустить цепочку</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function AuditTab() {
  const [rows, setRows] = useState<AuditRow[] | null>(null);
  useEffect(() => {
    apiList<AuditRow>("/audit-logs?page_size=50").then((r) => setRows(r.rows)).catch(() => setRows([]));
  }, []);
  if (!rows) return <Skeleton className="h-48" />;
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Неизменяемый аудит</CardTitle>
        <CardDescription>Каждое действие: actor, entity, source, request_id</CardDescription>
      </CardHeader>
      <CardContent className="p-0">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Время</TableHead>
              <TableHead>Actor</TableHead>
              <TableHead>Действие</TableHead>
              <TableHead>Сущность</TableHead>
              <TableHead>Источник</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((a) => (
              <TableRow key={a.id}>
                <TableCell className="whitespace-nowrap text-xs">{fmtDateTime(a.created_at)}</TableCell>
                <TableCell><Badge variant="secondary">{a.actor_type}</Badge></TableCell>
                <TableCell className="font-medium">{a.action}</TableCell>
                <TableCell className="text-xs">{a.entity_type}</TableCell>
                <TableCell className="text-xs text-zinc-500">{a.source}</TableCell>
              </TableRow>
            ))}
            {rows.length === 0 && (
              <TableRow><TableCell colSpan={5} className="text-center text-sm text-zinc-400">Записей нет</TableCell></TableRow>
            )}
          </TableBody>
        </Table>
      </CardContent>
    </Card>
  );
}

/* ================= Организация: реквизиты, параметры контроля, тарифы (ТЗ 5.7, 3.72-3.74) ================= */

interface OrgInfo {
  id: string;
  name: string;
  legal_name: string | null;
  inn: string | null;
  plan: string;
  subscription_status: string;
  currency: string;
  settings: Record<string, unknown> | null;
  is_demo: boolean;
}

interface TariffRow {
  code: string;
  name: string;
  monthly_price: number | null;
  currency: string;
  limits: Record<string, unknown>;
  features: string[];
  description: string | null;
}

/** Дефолты Margin Guard — зеркало бэкенда (quotes.py, domain/finance.py). */
const MARGIN_MINIMUM_DEFAULT = 18;
const MARGIN_CRITICAL_DEFAULT = 10;
/** Шаблон номера договора (contracts.py next-number). */
const CONTRACT_TEMPLATE_DEFAULT = "{SEQ}-ПО/{YYYY}";

/** Читаемые подписи лимитов тарифов — зеркало LIMIT_UNITS/FEATURE_LABELS бэкенда (core/billing.py). */
const TARIFF_LIMIT_LABELS: Record<string, string> = {
  users: "Пользователей",
  custom_roles: "Собственных ролей",
  projects: "Проектов",
  leads: "Лидов",
  rfqs: "RFQ",
  quotes: "КП",
  clients: "Клиентов",
  suppliers: "Поставщиков",
  documents: "Документов",
  ai_runs_month: "AI-запросов в месяц",
  integrations: "Интеграции и webhooks",
  api_keys: "Внешние API-ключи",
  import_export: "Импорт/экспорт данных",
  local_edition: "Локальная версия",
};

function OrgTab({ me, onRefresh }: { me: Me; onRefresh?: () => void }) {
  const { toast } = useToast();
  const [org, setOrg] = useState<OrgInfo | null>(null);
  const [orgError, setOrgError] = useState(false);
  const [tariffs, setTariffs] = useState<TariffRow[] | null>(null);
  const [name, setName] = useState("");
  const [legalName, setLegalName] = useState("");
  const [inn, setInn] = useState("");
  const [minimumMargin, setMinimumMargin] = useState(String(MARGIN_MINIMUM_DEFAULT));
  const [criticalMargin, setCriticalMargin] = useState(String(MARGIN_CRITICAL_DEFAULT));
  const [template, setTemplate] = useState(CONTRACT_TEMPLATE_DEFAULT);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const canEdit = can(me.permissions, "admin.settings");

  const load = useCallback(() => {
    setOrgError(false);
    api<OrgInfo>("/organization").then((o) => {
      setOrg(o);
      const s = o.settings ?? {};
      setName(o.name ?? "");
      setLegalName(o.legal_name ?? "");
      setInn(o.inn ?? "");
      setMinimumMargin(String(s.minimum_margin ?? MARGIN_MINIMUM_DEFAULT));
      setCriticalMargin(String(s.critical_margin ?? MARGIN_CRITICAL_DEFAULT));
      setTemplate(String(s.contract_number_template ?? CONTRACT_TEMPLATE_DEFAULT));
    }).catch(() => setOrgError(true));
    api<TariffRow[]>("/tariffs").then(setTariffs).catch(() => setTariffs([]));
  }, []);
  useEffect(() => { load(); }, [load]);

  /** PATCH только изменённых полей; settings — одним объектом (бэкенд доливает поверх). */
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!org) return;
    const trimmedName = name.trim();
    if (!trimmedName) { setError("Укажите название организации"); return; }
    const s = org.settings ?? {};
    const minVal = Number(minimumMargin.replace(",", "."));
    const critVal = Number(criticalMargin.replace(",", "."));
    if (minimumMargin.trim() === "" || !Number.isFinite(minVal) || minVal < 0 || minVal > 100) {
      setError("Минимальная маржа — число от 0 до 100"); return;
    }
    if (criticalMargin.trim() === "" || !Number.isFinite(critVal) || critVal < 0 || critVal > 100) {
      setError("Критическая маржа — число от 0 до 100"); return;
    }
    if (critVal > minVal) { setError("Критический порог не может быть выше минимального"); return; }
    setError(null);

    const body: Record<string, unknown> = {};
    if (trimmedName !== org.name) body.name = trimmedName;
    if (legalName.trim() !== (org.legal_name ?? "")) body.legal_name = legalName.trim();
    if (inn.trim() !== (org.inn ?? "")) body.inn = inn.trim();
    const settings: Record<string, unknown> = {};
    if (minVal !== Number(s.minimum_margin ?? MARGIN_MINIMUM_DEFAULT)) settings.minimum_margin = minVal;
    if (critVal !== Number(s.critical_margin ?? MARGIN_CRITICAL_DEFAULT)) settings.critical_margin = critVal;
    if (template.trim() !== String(s.contract_number_template ?? CONTRACT_TEMPLATE_DEFAULT)) settings.contract_number_template = template.trim();
    if (Object.keys(settings).length > 0) body.settings = settings;

    if (Object.keys(body).length === 0) {
      toast({ title: "Нет изменений", description: "Данные организации не менялись" });
      return;
    }
    setSaving(true);
    try {
      await api("/organization", { method: "PATCH", body });
      toast({ title: "Настройки сохранены" });
      load();
      onRefresh?.(); // me содержит название/тариф организации — обновляем через родительский механизм
    } catch (e2) {
      toast({ title: "Не удалось сохранить", description: e2 instanceof Error ? e2.message : "Ошибка", variant: "destructive" });
    } finally {
      setSaving(false);
    }
  }

  if (orgError) {
    return (
      <Card>
        <CardContent className="flex flex-col items-center gap-3 py-8 text-center">
          <p className="text-sm text-zinc-500">Не удалось загрузить данные организации</p>
          <Button size="sm" variant="outline" onClick={load}>
            <RefreshCw className="mr-1.5 h-3.5 w-3.5" /> Повторить
          </Button>
        </CardContent>
      </Card>
    );
  }
  if (!org) return <Skeleton className="h-64" />;

  return (
    <div className="space-y-4">
      {org.is_demo && (
        <div className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-800" role="status">
          Демо-стенд: изменения влияют только на демо-данные.
        </div>
      )}
      {!canEdit && (
        <div className="rounded-lg border bg-zinc-50 p-3 text-sm text-zinc-600" role="status">
          Недостаточно прав для изменения — требуется право admin.settings. Данные доступны только для просмотра.
        </div>
      )}

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Реквизиты и параметры организации</CardTitle>
          <CardDescription>
            Тариф: {org.plan} · статус: {statusLabel(org.subscription_status)}. Смена тарифа — во вкладке «Тариф»
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={submit} className="space-y-4" aria-label="Форма организации">
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
              <div className="space-y-1.5">
                <Label htmlFor="orgName">Название *</Label>
                <Input id="orgName" value={name} onChange={(e) => setName(e.target.value)}
                       disabled={!canEdit} placeholder="ООО «МодульИнжиниринг»" aria-label="Название организации" />
              </div>
              <div className="space-y-1.5 sm:col-span-2">
                <Label htmlFor="orgLegal">Юр. наименование</Label>
                <Input id="orgLegal" value={legalName} onChange={(e) => setLegalName(e.target.value)}
                       disabled={!canEdit} placeholder="Общество с ограниченной ответственностью «…»" aria-label="Юридическое наименование" />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="orgInn">ИНН</Label>
                <Input id="orgInn" value={inn} onChange={(e) => setInn(e.target.value)}
                       disabled={!canEdit} inputMode="numeric" placeholder="10 или 12 цифр" aria-label="ИНН организации" />
              </div>
            </div>

            <div className="rounded-lg border p-4">
              <h3 className="text-sm font-semibold">Параметры контроля</h3>
              <p className="mt-0.5 text-xs text-zinc-500">Пороги Margin Guard для коммерческих предложений и шаблон номера договора</p>
              <div className="mt-3 grid gap-4 sm:grid-cols-3">
                <div className="space-y-1.5">
                  <Label htmlFor="orgMinMargin">Минимальная маржа, %</Label>
                  <Input id="orgMinMargin" type="number" min={0} max={100} step="0.5" value={minimumMargin}
                         onChange={(e) => setMinimumMargin(e.target.value)} disabled={!canEdit}
                         aria-label="Минимальная маржа, процент" />
                  <p className="text-xs text-zinc-400">
                    Ниже порога — КП требует согласования (по умолчанию {MARGIN_MINIMUM_DEFAULT}%)
                  </p>
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="orgCritMargin">Критическая маржа, %</Label>
                  <Input id="orgCritMargin" type="number" min={0} max={100} step="0.5" value={criticalMargin}
                         onChange={(e) => setCriticalMargin(e.target.value)} disabled={!canEdit}
                         aria-label="Критическая маржа, процент" />
                  <p className="text-xs text-zinc-400">
                    Ниже порога — отправка КП блокируется (по умолчанию {MARGIN_CRITICAL_DEFAULT}%)
                  </p>
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="orgTemplate">Шаблон номера договора</Label>
                  <Input id="orgTemplate" value={template} onChange={(e) => setTemplate(e.target.value)}
                         disabled={!canEdit} placeholder={CONTRACT_TEMPLATE_DEFAULT} aria-label="Шаблон номера договора" />
                  <p className="text-xs text-zinc-400">
                    Токены: <code className="font-mono">{"{SEQ} {YYYY} {MM} {DD}"}</code> — пример: {CONTRACT_TEMPLATE_DEFAULT}
                  </p>
                </div>
              </div>
            </div>

            {error && <p className="text-sm text-red-600">{error}</p>}

            {canEdit && (
              <div className="flex justify-end">
                <Button type="submit" disabled={saving}>
                  {saving && <Loader2 className="mr-2 h-4 w-4 animate-spin" />} Сохранить
                </Button>
              </div>
            )}
          </form>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Тарифные планы</CardTitle>
          <CardDescription>
            Справочник тарифов: цена, лимиты и возможности (read-only). Оплата и смена — во вкладке «Тариф»
          </CardDescription>
        </CardHeader>
        <CardContent>
          {tariffs === null ? (
            <Skeleton className="h-40 w-full" />
          ) : tariffs.length === 0 ? (
            <div className="rounded-lg border border-dashed p-6 text-center text-sm text-zinc-500">
              Тарифные планы пока не настроены — действуют базовый тариф и пробный период.
            </div>
          ) : (
            <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
              {tariffs.map((t) => (
                <div key={t.code}
                     className={cn("flex flex-col rounded-lg border p-4", t.code === org.plan && "border-emerald-300 bg-emerald-50/40")}>
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-medium">{t.name}</span>
                    {t.code === org.plan
                      ? <Badge className="bg-emerald-100 text-emerald-800 hover:bg-emerald-100 text-[10px]">Текущий</Badge>
                      : <Badge variant="outline" className="text-[10px]">{t.code}</Badge>}
                  </div>
                  {t.description && <p className="mt-1 text-xs leading-snug text-zinc-500">{t.description}</p>}
                  <div className="mt-2 text-xl font-bold">
                    {t.monthly_price ? fmtMoney(t.monthly_price, t.currency) : "Бесплатно"}
                    <span className="ml-1 text-xs font-normal text-zinc-500">/мес</span>
                  </div>
                  {Object.keys(t.limits ?? {}).length > 0 && (
                    <div className="mt-3 space-y-1 text-xs text-zinc-600">
                      {Object.entries(t.limits).map(([key, value]) => (
                        <div key={key} className="flex items-center justify-between gap-2">
                          <span>{TARIFF_LIMIT_LABELS[key] ?? key}</span>
                          <span className="font-medium">
                            {typeof value === "boolean" ? (value ? "включено" : "нет") : fmtNum(value)}
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                  {(t.features ?? []).length > 0 && (
                    <ul className="mt-3 space-y-1 border-t pt-2 text-xs text-zinc-600">
                      {t.features.map((f, i) => (
                        <li key={i} className="flex items-start gap-1.5">
                          <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-600" /> {f}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

/* ================= Безопасность: журнал событий входа (ТЗ 13.48) ================= */

interface SecurityLogRow {
  id: string;
  event_type: string;
  user_id: string | null;
  details: Record<string, unknown> | null;
  ip: string | null;
  created_at: string;
}

/** Человекочитаемые подписи security-событий (модель SecurityLog). */
const SECURITY_EVENT_LABELS: Record<string, string> = {
  LOGIN: "Вход",
  LOGIN_FAILED: "Неудачный вход",
  ACCESS_DENIED: "Доступ запрещён",
  TOKEN_REVOKED: "Токен отозван",
  SUSPICIOUS: "Подозрительная активность",
};

const SECURITY_EVENT_TONES: Record<string, string> = {
  LOGIN: "bg-emerald-50 text-emerald-700 border-emerald-200",
  LOGIN_FAILED: "bg-red-50 text-red-700 border-red-200",
  ACCESS_DENIED: "bg-amber-50 text-amber-700 border-amber-200",
  TOKEN_REVOKED: "bg-zinc-100 text-zinc-700 border-zinc-200",
  SUSPICIOUS: "bg-red-50 text-red-700 border-red-200",
};

/** Кто совершил событие: данные из details (email/логин при неудачной попытке) или ID пользователя. */
function securityActor(row: SecurityLogRow): string {
  const d = row.details ?? {};
  if (typeof d.email === "string" && d.email) return d.email;
  if (typeof d.login === "string" && d.login) {
    return typeof d.company_code === "string" && d.company_code ? `${d.login} · ${d.company_code}` : d.login;
  }
  return row.user_id ? `ID ${row.user_id.slice(0, 8)}…` : "—";
}

/** Дополнительный контекст события (режим входа и т.п.). */
function securityDetails(row: SecurityLogRow): string | null {
  const d = row.details ?? {};
  const parts: string[] = [];
  if (d.mode === "EMPLOYEE") parts.push("вход сотрудника");
  return parts.length > 0 ? parts.join(", ") : null;
}

/** Двухфакторная аутентификация: статус из GET /auth/me (mfa_enabled) + диалог настройки (ТЗ Part 13, задача 26-g). */
function MfaSection() {
  const [mfaEnabled, setMfaEnabled] = useState<boolean | null>(null);
  const [open, setOpen] = useState(false);

  const load = useCallback(() => {
    api<{ mfa_enabled?: boolean }>("/auth/me")
      .then((r) => setMfaEnabled(Boolean(r.mfa_enabled)))
      .catch(() => setMfaEnabled(false));
  }, []);
  useEffect(() => { load(); }, [load]);

  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
        <div className="space-y-1">
          <CardTitle className="text-base">Двухфакторная аутентификация</CardTitle>
          <CardDescription>
            Второй фактор при входе — одноразовый код из приложения-аутентификатора (TOTP)
          </CardDescription>
        </div>
        {mfaEnabled !== null && (
          <Badge variant={mfaEnabled ? "default" : "secondary"}>
            {mfaEnabled ? "Включена" : "Отключена"}
          </Badge>
        )}
      </CardHeader>
      <CardContent className="flex flex-wrap items-center gap-3">
        <Button size="sm" onClick={() => setOpen(true)}>
          <KeyRound className="mr-1.5 h-3.5 w-3.5" /> Настроить
        </Button>
        <span className="text-xs text-zinc-400">
          {mfaEnabled ? "Отключить можно по текущему коду из приложения" : "Рекомендуется для всех пользователей"}
        </span>
      </CardContent>
      <MfaSetupDialog open={open} onOpenChange={setOpen} onChanged={load} />
    </Card>
  );
}

function SecurityTab({ me }: { me: Me }) {
  const canView = can(me.permissions, "admin.audit");
  const [rows, setRows] = useState<SecurityLogRow[] | null>(null);
  const [loadError, setLoadError] = useState(false);

  // Эндпоинт отдаёт до 100 последних событий (сортировка по дате — на бэкенде), без пагинации
  const load = useCallback(() => {
    api<SecurityLogRow[]>("/security-logs")
      .then((data) => { setRows(data); setLoadError(false); })
      .catch(() => { setRows([]); setLoadError(true); });
  }, []);
  useEffect(() => {
    if (canView) load();
  }, [canView, load]);

  // Журнал — при праве admin.audit; блок MFA показывается всем (задача 26-g)
  const journal = (() => {
    if (!canView) {
      return (
        <Card>
          <CardContent className="py-8 text-center text-sm text-zinc-500">
            Нет права на просмотр журнала безопасности (admin.audit)
          </CardContent>
        </Card>
      );
    }
    if (rows === null) return <Skeleton className="h-64" />;

    return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
        <div className="space-y-1">
          <CardTitle className="text-base">Журнал безопасности</CardTitle>
          <CardDescription>
            События входа и доступа: успешные и неудачные попытки входа, отказы в доступе, отзыв токенов
          </CardDescription>
        </div>
        <Button size="sm" variant="outline" onClick={load}>
          <RefreshCw className="mr-1.5 h-3.5 w-3.5" /> Обновить
        </Button>
      </CardHeader>
      <CardContent className="p-0">
        {loadError && (
          <p className="px-6 pt-4 text-sm text-red-600">Не удалось загрузить журнал — попробуйте обновить</p>
        )}
        <div className="max-h-96 overflow-y-auto">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Событие</TableHead>
                <TableHead>Пользователь</TableHead>
                <TableHead>IP</TableHead>
                <TableHead>Дата</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((row) => {
                const details = securityDetails(row);
                return (
                  <TableRow key={row.id}>
                    <TableCell>
                      <Badge variant="outline"
                             className={SECURITY_EVENT_TONES[row.event_type] ?? "bg-zinc-100 text-zinc-700 border-zinc-200"}>
                        {SECURITY_EVENT_LABELS[row.event_type] ?? row.event_type}
                      </Badge>
                    </TableCell>
                    <TableCell className="text-sm">
                      {securityActor(row)}
                      {details && <div className="text-xs text-zinc-400">{details}</div>}
                    </TableCell>
                    <TableCell className="font-mono text-xs">{row.ip ?? "—"}</TableCell>
                    <TableCell className="whitespace-nowrap text-xs">{fmtDateTime(row.created_at)}</TableCell>
                  </TableRow>
                );
              })}
              {rows.length === 0 && (
                <TableRow>
                  <TableCell colSpan={4} className="py-6 text-center text-sm text-zinc-400">
                    Событий пока нет — журнал заполняется при входах в систему
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </div>
      </CardContent>
    </Card>
    );
  })();

  return (
    <div className="space-y-4">
      <MfaSection />
      {journal}
    </div>
  );
}

/* ================= Каналы уведомлений (MASTER SPEC W2/H-5) ================= */

interface NotificationChannelRow {
  id: string; type: string; status: string;
  configuration: Record<string, unknown>;
  categories: string[];
  created_at?: string;
}
interface NotificationDeliveryRow {
  id: string; notification_type: string; severity: string; title: string;
  entity_type: string | null; entity_id: string | null;
  status: string; error: string | null; created_at: string;
}

function deliveryTone(status: string): "default" | "secondary" | "destructive" {
  if (status === "SENT") return "default";
  if (status === "FAILED") return "destructive";
  return "secondary";
}

function NotificationChannelsTab({ me }: { me: Me }) {
  const { toast } = useToast();
  const [rows, setRows] = useState<NotificationChannelRow[] | null>(null);
  const [open, setOpen] = useState(false);
  const [ctype, setCtype] = useState("EMAIL");
  const [cfg, setCfg] = useState("");
  const [categories, setCategories] = useState("");
  const [busy, setBusy] = useState(false);
  const [deliveriesFor, setDeliveriesFor] = useState<string | null>(null);
  const [deliveries, setDeliveries] = useState<NotificationDeliveryRow[] | null>(null);

  const canManage = can(me.permissions, "integration.manage");
  const canRead = can(me.permissions, "integration.read");

  const load = useCallback(() => {
    api<NotificationChannelRow[]>("/notification-channels")
      .then((r) => setRows(Array.isArray(r) ? r : []))
      .catch(() => setRows([]));
  }, []);

  useEffect(() => {
    if (canRead) load();
  }, [canRead, load]);

  const loadDeliveries = useCallback((id: string) => {
    setDeliveries(null);
    apiList<NotificationDeliveryRow>(`/notification-channels/${id}/deliveries?page_size=20`)
      .then((r) => setDeliveries(r.rows))
      .catch(() => setDeliveries([]));
  }, []);

  const create = async () => {
    setBusy(true);
    try {
      const configuration = JSON.parse(cfg || "{}");
      await api("/notification-channels", {
        method: "POST",
        body: { type: ctype, configuration,
                categories: categories.split(",").map((s) => s.trim()).filter(Boolean) },
      });
      toast({ title: "Канал создан", description: "Доставки журналируются честно (SENT/FAILED/SKIPPED)" });
      setOpen(false);
      setCfg("");
      load();
    } catch (e) {
      toast({ title: "Не удалось создать канал", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally {
      setBusy(false);
    }
  };

  const toggle = async (row: NotificationChannelRow) => {
    try {
      await api(`/notification-channels/${row.id}`, {
        method: "PATCH", body: { enabled: row.status !== "ACTIVE" } });
      load();
    } catch (e) {
      toast({ title: "Не удалось изменить", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    }
  };

  const remove = async (row: NotificationChannelRow) => {
    try {
      await api(`/notification-channels/${row.id}`, { method: "DELETE" });
      toast({ title: "Канал удалён" });
      load();
    } catch (e) {
      toast({ title: "Не удалось удалить", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    }
  };

  if (!canRead) {
    return (
      <Card><CardContent className="py-8 text-center text-sm text-zinc-500">
        Нет права на просмотр каналов (integration.read)
      </CardContent></Card>
    );
  }
  if (rows === null) return <Skeleton className="h-64" />;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="text-sm text-zinc-500">
          Внешние каналы доставки уведомлений: email (SMTP), Telegram (Bot API), webhook (HMAC+SSRF).
          Отсутствие настроенных credentials фиксируется как SKIPPED — успех не имитируется.
        </div>
        {canManage && (
          <Button size="sm" onClick={() => setOpen(true)}><Plus className="mr-1 h-4 w-4" /> Добавить канал</Button>
        )}
      </div>
      {rows.length === 0 && (
        <Card><CardContent className="py-8 text-center text-sm text-zinc-500">
          Внешние каналы не настроены — уведомления доставляются только в интерфейсе.
        </CardContent></Card>
      )}
      {rows.map((row) => (
        <Card key={row.id}>
          <CardContent className="p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Badge variant="outline">{row.type}</Badge>
                <Badge variant={row.status === "ACTIVE" ? "default" : "secondary"}>{row.status}</Badge>
                {row.categories.length > 0 && (
                  <span className="text-xs text-zinc-500">категории: {row.categories.join(", ")}</span>
                )}
              </div>
              {canManage && (
                <div className="flex gap-2">
                  <Button size="sm" variant="outline" onClick={() => toggle(row)}>
                    {row.status === "ACTIVE" ? "Отключить" : "Включить"}
                  </Button>
                  <Button size="sm" variant="outline" onClick={() => {
                    setDeliveriesFor(deliveriesFor === row.id ? null : row.id);
                    if (deliveriesFor !== row.id) loadDeliveries(row.id);
                  }}>
                    Журнал доставок
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => remove(row)} aria-label="Удалить канал">
                    <Trash2 className="h-4 w-4" />
                  </Button>
                </div>
              )}
            </div>
            <div className="mt-2 font-mono text-xs text-zinc-500">
              {Object.entries(row.configuration).map(([k, v]) => `${k}=${String(v)}`).join(" · ")}
            </div>
            {deliveriesFor === row.id && (
              <div className="mt-3 max-h-96 overflow-y-auto rounded-md border">
                {deliveries === null && <div className="p-3 text-sm text-zinc-400"><Loader2 className="mr-1 inline h-3 w-3 animate-spin" /> загрузка…</div>}
                {deliveries?.length === 0 && <div className="p-3 text-sm text-zinc-400">Доставок пока не было</div>}
                {deliveries?.map((d) => (
                  <div key={d.id} className="flex items-start justify-between gap-3 border-b px-3 py-2 last:border-b-0">
                    <div className="min-w-0">
                      <div className="truncate text-sm font-medium">{d.title}</div>
                      <div className="text-xs text-zinc-500">
                        {d.notification_type} · {fmtDateTime(d.created_at)}
                        {d.error ? ` · ${d.error.slice(0, 160)}` : ""}
                      </div>
                    </div>
                    <Badge variant={deliveryTone(d.status)}>{d.status}</Badge>
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>
      ))}

      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Новый канал уведомлений</DialogTitle>
            <DialogDescription>
              Секреты (password, bot_token) шифруются Fernet и маскируются в ответах.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <div>
              <Label>Тип канала</Label>
              <Select value={ctype} onValueChange={setCtype}>
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="EMAIL">EMAIL (SMTP)</SelectItem>
                  <SelectItem value="TELEGRAM">TELEGRAM (Bot API)</SelectItem>
                  <SelectItem value="WEBHOOK">WEBHOOK (HTTP POST + HMAC)</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <div>
              <Label>Конфигурация (JSON)</Label>
              <Input
                value={cfg} onChange={(e) => setCfg(e.target.value)}
                placeholder={ctype === "EMAIL"
                  ? '{"host":"smtp.example.com","port":587,"username":"bot@example.com","password":"…","from_email":"bot@example.com","to_addrs":["pm@example.com"]}'
                  : ctype === "TELEGRAM" ? '{"chat_id":"424242","bot_token":"…"}' : '{"url":"https://…","secret":"…"}'}
              />
            </div>
            <div>
              <Label>Категории (через запятую; пусто = все)</Label>
              <Input value={categories} onChange={(e) => setCategories(e.target.value)}
                     placeholder="CRITICAL_ISSUE, APPROVAL, DEADLINE" />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setOpen(false)}>Отмена</Button>
            <Button onClick={create} disabled={busy}><Loader2 className={cn("mr-1 h-4 w-4", busy ? "animate-spin" : "hidden")} /> Создать</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

/* ================= База знаний (MASTER SPEC W7) ================= */

interface KnowledgeRow {
  id: string; type: string; title: string; content_preview?: string; content?: string;
  status: string; entity_type?: string | null; entity_id?: string | null;
  confidence?: number | null; is_confirmed?: boolean;
}
interface KnowledgeRevisionRow {
  version_number: number; action: string; title: string; content: string;
  status: string; reason: string | null; changed_by: string | null; created_at: string;
}
interface KnowledgeUsageRow {
  id: string; used_by_type: string; user_id: string | null; agent_code: string | null;
  context_entity_type: string | null; context_entity_id: string | null;
  query: string | null; created_at: string;
}

function knowledgeTone(status: string): "default" | "secondary" | "destructive" | "outline" {
  if (status === "APPROVED") return "default";
  if (status === "REJECTED") return "destructive";
  if (status === "CANDIDATE") return "secondary";
  return "outline";
}

function KnowledgeTab({ me }: { me: Me }) {
  const { toast } = useToast();
  const [rows, setRows] = useState<KnowledgeRow[] | null>(null);
  const [q, setQ] = useState("");
  const [statusFilter, setStatusFilter] = useState("APPROVED");
  const [meta, setMeta] = useState<{ mode?: string; semantic?: string } | null>(null);
  const [revisionsFor, setRevisionsFor] = useState<string | null>(null);
  const [revisions, setRevisions] = useState<KnowledgeRevisionRow[] | null>(null);
  const [usageFor, setUsageFor] = useState<string | null>(null);
  const [usage, setUsage] = useState<KnowledgeUsageRow[] | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const canRead = can(me.permissions, "knowledge.read");
  const canManage = can(me.permissions, "knowledge.create");

  const load = useCallback(() => {
    const params = new URLSearchParams({ q, status: statusFilter, limit: "50" });
    api<{ items: KnowledgeRow[]; meta: Record<string, string> }>(`/knowledge/search?${params}`)
      .then((r) => { setRows(r.items ?? []); setMeta(r.meta ?? null); })
      .catch(() => setRows([]));
  }, [q, statusFilter]);

  useEffect(() => {
    if (canRead) load();
  }, [canRead, load]);

  const act = async (row: KnowledgeRow, action: "approve" | "reject" | "archive") => {
    let reason = "";
    if (action !== "approve") {
      reason = window.prompt(action === "reject" ? "Причина отклонения (обязательна):" : "Причина отзыва (обязательна):") ?? "";
      if (!reason.trim()) return;
    }
    setBusyId(row.id);
    try {
      await api(`/knowledge/${row.id}/${action}`, { method: "POST", body: reason ? { reason } : {} });
      toast({ title: "Статус обновлён", description: `${row.title} → ${action.toUpperCase()}` });
      load();
    } catch (e) {
      toast({ title: "Не удалось выполнить", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally {
      setBusyId(null);
    }
  };

  const loadRevisions = (id: string) => {
    setRevisions(null);
    api<KnowledgeRevisionRow[]>(`/knowledge/${id}/revisions`)
      .then((r) => setRevisions(Array.isArray(r) ? r : []))
      .catch(() => setRevisions([]));
  };
  const loadUsage = (id: string) => {
    setUsage(null);
    api<KnowledgeUsageRow[]>(`/knowledge/${id}/usage`)
      .then((r) => setUsage(Array.isArray(r) ? r : []))
      .catch(() => setUsage([]));
  };

  if (!canRead) {
    return (
      <Card><CardContent className="py-8 text-center text-sm text-zinc-500">
        Нет права на базу знаний (knowledge.read)
      </CardContent></Card>
    );
  }

  return (
    <div className="space-y-4">
      <Card>
        <CardContent className="flex flex-wrap items-end gap-3 p-4">
          <div className="min-w-56 flex-1">
            <Label>Поиск (keyword + метаданные)</Label>
            <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="например: маржа, замена, аналог…" />
          </div>
          <div>
            <Label>Статус</Label>
            <Select value={statusFilter} onValueChange={setStatusFilter}>
              <SelectTrigger className="w-44"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="APPROVED">Подтверждённые</SelectItem>
                <SelectItem value="CANDIDATE">Кандидаты (AI)</SelectItem>
                <SelectItem value="REJECTED">Отклонённые</SelectItem>
                <SelectItem value="ARCHIVED">Архив/отозванные</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <div className="text-xs text-zinc-500">
            режим: {meta?.mode ?? "—"}
            {meta?.semantic === "unavailable_mock_embeddings" && " · семантика недоступна (mock-эмбеддинги)"}
          </div>
        </CardContent>
      </Card>

      {rows === null && <Skeleton className="h-64" />}
      {rows?.length === 0 && (
        <Card><CardContent className="py-8 text-center text-sm text-zinc-500">Ничего не найдено</CardContent></Card>
      )}
      {rows?.map((row) => (
        <Card key={row.id}>
          <CardContent className="p-4">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant={knowledgeTone(row.status)}>{row.status}</Badge>
                  <Badge variant="outline" className="text-[10px]">{row.type}</Badge>
                  <span className="text-sm font-semibold">{row.title}</span>
                </div>
                <p className="mt-1 max-w-3xl text-xs leading-relaxed text-zinc-600">
                  {row.content_preview ?? row.content ?? ""}
                </p>
              </div>
              {canManage && (
                <div className="flex flex-wrap gap-2">
                  {(row.status === "CANDIDATE" || row.status === "RAW") && (
                    <Button size="sm" onClick={() => act(row, "approve")} disabled={busyId === row.id}>Подтвердить</Button>
                  )}
                  {(row.status === "CANDIDATE" || row.status === "RAW") && (
                    <Button size="sm" variant="outline" onClick={() => act(row, "reject")} disabled={busyId === row.id}>Отклонить</Button>
                  )}
                  {row.status === "APPROVED" && (
                    <Button size="sm" variant="outline" onClick={() => act(row, "archive")} disabled={busyId === row.id}>Отозвать</Button>
                  )}
                  <Button size="sm" variant="ghost" onClick={() => {
                    setRevisionsFor(revisionsFor === row.id ? null : row.id);
                    if (revisionsFor !== row.id) loadRevisions(row.id);
                  }}>Ревизии</Button>
                  <Button size="sm" variant="ghost" onClick={() => {
                    setUsageFor(usageFor === row.id ? null : row.id);
                    if (usageFor !== row.id) loadUsage(row.id);
                  }}>Использование</Button>
                </div>
              )}
            </div>
            {revisionsFor === row.id && (
              <div className="mt-3 max-h-72 overflow-y-auto rounded-md border text-xs">
                {revisions === null && <div className="p-2 text-zinc-400">загрузка…</div>}
                {revisions?.length === 0 && <div className="p-2 text-zinc-400">Ревизий нет (создано до включения версионности)</div>}
                {revisions?.map((r) => (
                  <div key={r.version_number} className="border-b px-3 py-2 last:border-b-0">
                    <div className="flex items-center gap-2">
                      <Badge variant="outline" className="text-[10px]">v{r.version_number}</Badge>
                      <Badge variant="secondary" className="text-[10px]">{r.action}</Badge>
                      <span className="text-zinc-500">{fmtDateTime(r.created_at)}</span>
                    </div>
                    <div className="mt-1 text-zinc-700">{r.title}</div>
                    {r.reason && <div className="text-zinc-500">Причина: {r.reason}</div>}
                  </div>
                ))}
              </div>
            )}
            {usageFor === row.id && (
              <div className="mt-3 max-h-72 overflow-y-auto rounded-md border text-xs">
                {usage === null && <div className="p-2 text-zinc-400">загрузка…</div>}
                {usage?.length === 0 && <div className="p-2 text-zinc-400">Использований не зафиксировано</div>}
                {usage?.map((u) => (
                  <div key={u.id} className="flex items-center justify-between border-b px-3 py-2 last:border-b-0">
                    <div>
                      <Badge variant={u.used_by_type === "AGENT" ? "secondary" : "outline"} className="text-[10px]">
                        {u.used_by_type}{u.agent_code ? `: ${u.agent_code}` : ""}
                      </Badge>
                      {u.query && <span className="ml-2 text-zinc-600">«{u.query.slice(0, 80)}»</span>}
                    </div>
                    <span className="text-zinc-500">{fmtDateTime(u.created_at)}</span>
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>
      ))}
    </div>
  );
}

/* ================= Задания / DLQ (MASTER SPEC W9) ================= */

interface JobRow {
  id: string; job_type: string; queue: string; status: string;
  attempts: number; max_attempts: number; error: string | null; error_code: string | null;
  idempotency_key: string | null; created_at: string; completed_at: string;
}

function JobsTab({ me }: { me: Me }) {
  const { toast } = useToast();
  const [status, setStatus] = useState("FAILED");
  const [rows, setRows] = useState<JobRow[] | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const canMonitor = can(me.permissions, "admin.monitoring");

  const load = useCallback(() => {
    apiList<JobRow>(`/admin/jobs?status=${status}&page_size=50`)
      .then((r) => setRows(r.rows))
      .catch(() => setRows([]));
  }, [status]);

  useEffect(() => {
    if (canMonitor) load();
  }, [canMonitor, load]);

  const requeue = async (row: JobRow) => {
    setBusyId(row.id);
    try {
      await api(`/admin/jobs/${row.id}/requeue`, { method: "POST" });
      toast({ title: "Задание возвращено в очередь", description: row.job_type });
      load();
    } catch (e) {
      toast({ title: "Не удалось вернуть в очередь", description: e instanceof Error ? e.message : "—", variant: "destructive" });
    } finally {
      setBusyId(null);
    }
  };

  if (!canMonitor) {
    return (
      <Card><CardContent className="py-8 text-center text-sm text-zinc-500">
        Нет права admin.monitoring
      </CardContent></Card>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <Label>Статус</Label>
        <Select value={status} onValueChange={setStatus}>
          <SelectTrigger className="w-44"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value="FAILED">FAILED (dead-letter)</SelectItem>
            <SelectItem value="RETRYING">RETRYING</SelectItem>
            <SelectItem value="QUEUED">QUEUED</SelectItem>
            <SelectItem value="RUNNING">RUNNING</SelectItem>
            <SelectItem value="COMPLETED">COMPLETED</SelectItem>
          </SelectContent>
        </Select>
        <Button size="sm" variant="outline" onClick={load}><RefreshCw className="mr-1 h-3.5 w-3.5" /> Обновить</Button>
        <span className="text-xs text-zinc-500">
          FAILED-задания возвращаются в очередь осознанно (аудит REQUEUE); идемпотентные ключи предотвращают дубли.
        </span>
      </div>
      {rows === null && <Skeleton className="h-64" />}
      {rows?.length === 0 && (
        <Card><CardContent className="py-8 text-center text-sm text-zinc-500">Заданий в этом статусе нет</CardContent></Card>
      )}
      {rows && rows.length > 0 && (
        <div className="max-h-96 overflow-y-auto rounded-md border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Тип</TableHead>
                <TableHead>Статус</TableHead>
                <TableHead>Попытки</TableHead>
                <TableHead>Ошибка</TableHead>
                <TableHead>Создано</TableHead>
                <TableHead />
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((j) => (
                <TableRow key={j.id}>
                  <TableCell className="font-mono text-xs">{j.job_type}</TableCell>
                  <TableCell><Badge variant={j.status === "FAILED" ? "destructive" : "secondary"}>{j.status}</Badge></TableCell>
                  <TableCell className="text-xs">{j.attempts}/{j.max_attempts}</TableCell>
                  <TableCell className="max-w-72 truncate text-xs text-zinc-500" title={j.error ?? ""}>
                    {j.error_code ? `${j.error_code}: ` : ""}{(j.error ?? "").slice(0, 120)}
                  </TableCell>
                  <TableCell className="text-xs">{fmtDateTime(j.created_at)}</TableCell>
                  <TableCell>
                    {(j.status === "FAILED" || j.status === "RETRYING") && (
                      <Button size="sm" variant="outline" onClick={() => requeue(j)} disabled={busyId === j.id}>
                        <RefreshCw className="mr-1 h-3 w-3" /> В очередь
                      </Button>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </div>
  );
}

/* ---------- W16 Module A: Холдинговая иерархия (R-02-061, ТЗ ч.2 §61) ---------- */

type HoldingOrgRow = {
  id: string; name: string; org_code: string | null; status: string; plan?: string;
  parent_org_id?: string | null; children?: HoldingOrgRow[];
};

function HoldingNode({
  node, depth, currentOrgId, canManage, onChanged,
}: {
  node: HoldingOrgRow; depth: number; currentOrgId: string; canManage: boolean; onChanged: () => void;
}) {
  const { toast } = useToast();
  const [busy, setBusy] = useState(false);
  const detach = async () => {
    setBusy(true);
    try {
      await api(`/organization/${node.id}/holding`, { method: "PATCH", body: { parent_org_id: null } });
      toast({ title: "Организация отвязана от холдинга" });
      onChanged();
    } catch (e) {
      toast({ title: "Не удалось отвязать", description: String((e as Error).message), variant: "destructive" });
    } finally { setBusy(false); }
  };
  return (
    <div className={depth > 0 ? "ml-5 border-l pl-4" : ""}>
      <div className="flex flex-wrap items-center gap-2 py-1.5">
        <Badge variant={node.id === currentOrgId ? "default" : "outline"}>
          {node.id === currentOrgId ? "текущая" : node.org_code || "—"}
        </Badge>
        <span className="text-sm font-medium">{node.name}</span>
        <Badge variant="secondary" className="text-[11px]">{statusLabel(node.status)}</Badge>
        {canManage && node.id !== currentOrgId && depth > 0 && (
          <Button size="sm" variant="ghost" disabled={busy} onClick={detach}>
            <Trash2 className="mr-1 h-3.5 w-3.5" /> Отвязать
          </Button>
        )}
      </div>
      {(node.children ?? []).map((c) => (
        <HoldingNode key={c.id} node={c} depth={depth + 1} currentOrgId={currentOrgId} canManage={canManage} onChanged={onChanged} />
      ))}
    </div>
  );
}

function HoldingTab({ me }: { me: Me }) {
  const { toast } = useToast();
  const [tree, setTree] = useState<HoldingOrgRow | null>(null);
  const [currentOrgId, setCurrentOrgId] = useState("");
  const [effective, setEffective] = useState<{ settings: Record<string, unknown>; depth: number; inherited_from: HoldingOrgRow[] } | null>(null);
  const [loading, setLoading] = useState(true);
  const canManage = can(me.permissions, "holding.manage");
  const [name, setName] = useState("");
  const [adminEmail, setAdminEmail] = useState("");
  const [adminPassword, setAdminPassword] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    setLoading(true);
    Promise.all([
      api<{ root: HoldingOrgRow; current_org_id: string }>("/organization/tree"),
      api<{ settings: Record<string, unknown>; depth: number; inherited_from: HoldingOrgRow[] }>("/organization/effective-settings").catch(() => null),
    ]).then(([t, eff]) => {
      setTree(t.root); setCurrentOrgId(t.current_org_id); setEffective(eff);
    }).catch((e) => toast({ title: "Холдинг недоступен", description: String((e as Error).message), variant: "destructive" }))
      .finally(() => setLoading(false));
  }, [toast]);
  useEffect(() => { load(); }, [load]);

  const createChild = async () => {
    setBusy(true);
    try {
      const res = await api<HoldingOrgRow>("/organization/children", {
        method: "POST", body: { name, admin_email: adminEmail, admin_password: adminPassword },
      });
      toast({ title: "Компания создана", description: `Код для входа сотрудников: ${res.org_code}` });
      setName(""); setAdminEmail(""); setAdminPassword("");
      load();
    } catch (e) {
      toast({ title: "Не удалось создать компанию", description: String((e as Error).message), variant: "destructive" });
    } finally { setBusy(false); }
  };

  if (loading) return <Skeleton className="h-64" />;
  return (
    <div className="grid gap-4 md:grid-cols-2">
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Структура холдинга</CardTitle>
          <CardDescription>Holding → компании. Данные изолированы; наследуются только настройки.</CardDescription>
        </CardHeader>
        <CardContent>
          {tree ? (
            <HoldingNode node={tree} depth={0} currentOrgId={currentOrgId} canManage={canManage} onChanged={load} />
          ) : (
            <p className="text-sm text-zinc-500">Дерево недоступно.</p>
          )}
        </CardContent>
      </Card>
      <div className="space-y-4">
        {canManage && (
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Добавить компанию</CardTitle>
              <CardDescription>Создаётся org с собственным кодом входа и владельцем.</CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              <div className="space-y-1.5">
                <Label htmlFor="hold-name">Название компании</Label>
                <Input id="hold-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="Company B (монтаж)" />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="hold-email">Email владельца</Label>
                <Input id="hold-email" type="email" value={adminEmail} onChange={(e) => setAdminEmail(e.target.value)} placeholder="owner@company-b.ru" />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="hold-pass">Пароль владельца (мин. 8 символов)</Label>
                <Input id="hold-pass" type="password" value={adminPassword} onChange={(e) => setAdminPassword(e.target.value)} />
              </div>
              <Button disabled={busy || !name || !adminEmail || adminPassword.length < 8} onClick={createChild}>
                {busy ? <Loader2 className="mr-1 h-4 w-4 animate-spin" /> : <Plus className="mr-1 h-4 w-4" />}
                Создать компанию
              </Button>
            </CardContent>
          </Card>
        )}
        <Card>
          <CardHeader>
            <CardTitle className="text-base">Эффективные настройки</CardTitle>
            <CardDescription>
              Наследование root → org (приоритет у своей org).
              {effective ? ` Уровней наследования: ${effective.depth}.` : ""}
            </CardDescription>
          </CardHeader>
          <CardContent>
            <pre className="max-h-64 overflow-auto rounded-md bg-zinc-950 p-3 text-[11px] leading-relaxed text-zinc-100">
              {effective ? JSON.stringify(effective.settings, null, 2) : "—"}
            </pre>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

/* ---------- W16 Module A: Отраслевая конфигурация (R-01-043, ТЗ ч.1 §29) ---------- */

type IndustryProfileRow = {
  id: string; code: string; name: string; description: string; status: string;
  config: Record<string, unknown[]>;
};

function IndustriesTab({ me }: { me: Me }) {
  const { toast } = useToast();
  const [rows, setRows] = useState<IndustryProfileRow[] | null>(null);
  const [docTypes, setDocTypes] = useState<Array<{ id: string; code: string; name: string; status: string; default_classification: string }> | null>(null);
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [dtCode, setDtCode] = useState("");
  const [dtName, setDtName] = useState("");
  const [busy, setBusy] = useState(false);
  const canManage = can(me.permissions, "industries.manage");

  const load = useCallback(() => {
    api<IndustryProfileRow[]>("/industries").then(setRows).catch(() => setRows([]));
    api<Array<{ id: string; code: string; name: string; status: string; default_classification: string }>>("/document-types")
      .then(setDocTypes).catch(() => setDocTypes([]));
  }, []);
  useEffect(() => { load(); }, [load]);

  const createProfile = async () => {
    setBusy(true);
    try {
      await api("/industries", { method: "POST", body: { code, name, status: "DRAFT", config: {} } });
      toast({ title: "Отраслевой профиль создан (DRAFT)" });
      setCode(""); setName(""); load();
    } catch (e) {
      toast({ title: "Не удалось создать профиль", description: String((e as Error).message), variant: "destructive" });
    } finally { setBusy(false); }
  };
  const patchStatus = async (id: string, status: string) => {
    try {
      await api(`/industries/${id}`, { method: "PATCH", body: { status } });
      load();
    } catch (e) {
      toast({ title: "Не удалось изменить статус", description: String((e as Error).message), variant: "destructive" });
    }
  };
  const applyProfile = async (id: string) => {
    try {
      const res = await api<{ industry_code: string }>(`/industries/${id}/apply`, { method: "POST" });
      toast({ title: `Профиль применён: ${res.industry_code}` });
      load();
    } catch (e) {
      toast({ title: "Не удалось применить профиль", description: String((e as Error).message), variant: "destructive" });
    }
  };
  const createDocType = async () => {
    setBusy(true);
    try {
      await api("/document-types", { method: "POST", body: { code: dtCode, name: dtName } });
      toast({ title: "Тип документа добавлен" });
      setDtCode(""); setDtName(""); load();
    } catch (e) {
      toast({ title: "Не удалось создать тип документа", description: String((e as Error).message), variant: "destructive" });
    } finally { setBusy(false); }
  };
  const archiveDocType = async (id: string) => {
    try {
      await api(`/document-types/${id}`, { method: "DELETE" });
      load();
    } catch (e) {
      toast({ title: "Не удалось архивировать тип", description: String((e as Error).message), variant: "destructive" });
    }
  };

  if (rows === null || docTypes === null) return <Skeleton className="h-64" />;
  return (
    <div className="grid gap-4 md:grid-cols-2">
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Отраслевые профили</CardTitle>
          <CardDescription>Industry → Rules → Document Types → Equipment Types → Workflows → Validation Rules.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          {rows.length === 0 && <p className="text-sm text-zinc-500">Профилей пока нет — создайте первый пакет отраслевых правил.</p>}
          {rows.map((r) => (
            <div key={r.id} className="flex flex-wrap items-center gap-2 rounded-md border p-2">
              <Badge variant="outline">{r.code}</Badge>
              <span className="min-w-0 flex-1 truncate text-sm font-medium">{r.name}</span>
              <Badge variant="secondary" className="text-[11px]">{statusLabel(r.status)}</Badge>
              {canManage && r.status === "DRAFT" && (
                <Button size="sm" variant="ghost" onClick={() => patchStatus(r.id, "ACTIVE")}>В ACTIVE</Button>
              )}
              {canManage && r.status === "ACTIVE" && (
                <>
                  <Button size="sm" variant="ghost" onClick={() => applyProfile(r.id)}><Play className="mr-1 h-3.5 w-3.5" /> Применить</Button>
                  <Button size="sm" variant="ghost" onClick={() => patchStatus(r.id, "ARCHIVED")}><Trash2 className="mr-1 h-3.5 w-3.5" /> В архив</Button>
                </>
              )}
            </div>
          ))}
          {canManage && (
            <div className="flex flex-col gap-2 rounded-md border border-dashed p-3 sm:flex-row">
              <Input value={code} onChange={(e) => setCode(e.target.value)} placeholder="Код (CONSTRUCTION)" className="sm:w-44" />
              <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Название отрасли" className="min-w-0 flex-1" />
              <Button disabled={busy || code.length < 2 || name.length < 2} onClick={createProfile}>
                <Plus className="mr-1 h-4 w-4" /> Создать
              </Button>
            </div>
          )}
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Справочник типов документов</CardTitle>
          <CardDescription>Document Types организации (code → classification).</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Код</TableHead>
                <TableHead>Название</TableHead>
                <TableHead>Статус</TableHead>
                {canManage && <TableHead className="w-16" />}
              </TableRow>
            </TableHeader>
            <TableBody>
              {docTypes.length === 0 && (
                <TableRow><TableCell colSpan={4} className="text-sm text-zinc-500">Справочник пуст.</TableCell></TableRow>
              )}
              {docTypes.map((d) => (
                <TableRow key={d.id}>
                  <TableCell className="font-mono text-xs">{d.code}</TableCell>
                  <TableCell className="text-sm">{d.name}</TableCell>
                  <TableCell><Badge variant="secondary" className="text-[11px]">{statusLabel(d.status)}</Badge></TableCell>
                  {canManage && (
                    <TableCell>
                      {d.status === "ACTIVE" && (
                        <Button size="sm" variant="ghost" onClick={() => archiveDocType(d.id)}><Trash2 className="h-3.5 w-3.5" /></Button>
                      )}
                    </TableCell>
                  )}
                </TableRow>
              ))}
            </TableBody>
          </Table>
          {canManage && (
            <div className="flex flex-col gap-2 rounded-md border border-dashed p-3 sm:flex-row">
              <Input value={dtCode} onChange={(e) => setDtCode(e.target.value)} placeholder="Код (ESTIMATE)" className="sm:w-44" />
              <Input value={dtName} onChange={(e) => setDtName(e.target.value)} placeholder="Название типа" className="min-w-0 flex-1" />
              <Button disabled={busy || dtCode.length < 2 || dtName.length < 2} onClick={createDocType}>
                <Plus className="mr-1 h-4 w-4" /> Добавить
              </Button>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
