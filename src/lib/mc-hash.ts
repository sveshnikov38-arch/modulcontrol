/**
 * Hash-based deep linking MODULCONTROL (SPA на единственном маршруте /).
 * Формат: #/<view> | #/projects/<projectId>?tab=<tab> | #/control?issue=<id>
 *         | #/<entity>/<id> (R-06-058: rfqs, quotes, issues, documents, purchase-orders)
 * Внутри SPA используется только history.pushState/replaceState — никогда location.assign.
 * hashchange слушается для кнопок back/forward браузера.
 */

import type { ViewKey } from "@/components/mc/app-shell";

/** Право, необходимое для просмотра раздела (синхронизировано с NAV в app-shell).
 *  "*" — раздел доступен всем авторизованным (например, «Обучение»). */
export const VIEW_PERMISSIONS: Record<ViewKey, string> = {
  dashboard: "project.read",
  attention: "project.read",
  commercial: "rfq.read",
  projects: "project.read",
  procurement: "procurement.read",
  supply: "supply.read",
  execution: "execution.read",
  finance: "finance.read",
  control: "issue.read",
  documents: "document.read",
  analytics: "analytics.read",
  assistant: "ai.run",
  catalog: "equipment.read",
  learn: "*",
  admin: "admin.settings",
};

const VIEW_KEYS = Object.keys(VIEW_PERMISSIONS) as ViewKey[];

/** Валидные табы карточки проекта (синхронизировано с ProjectCard в views/projects.tsx). */
export const PROJECT_TABS = [
  "overview", "truth", "health", "specs", "procurement", "supply",
  "execution", "finance", "issues", "risks", "timeline", "documents",
] as const;

/* ---------------------- Пообъектные deep links (R-06-058) ---------------------- */

/** Сущности с пообъектными ссылками (ТЗ ч.6, R-06-058). */
export type ObjectEntity =
  | "projects" | "rfqs" | "quotes" | "issues" | "documents" | "purchase-orders";

/** Раздел, который открывает пообъектная ссылка (rfqs/quotes живут во вкладках «Коммерческого»). */
export const ENTITY_VIEW: Record<ObjectEntity, ViewKey> = {
  projects: "projects",
  rfqs: "commercial",
  quotes: "commercial",
  issues: "control",
  documents: "documents",
  "purchase-orders": "procurement",
};

/** Подписи сущностей (тосты, подсказки). */
export const ENTITY_LABEL: Record<ObjectEntity, string> = {
  projects: "Проект",
  rfqs: "RFQ",
  quotes: "КП",
  issues: "Проблема",
  documents: "Документ",
  "purchase-orders": "Заказ поставщику",
};

const ENTITY_KEYS = Object.keys(ENTITY_VIEW) as ObjectEntity[];

/** Строит пообъектный hash (R-06-058): "#/rfqs/<id>" и т.п. */
export function objectHash(entity: ObjectEntity, id: string): string {
  return `#/${entity}/${encodeURIComponent(id)}`;
}

/** Абсолютная ссылка на объект (для кнопки «Копировать ссылку»). */
export function objectLink(entity: ObjectEntity, id: string): string {
  if (typeof window === "undefined") return objectHash(entity, id);
  return `${window.location.origin}/${objectHash(entity, id)}`;
}

/** Sync hash с выбором объекта раздела без записи истории (replaceState). */
export function replaceObjectHash(entity: ObjectEntity, id: string | null): void {
  if (typeof window === "undefined") return;
  const next = id
    ? objectHash(entity, id)
    : `#/${ENTITY_VIEW[entity]}`;
  if (window.location.hash !== next) {
    window.history.replaceState(null, "", next);
  }
}

export interface HashRoute {
  view: ViewKey;
  projectId: string | null;
  tab: string | null;
  /** Пообъектный deep link (R-06-058): id объекта из #/<entity>/<id>
   *  или legacy-параметра #/control?issue=<id>. */
  objectId: string | null;
  /** Сущность пообъектного маршрута (#/rfqs/<id> → "rfqs"). Для plain view — null. */
  entity: ObjectEntity | null;
}

/** Query-параметр пообъектного deep link для каждого раздела (legacy, R-06-058). */
const OBJECT_PARAM: Partial<Record<ViewKey, string>> = { control: "issue" };

/** Парсит location.hash в маршрут; неизвестный hash → null. */
export function parseHash(hash: string): HashRoute | null {
  const raw = hash.startsWith("#") ? hash.slice(1) : hash;
  if (!raw || raw === "/") return null;
  const path = raw.startsWith("/") ? raw.slice(1) : raw;
  if (!path) return null;
  const [pathPart, queryPart] = path.split("?");
  const segments = pathPart.split("/").filter(Boolean);
  if (segments.length === 0) return null;
  const params = new URLSearchParams(queryPart ?? "");
  const tabParam = params.get("tab");
  const tab = tabParam && (PROJECT_TABS as readonly string[]).includes(tabParam) ? tabParam : null;

  // R-06-058: пообъектные ссылки #/<entity>/<id> (projects/rfqs/quotes/issues/documents/purchase-orders)
  const first = segments[0];
  if ((ENTITY_KEYS as string[]).includes(first)) {
    const entity = first as ObjectEntity;
    if (!segments[1]) return null;
    const id = decodeURIComponent(segments[1]);
    const view = ENTITY_VIEW[entity];
    return { view, entity, projectId: entity === "projects" ? id : null, tab, objectId: id };
  }

  const view = first as ViewKey;
  if (!VIEW_KEYS.includes(view)) return null;
  const objParam = OBJECT_PARAM[view];
  const objectId = objParam ? params.get(objParam) : null;
  if (view === "projects" && segments[1]) {
    return { view, entity: "projects", projectId: decodeURIComponent(segments[1]), tab, objectId: null };
  }
  return { view, entity: null, projectId: null, tab, objectId: objectId || null };
}

/** Строит hash из маршрута (всегда начинается с "#/"). */
export function buildHash(route: HashRoute): string {
  // Пообъектный маршрут (R-06-058): #/<entity>/<id>
  if (route.entity && route.objectId) {
    if (route.entity === "projects") {
      let hp = `#/projects/${encodeURIComponent(route.objectId)}`;
      if (route.tab) hp += `?tab=${route.tab}`;
      return hp;
    }
    return `#/${route.entity}/${encodeURIComponent(route.objectId)}`;
  }
  let h = `#/${route.view}`;
  if (route.view === "projects" && route.projectId) {
    h += `/${encodeURIComponent(route.projectId)}`;
    if (route.tab) h += `?tab=${route.tab}`;
  } else {
    // Пообъектный deep link раздела (#/control?issue=<id>) — R-06-058 (legacy-формат)
    const objParam = OBJECT_PARAM[route.view];
    if (objParam && route.objectId) {
      h += `?${objParam}=${encodeURIComponent(route.objectId)}`;
    }
  }
  return h;
}

/** Записывает новый hash в историю (кнопка «Назад» вернёт предыдущий раздел). */
export function pushHash(route: HashRoute): void {
  if (typeof window === "undefined") return;
  const next = buildHash(route);
  if (window.location.hash !== next) {
    window.history.pushState(null, "", next);
  }
}

/** Обновляет hash без создания записи истории (переключение табов). */
export function replaceHash(route: HashRoute): void {
  if (typeof window === "undefined") return;
  const next = buildHash(route);
  if (window.location.hash !== next) {
    window.history.replaceState(null, "", next);
  }
}

/** Маршрут по умолчанию (дашборд). */
export function dashboardRoute(): HashRoute {
  return { view: "dashboard", projectId: null, tab: null, objectId: null, entity: null };
}
