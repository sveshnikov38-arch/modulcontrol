"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Separator } from "@/components/ui/separator";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Boxes, Building2, Loader2, ShieldCheck } from "lucide-react";
import { api, ApiError, saveTokens, type Me } from "@/lib/mc-api";

export function AuthView({ mode, onBack, onSuccess }: {
  mode: "login" | "register";
  onBack: () => void;
  onSuccess: (me: Me) => void;
}) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [firstName, setFirstName] = useState("");
  const [lastName, setLastName] = useState("");
  const [orgName, setOrgName] = useState("");
  // Вход сотрудника: ID компании + выданный логин + пароль (запрос 12.2)
  const [companyCode, setCompanyCode] = useState("");
  const [empLogin, setEmpLogin] = useState("");
  const [empPassword, setEmpPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const isRegister = mode === "register";

  async function submitOwner(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const data = await api<Me & { access_token: string; refresh_token: string }>(
        isRegister ? "/auth/register" : "/auth/login",
        {
          method: "POST",
          body: isRegister
            ? { email, password, first_name: firstName, last_name: lastName, organization_name: orgName }
            : { email, password },
        }
      );
      saveTokens(data.access_token, data.refresh_token);
      onSuccess(data);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Не удалось выполнить вход. Проверьте подключение.");
    } finally {
      setBusy(false);
    }
  }

  async function submitEmployee(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const data = await api<Me & { access_token: string; refresh_token: string }>(
        "/auth/employee-login",
        {
          method: "POST",
          body: {
            company_code: companyCode.trim(),
            login: empLogin.trim(),
            password: empPassword,
          },
        }
      );
      saveTokens(data.access_token, data.refresh_token);
      onSuccess(data);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Не удалось выполнить вход. Проверьте подключение.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex min-h-screen flex-col bg-zinc-50">
      <header className="border-b bg-white">
        <div className="mx-auto flex h-16 max-w-7xl items-center px-4 sm:px-6">
          <Button variant="ghost" size="sm" onClick={onBack} className="mr-4">← На главную</Button>
          <div className="flex items-center gap-2">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-zinc-900 text-white">
              <Boxes className="h-4 w-4" />
            </div>
            <span className="text-sm font-bold tracking-tight">MODULCONTROL</span>
          </div>
        </div>
      </header>

      <main className="flex flex-1 items-center justify-center px-4 py-12">
        <Card className="w-full max-w-md">
          <CardHeader>
            <CardTitle>{isRegister ? "Создать организацию" : "Вход в кабинет"}</CardTitle>
            <CardDescription>
              {isRegister
                ? "Регистрация создаёт организацию и запускает бесплатный пробный период на 5 дней со всем функционалом PRO."
                : "Владельцы входят по email. Сотрудники — по ID компании и выданному логину."}
            </CardDescription>
          </CardHeader>
          <CardContent>
            {isRegister ? (
              <form onSubmit={submitOwner} className="space-y-4">
                <div className="grid grid-cols-2 gap-3">
                  <div className="space-y-1.5">
                    <Label htmlFor="firstName">Имя</Label>
                    <Input id="firstName" value={firstName} onChange={(e) => setFirstName(e.target.value)} placeholder="Иван" />
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="lastName">Фамилия</Label>
                    <Input id="lastName" value={lastName} onChange={(e) => setLastName(e.target.value)} placeholder="Петров" />
                  </div>
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="email">Email</Label>
                  <Input id="email" type="email" required value={email}
                         onChange={(e) => setEmail(e.target.value)} placeholder="you@company.ru" />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="password">Пароль</Label>
                  <Input id="password" type="password" required minLength={8} value={password}
                         onChange={(e) => setPassword(e.target.value)} placeholder="Минимум 8 символов" />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="org">Название организации</Label>
                  <Input id="org" value={orgName} onChange={(e) => setOrgName(e.target.value)} placeholder="ООО «Инжиниринг»" />
                </div>
                {error && (
                  <Alert variant="destructive">
                    <AlertDescription>{error}</AlertDescription>
                  </Alert>
                )}
                <Button type="submit" className="w-full" disabled={busy}>
                  {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                  Зарегистрироваться · 5 дней бесплатно
                </Button>
              </form>
            ) : (
              <Tabs defaultValue="owner" className="space-y-4">
                <TabsList className="grid w-full grid-cols-2">
                  <TabsTrigger value="owner">По email</TabsTrigger>
                  <TabsTrigger value="employee" className="gap-1.5">
                    <Building2 className="h-3.5 w-3.5" /> Сотрудник
                  </TabsTrigger>
                </TabsList>

                <TabsContent value="employee" className="mt-0">
                  <form onSubmit={submitEmployee} className="space-y-4">
                    <div className="space-y-1.5">
                      <Label htmlFor="companyCode">ID компании</Label>
                      <Input id="companyCode" required value={companyCode}
                             onChange={(e) => setCompanyCode(e.target.value)} placeholder="MC-XXXXXX"
                             className="uppercase" />
                      <p className="text-xs text-zinc-400">
                        Выдаёт владелец организации в настройках (раздел «Пользователи»).
                      </p>
                    </div>
                    <div className="space-y-1.5">
                      <Label htmlFor="empLogin">Логин</Label>
                      <Input id="empLogin" required value={empLogin}
                             onChange={(e) => setEmpLogin(e.target.value)} placeholder="ivan.petrov" autoComplete="username" />
                    </div>
                    <div className="space-y-1.5">
                      <Label htmlFor="empPassword">Пароль</Label>
                      <Input id="empPassword" type="password" required value={empPassword}
                             onChange={(e) => setEmpPassword(e.target.value)} autoComplete="current-password" />
                    </div>
                    {error && (
                      <Alert variant="destructive">
                        <AlertDescription>{error}</AlertDescription>
                      </Alert>
                    )}
                    <Button type="submit" className="w-full" disabled={busy}>
                      {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                      Войти как сотрудник
                    </Button>
                  </form>
                </TabsContent>

                <TabsContent value="owner" className="mt-0">
                  <form onSubmit={submitOwner} className="space-y-4">
                    <div className="space-y-1.5">
                      <Label htmlFor="email">Email</Label>
                      <Input id="email" type="email" required value={email}
                             onChange={(e) => setEmail(e.target.value)} placeholder="you@company.ru" />
                    </div>
                    <div className="space-y-1.5">
                      <Label htmlFor="password">Пароль</Label>
                      <Input id="password" type="password" required minLength={8} value={password}
                             onChange={(e) => setPassword(e.target.value)} placeholder="Минимум 8 символов" />
                    </div>
                    {error && (
                      <Alert variant="destructive">
                        <AlertDescription>{error}</AlertDescription>
                      </Alert>
                    )}
                    <Button type="submit" className="w-full" disabled={busy}>
                      {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                      Войти
                    </Button>
                  </form>
                </TabsContent>
              </Tabs>
            )}
            <div className="mt-6">
              <Separator className="my-4" />
              <div className="flex items-center justify-center gap-2 text-xs text-zinc-500">
                <ShieldCheck className="h-3.5 w-3.5" />
                Пароли хранятся только в виде хеша (scrypt). Сессии — JWT.
              </div>
            </div>
          </CardContent>
        </Card>
      </main>
    </div>
  );
}
