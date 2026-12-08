"use client";

/**
 * Диалог настройки двухфакторной аутентификации (TOTP, ТЗ Part 13; задача 26-g).
 * Контракт backend (задача 26-d): POST /auth/mfa/enroll → {secret, otpauth_url};
 * POST /auth/mfa/verify {code} → {enabled, backup_codes}; POST /auth/mfa/disable {code};
 * GET /auth/me → mfa_enabled. Шаги: enroll (secret) → verify (6 цифр) → backup-коды
 * (показываются один раз) → статус включён / отключение.
 */

import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/mc-api";
import { Badge } from "@/components/ui/badge";
import { useToast } from "@/hooks/use-toast";
import { AlertTriangle, Check, Copy, Loader2, ShieldCheck } from "lucide-react";

/** /auth/me дополнен полем mfa_enabled (контракт 26-d); остальные поля не нужны. */
interface MeMfa {
  mfa_enabled?: boolean;
}

type Step = "loading" | "start" | "secret" | "backup" | "enabled" | "disable";

export function MfaSetupDialog({ open, onOpenChange, onChanged }: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onChanged?: () => void;
}) {
  const { toast } = useToast();
  const [step, setStep] = useState<Step>("loading");
  const [mfaEnabled, setMfaEnabled] = useState(false);
  const [busy, setBusy] = useState(false);
  const [secret, setSecret] = useState("");
  const [otpauthUrl, setOtpauthUrl] = useState("");
  const [code, setCode] = useState("");
  const [backupCodes, setBackupCodes] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);

  const refreshStatus = useCallback(async () => {
    setStep("loading");
    try {
      const me = await api<MeMfa>("/auth/me");
      const enabled = Boolean(me.mfa_enabled);
      setMfaEnabled(enabled);
      setStep(enabled ? "enabled" : "start");
    } catch {
      setError("Не удалось получить статус MFA");
      setStep("start");
    }
  }, []);

  useEffect(() => {
    if (open) {
      setError(null);
      setCode("");
      setBackupCodes([]);
      refreshStatus();
    }
  }, [open, refreshStatus]);

  const copy = useCallback((text: string, title: string) => {
    navigator.clipboard?.writeText(text).then(
      () => toast({ title }),
      () => toast({ title: "Не удалось скопировать", variant: "destructive" }),
    );
  }, [toast]);

  async function startEnroll() {
    setBusy(true);
    setError(null);
    try {
      const res = await api<{ secret: string; otpauth_url: string }>("/auth/mfa/enroll", { method: "POST" });
      setSecret(res.secret);
      setOtpauthUrl(res.otpauth_url);
      setStep("secret");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Не удалось начать настройку");
    } finally {
      setBusy(false);
    }
  }

  async function verify() {
    if (!/^\d{6}$/.test(code)) {
      setError("Введите 6 цифр кода из приложения-аутентификатора");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const res = await api<{ enabled: boolean; backup_codes: string[] }>("/auth/mfa/verify", {
        method: "POST",
        body: { code },
      });
      setBackupCodes(res.backup_codes ?? []);
      setMfaEnabled(true);
      setStep("backup");
      onChanged?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Неверный код");
    } finally {
      setBusy(false);
    }
  }

  async function disable() {
    if (!/^\d{6}$/.test(code)) {
      setError("Введите текущий 6-значный код из приложения");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await api("/auth/mfa/disable", { method: "POST", body: { code } });
      setMfaEnabled(false);
      setCode("");
      setStep("start");
      toast({ title: "Двухфакторная аутентификация отключена" });
      onChanged?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Не удалось отключить MFA");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <ShieldCheck className="h-5 w-5 text-emerald-600" />
            Двухфакторная аутентификация
          </DialogTitle>
          <DialogDescription>
            Одноразовый код (TOTP) при входе: Google Authenticator, Яндекс.Ключ, 1Password и др.
          </DialogDescription>
        </DialogHeader>

        {step === "loading" && <Skeleton className="h-24 w-full" />}

        {step === "start" && (
          <div className="space-y-4">
            <p className="text-sm text-zinc-500">
              {mfaEnabled
                ? "MFA включена."
                : "MFA сейчас отключена. Добавьте второй фактор защиты — приложение-аутентификатор на телефоне."}
            </p>
            {error && <p className="text-sm text-red-600">{error}</p>}
            <DialogFooter>
              <Button onClick={startEnroll} disabled={busy}>
                {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                Настроить
              </Button>
            </DialogFooter>
          </div>
        )}

        {step === "secret" && (
          <div className="space-y-4">
            <div className="space-y-1.5">
              <Label>Секретный ключ</Label>
              <div className="flex items-center gap-2">
                <code className="min-w-0 flex-1 break-all rounded-md border bg-zinc-50 px-3 py-2 font-mono text-xs">
                  {secret}
                </code>
                <Button variant="outline" size="icon" onClick={() => copy(secret, "Секрет скопирован")} aria-label="Копировать секрет">
                  <Copy className="h-4 w-4" />
                </Button>
              </div>
              {otpauthUrl && (
                <p className="text-xs text-zinc-400">
                  Или откройте ссылку в приложении:{" "}
                  <a href={otpauthUrl} className="break-all text-sky-600 underline underline-offset-2">
                    otpauth://…
                  </a>
                </p>
              )}
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="mfa-code">Код из приложения (6 цифр)</Label>
              <Input
                id="mfa-code"
                inputMode="numeric"
                maxLength={6}
                placeholder="000000"
                value={code}
                onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))}
                className="font-mono tracking-[0.4em]"
                onKeyDown={(e) => e.key === "Enter" && verify()}
              />
            </div>
            {error && <p className="text-sm text-red-600">{error}</p>}
            <DialogFooter>
              <Button onClick={verify} disabled={busy || code.length !== 6}>
                {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                Подтвердить
              </Button>
            </DialogFooter>
          </div>
        )}

        {step === "backup" && (
          <div className="space-y-4">
            <div className="flex items-start gap-2 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
              <span>
                MFA включена. Сохраните резервные коды — они показываются <b>только один раз</b> и
                позволяют войти, если у вас нет доступа к приложению-аутентификатору.
              </span>
            </div>
            <div className="grid grid-cols-2 gap-1.5 rounded-md border bg-zinc-50 p-3">
              {backupCodes.map((c) => (
                <code key={c} className="font-mono text-xs">{c}</code>
              ))}
            </div>
            <DialogFooter>
              <Button variant="outline" onClick={() => copy(backupCodes.join("\n"), "Резервные коды скопированы")}>
                <Copy className="mr-2 h-4 w-4" /> Копировать все
              </Button>
              <Button onClick={() => onOpenChange(false)}>
                <Check className="mr-2 h-4 w-4" /> Готово
              </Button>
            </DialogFooter>
          </div>
        )}

        {step === "enabled" && (
          <div className="space-y-4">
            <p className="text-sm text-zinc-500">
              MFA включена: при входе, кроме пароля, запрашивается одноразовый код.
            </p>
            {error && <p className="text-sm text-red-600">{error}</p>}
            <DialogFooter>
              <Button variant="destructive" onClick={() => { setStep("disable"); setError(null); setCode(""); }}>
                Отключить
              </Button>
            </DialogFooter>
          </div>
        )}

        {step === "disable" && (
          <div className="space-y-4">
            <div className="space-y-1.5">
              <Label htmlFor="mfa-disable-code">Текущий код из приложения</Label>
              <Input
                id="mfa-disable-code"
                inputMode="numeric"
                maxLength={6}
                placeholder="000000"
                value={code}
                onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))}
                className="font-mono tracking-[0.4em]"
                onKeyDown={(e) => e.key === "Enter" && disable()}
              />
            </div>
            {error && <p className="text-sm text-red-600">{error}</p>}
            <DialogFooter>
              <Button variant="ghost" onClick={() => setStep("enabled")}>Назад</Button>
              <Button variant="destructive" onClick={disable} disabled={busy || code.length !== 6}>
                {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                Отключить MFA
              </Button>
            </DialogFooter>
          </div>
        )}

        {step !== "loading" && (
          <div className="pt-1">
            <Badge variant={mfaEnabled ? "default" : "secondary"} className="text-[10px]">
              {mfaEnabled ? "MFA включена" : "MFA отключена"}
            </Badge>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
