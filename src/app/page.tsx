"use client";

import { useCallback, useEffect, useState } from "react";
import { Landing } from "@/components/mc/landing";
import { AuthView } from "@/components/mc/auth-view";
import { AppShell, DemoBanner, type ViewKey } from "@/components/mc/app-shell";
import { DashboardView } from "@/components/mc/views/dashboard";
import { AttentionView } from "@/components/mc/views/attention";
import { ProjectsView } from "@/components/mc/views/projects";
import { CommercialView } from "@/components/mc/views/commercial";
import { ControlView } from "@/components/mc/views/control";
import { DocumentsView } from "@/components/mc/views/documents";
import { AnalyticsView, ExecutionView, FinanceView, ProcurementView, SupplyView } from "@/components/mc/views/operations";
import { AssistantView } from "@/components/mc/views/assistant";
import { CatalogView } from "@/components/mc/views/catalog";
import { AdminView } from "@/components/mc/views/admin";
import { LearnView } from "@/components/mc/views/learn";
import { api, can, clearTokens, getAccessToken, saveTokens, type Me } from "@/lib/mc-api";
import { markOnboardingStep } from "@/lib/mc-onboarding";
import {
  dashboardRoute, parseHash, pushHash, replaceHash, VIEW_PERMISSIONS,
  type HashRoute,
  type ObjectEntity,
} from "@/lib/mc-hash";

type Screen = "loading" | "landing" | "login" | "register" | "app";

export default function Home() {
  // Детерминированный начальный экран (сервер и клиент совпадают → нет hydration mismatch).
  // Фактическое состояние (токен в localStorage) разрешаем только асинхронно в эффекте ниже:
  // аноним — остаёмся на лендинге без setState, авторизованный — /auth/me → «app».
  const [screen, setScreen] = useState<Screen>("landing");
  const [me, setMe] = useState<Me | null>(null);
  const [view, setView] = useState<ViewKey>("dashboard");
  const [openProjectId, setOpenProjectId] = useState<string | null>(null);
  const [projectTab, setProjectTab] = useState<string | null>(null);
  // Пообъектный deep link раздела (R-06-058): выбранный issue в «Контроле» (#/control?issue=<id>)
  const [openIssueId, setOpenIssueId] = useState<string | null>(null);
  // R-06-058: пообъектные ссылки #/rfqs|quotes|documents|purchase-orders/<id>
  const [openObject, setOpenObject] = useState<{ entity: ObjectEntity; id: string } | null>(null);
  // R-06-062: намерение создания из глобального меню (заявка на закупку / заказ поставщику)
  const [createIntent, setCreateIntent] = useState<{ kind: "pr" | "po" } | null>(null);

  // Применить hash-маршрут с проверкой прав; без права → fallback на дашборд
  const applyRoute = useCallback((route: HashRoute, permissions: string[]) => {
    const perm = VIEW_PERMISSIONS[route.view];
    if (perm !== "*" && (!perm || !can(permissions, perm))) {
      setView("dashboard");
      setOpenProjectId(null);
      setProjectTab(null);
      setOpenIssueId(null);
      replaceHash(dashboardRoute());
      return;
    }
    setView(route.view);
    setOpenProjectId(route.view === "projects" ? route.projectId : null);
    setProjectTab(route.view === "projects" ? route.projectId ? route.tab : null : null);
    setOpenIssueId(route.view === "control" ? route.objectId : null);
    setOpenObject(
      route.entity && route.objectId && route.entity !== "projects"
        ? { entity: route.entity, id: route.objectId }
        : null,
    );
    replaceHash(route);
  }, []);

  // Восстановление сессии по токену (без синхронного setState в эффекте)
  useEffect(() => {
    const token = getAccessToken();
    if (!token) return;
    let alive = true;
    api<Me>("/auth/me")
      .then((data) => {
        if (!alive) return;
        setMe(data);
        setScreen("app");
        // Deep linking: открыть раздел из текущего URL (напр. #/control)
        const route = parseHash(window.location.hash);
        applyRoute(route ?? dashboardRoute(), data.permissions);
      })
      .catch(() => {
        if (!alive) return;
        clearTokens();
        setScreen("landing");
      });
    return () => {
      alive = false;
    };
  }, [applyRoute]);

  // Открытие проекта из палитры/поиска (Ctrl+K): detail — id или {id, tab}
  useEffect(() => {
    const handler = (e: Event) => {
      const d = (e as CustomEvent<string | { id: string; tab?: string }>).detail;
      const id = typeof d === "string" ? d : d.id;
      const tab = typeof d === "string" ? null : (d.tab ?? null);
      setOpenProjectId(id);
      setProjectTab(tab);
      setView("projects");
      pushHash({ view: "projects", projectId: id, tab, objectId: null, entity: null });
    };
    window.addEventListener("mc:open-project", handler);
    return () => window.removeEventListener("mc:open-project", handler);
  }, []);

  // Открытие issue из палитры/поиска — раздел «Контроль» + deep link #/control?issue=<id>
  useEffect(() => {
    const handler = (e: Event) => {
      const id = (e as CustomEvent<string>).detail;
      setOpenIssueId(id);
      setView("control");
      pushHash({ view: "control", projectId: null, tab: null, objectId: id, entity: null });
    };
    window.addEventListener("mc:open-issue", handler);
    return () => window.removeEventListener("mc:open-issue", handler);
  }, []);

  // Deep linking: back/forward браузера и ручное редактирование hash
  useEffect(() => {
    if (!me) return;
    const onHashChange = () => {
      const route = parseHash(window.location.hash);
      if (route) applyRoute(route, me.permissions);
    };
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, [me, applyRoute]);

  // Навигация по разделам — с адресуемым URL
  const navigate = useCallback((v: ViewKey) => {
    setView(v);
    setOpenProjectId(null);
    setProjectTab(null);
    setOpenIssueId(null);
    setOpenObject(null);
    pushHash({ view: v, projectId: null, tab: null, objectId: null, entity: null });
    // Онбординг: отметки о посещении ключевых разделов
    if (v === "assistant") markOnboardingStep("assistant");
    if (v === "learn") markOnboardingStep("learn");
  }, []);

  // Открытие/закрытие карточки проекта — с адресуемым URL
  const openProject = useCallback((id: string | null, tab?: string | null) => {
    setOpenProjectId(id);
    setProjectTab(id ? (tab ?? null) : null);
    pushHash(id
      ? { view: "projects", projectId: id, tab: tab ?? null, objectId: null, entity: null }
      : { view: "projects", projectId: null, tab: null, objectId: null, entity: null });
    if (id) markOnboardingStep("project");
  }, []);

  // Переключение таба внутри карточки проекта — replaceState (не засоряем историю)
  const changeProjectTab = useCallback((tab: string) => {
    setProjectTab(tab);
    if (openProjectId) {
      replaceHash({ view: "projects", projectId: openProjectId, tab, objectId: null, entity: null });
    }
  }, [openProjectId]);

  // Открытие/закрытие Detail Drawer issue — синхронно с URL (#/control?issue=<id>)
  const openIssue = useCallback((id: string | null) => {
    setOpenIssueId(id);
    pushHash({ view: "control", projectId: null, tab: null, objectId: id, entity: null });
  }, []);

  // R-06-062: создание из глобального меню для контекстных сущностей — переход
  // в раздел + намерение (раздел сам откроет диалог/подсказку через createIntent)
  const openCreateIntent = useCallback((kind: "pr" | "po") => {
    setCreateIntent({ kind });
    setView("procurement");
    setOpenProjectId(null);
    setProjectTab(null);
    setOpenIssueId(null);
    setOpenObject(null);
    pushHash({ view: "procurement", projectId: null, tab: null, objectId: null, entity: null });
  }, []);

  // Обновление me после смены тарифа/подписки (бейдж и меню пользователя перерисуются)
  const refreshMe = useCallback(async () => {
    try {
      const data = await api<Me>("/auth/me");
      setMe(data);
    } catch {
      /* сессия могла истечь — игнорируем */
    }
  }, []);

  const applyAuth = useCallback((data: Me) => {
    setMe(data);
    setScreen("app");
    // Если пользователь залогинился по ссылке (напр. #/control) — открыть её раздел
    const route = parseHash(window.location.hash);
    applyRoute(route ?? dashboardRoute(), data.permissions);
  }, [applyRoute]);

  const demoLogin = useCallback(async () => {
    try {
      const data = await api<Me & { access_token: string; refresh_token: string }>("/auth/demo", { method: "POST" });
      saveTokens(data.access_token, data.refresh_token);
      applyAuth(data);
    } catch {
      // демо недоступно — показываем вход
      setScreen("login");
    }
  }, [applyAuth]);

  const logout = useCallback(() => {
    clearTokens();
    setMe(null);
    setScreen("landing");
  }, []);

  if (screen === "loading") {
    return (
      <div className="flex min-h-screen items-center justify-center bg-white">
        <div className="flex flex-col items-center gap-3">
          <div className="h-10 w-10 animate-spin rounded-full border-2 border-zinc-200 border-t-zinc-900" />
          <p className="text-sm text-zinc-400">Загрузка MODULCONTROL…</p>
        </div>
      </div>
    );
  }

  if (screen === "landing") {
    return <Landing onDemo={demoLogin} onLogin={() => setScreen("login")} onRegister={() => setScreen("register")} />;
  }

  if (screen === "login" || screen === "register") {
    return (
      <AuthView
        mode={screen === "login" ? "login" : "register"}
        onBack={() => setScreen("landing")}
        onSuccess={applyAuth}
      />
    );
  }

  if (!me) return null;

  const permissions = me.permissions;
  // Демо-организация едина для всех аккаунтов seed; read-only текст показываем лишь тем, у кого нет write-прав
  const isReadOnly = !permissions.some((p) =>
    p === "task.*" || p.endsWith(".create") || p.endsWith(".update") || p.endsWith(".approve") || p.endsWith(".manage")
  );

  const viewNode = (() => {
    switch (view) {
      case "dashboard":
        return <DashboardView me={me} onNavigate={navigate} />;
      case "attention":
        return <AttentionView me={me} onNavigate={navigate} />;
      case "projects":
        return (
          <ProjectsView
            me={me}
            openProjectId={openProjectId}
            onOpenProject={openProject}
            activeTab={projectTab}
            onTabChange={changeProjectTab}
          />
        );
      case "commercial":
        return (
          <CommercialView
            me={me}
            deepLink={openObject && (openObject.entity === "rfqs" || openObject.entity === "quotes")
              ? { entity: openObject.entity, id: openObject.id }
              : null}
          />
        );
      case "procurement":
        return (
          <ProcurementView
            me={me}
            openPoId={openObject?.entity === "purchase-orders" ? openObject.id : null}
            createIntent={createIntent}
            onIntentHandled={() => setCreateIntent(null)}
          />
        );
      case "supply":
        return <SupplyView me={me} />;
      case "execution":
        return <ExecutionView me={me} />;
      case "finance":
        return <FinanceView />;
      case "control":
        return <ControlView me={me} openIssueId={openIssueId} onOpenIssue={openIssue} />;
      case "documents":
        return <DocumentsView me={me} openDocId={openObject?.entity === "documents" ? openObject.id : null} />;
      case "analytics":
        return <AnalyticsView />;
      case "assistant":
        return <AssistantView projectId={openProjectId} />;
      case "catalog":
        return <CatalogView me={me} />;
      case "learn":
        return <LearnView me={me} onNavigate={navigate} />;
      case "admin":
        return <AdminView me={me} onRefresh={refreshMe} />;
      default:
        return <DashboardView me={me} onNavigate={navigate} />;
    }
  })();

  return (
    <AppShell
      me={me}
      current={view}
      onNavigate={navigate}
      onLogout={logout}
      onRefreshMe={refreshMe}
      onCreateIntent={openCreateIntent}
      banner={me.organization.is_demo ? <DemoBanner readOnly={isReadOnly} /> : undefined}
    >
      {can(permissions, "project.read") || view === "assistant" || view === "documents" || view === "catalog" || view === "learn" ? (
        viewNode
      ) : (
        <div className="rounded-xl border border-amber-200 bg-amber-50 p-8 text-center">
          <p className="font-medium text-amber-800">Недостаточно прав для раздела «{view}»</p>
          <p className="mt-1 text-sm text-amber-700">Обратитесь к администратору организации.</p>
        </div>
      )}
    </AppShell>
  );
}
