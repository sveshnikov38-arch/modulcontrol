/**
 * MODULCONTROL API client.
 * Backend — FastAPI mini-service (порт 3010), запросы идут через серверный прокси
 * Next.js: /api/mc/** → 127.0.0.1:3010/api/v1/** (src/app/api/mc/[...path]/route.ts).
 * Единый конверт: {data, meta} / {error:{code,message,details,request_id}}.
 */

const API_PREFIX = "/api/mc";

export function apiUrl(path: string): string {
  const stripped = path.startsWith("/api/v1") ? path.slice("/api/v1".length) : path;
  return `${API_PREFIX}${stripped.startsWith("/") ? "" : "/"}${stripped}`;
}

const TOKEN_KEY = "mc_access_token";
const REFRESH_KEY = "mc_refresh_token";

export function saveTokens(access: string, refresh: string) {
  try {
    localStorage.setItem(TOKEN_KEY, access);
    localStorage.setItem(REFRESH_KEY, refresh);
  } catch {
    /* noop */
  }
}

export function clearTokens() {
  try {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(REFRESH_KEY);
  } catch {
    /* noop */
  }
}

export function getAccessToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export class ApiError extends Error {
  code: string;
  status: number;
  constructor(message: string, code: string, status: number) {
    super(message);
    this.code = code;
    this.status = status;
  }
}

export interface Envelope<T> {
  data: T;
  meta: Record<string, unknown>;
}

/**
 * GET с доступом к полному конверту {data, meta} — для эндпоинтов, чья meta
 * несёт значимую нагрузку (например, counts/coverage Attention Center).
 * Авторизация и обработка ошибок — те же, что в api().
 */
export async function apiEnvelope<T = unknown>(
  path: string
): Promise<Envelope<T>> {
  const token = getAccessToken();
  const res = await fetch(apiUrl(path), {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    cache: "no-store",
  });
  const json = (await res.json().catch(() => ({}))) as
    (Partial<Envelope<T>> & { error?: { message?: string; code?: string } });
  if (!res.ok || json?.error) {
    if (res.status === 401) clearTokens();
    throw new ApiError(
      json?.error?.message ?? `Ошибка запроса (${res.status})`,
      json?.error?.code ?? "UNKNOWN",
      res.status
    );
  }
  return { data: (json.data ?? (json as unknown)) as T, meta: json.meta ?? {} };
}

export async function api<T = unknown>(
  path: string,
  opts?: { method?: string; body?: unknown; idempotencyKey?: string }
): Promise<T> {
  const token = getAccessToken();
  const res = await fetch(apiUrl(path), {
    method: opts?.method ?? "GET",
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      // C-3 (ТЗ 5.48-5.51): намеренная операция создания (договор из КП) —
      // повтор запроса с тем же ключом не создаёт дубликатов (middleware backend)
      ...(opts?.idempotencyKey ? { "Idempotency-Key": opts.idempotencyKey } : {}),
    },
    body: opts?.body !== undefined ? JSON.stringify(opts.body) : undefined,
    cache: "no-store",
  });
  let json: { data?: T; meta?: Record<string, unknown>; error?: { code?: string; message?: string } } = {};
  try {
    json = await res.json();
  } catch {
    /* пустой ответ */
  }
  if (!res.ok || json?.error) {
    if (res.status === 401) {
      clearTokens();
    }
    throw new ApiError(
      json?.error?.message ?? `Ошибка запроса (${res.status})`,
      json?.error?.code ?? "UNKNOWN",
      res.status
    );
  }
  return json.data as T;
}

/**
 * Скачивание файла (C-14: экспорт CSV/XLSX, GET /api/v1/export/{resource}):
 * Bearer-заголовок, ответ — blob. Ошибка API-конверта ({error}) парсится из тела.
 * Имя файла — из Content-Disposition (RFC 5987 filename* с приоритетом).
 * X-Export-Truncated: честная пометка усечения bulk-лимита (server-side).
 */
export async function apiBlob(
  path: string
): Promise<{ blob: Blob; filename: string; truncated: boolean }> {
  const token = getAccessToken();
  const res = await fetch(apiUrl(path), {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    cache: "no-store",
  });
  if (!res.ok) {
    let message = `Ошибка экспорта (${res.status})`;
    try {
      const j = (await res.json()) as { error?: { message?: string } };
      if (j?.error?.message) message = j.error.message;
    } catch {
      /* тело не JSON */
    }
    if (res.status === 401) clearTokens();
    throw new ApiError(message, "EXPORT_FAILED", res.status);
  }
  const cd = res.headers.get("Content-Disposition") ?? "";
  const mUtf8 = /filename\*=UTF-8''([^;]+)/.exec(cd);
  const mAscii = /filename="([^"]+)"/.exec(cd);
  const filename = mUtf8 ? decodeURIComponent(mUtf8[1]) : mAscii ? mAscii[1] : "export";
  const blob = await res.blob();
  return { blob, filename, truncated: res.headers.get("X-Export-Truncated") === "true" };
}

/**
 * Multipart-загрузка (POST /documents/upload): FormData, Content-Type выставляет браузер
 * (boundary), авторизация — Bearer из localStorage. Конверт тот же: {data} / {error}.
 *
 * REBUILD W2-12D Этап A (идемпотентность загрузки версий, RECREATED):
 * opts.idempotencyKey — заголовок Idempotency-Key для ОДНОЙ намеренной операции.
 * Повтор сетевой операции (5xx / сеть / retryable-409 IDEMPOTENCY_REQUEST_IN_PROGRESS)
 * выполняется с ТЕМ ЖЕ ключом — новый ключ на каждую HTTP-попытку не создаётся.
 * Иной 409 (IDEMPOTENCY_KEY_CONFLICT — тот же ключ с другим содержимым) и
 * VERSION_OUTCOME_INDETERMINATE отдаются вызывающему коду для явной обработки.
 */
export async function apiUpload<T = unknown>(
  path: string,
  formData: FormData,
  opts?: { idempotencyKey?: string; retries?: number }
): Promise<T> {
  const token = getAccessToken();
  const retries = opts?.retries ?? 2;
  let lastError: ApiError = new ApiError("Загрузка не выполнена", "UNKNOWN", 0);
  for (let attempt = 0; attempt <= retries; attempt++) {
    let res: Response;
    try {
      res = await fetch(apiUrl(path), {
        method: "POST",
        headers: {
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
          ...(opts?.idempotencyKey ? { "Idempotency-Key": opts.idempotencyKey } : {}),
        },
        body: formData,
        cache: "no-store",
      });
    } catch (networkErr) {
      // сетевой сбой: тот же ключ безопасен — сервер привязывает ключ к операции
      if (attempt < retries) {
        await new Promise((r) => setTimeout(r, 800 * (attempt + 1)));
        continue;
      }
      throw new ApiError(
        networkErr instanceof Error ? networkErr.message : "Сетевая ошибка загрузки",
        "NETWORK_ERROR",
        0
      );
    }
    const json = (await res.json().catch(() => ({}))) as
      (Partial<Envelope<T>> & { error?: { message?: string; code?: string } });
    if (!res.ok || json?.error) {
      if (res.status === 401) clearTokens();
      const err = new ApiError(
        json?.error?.message ?? `Ошибка запроса (${res.status})`,
        json?.error?.code ?? "UNKNOWN",
        res.status
      );
      const retryable = (res.status >= 500 && res.status !== 503) ||
        err.code === "IDEMPOTENCY_REQUEST_IN_PROGRESS";
      if (retryable && attempt < retries) {
        lastError = err;
        await new Promise((r) => setTimeout(r, 800 * (attempt + 1)));
        continue;
      }
      throw err;
    }
    return json.data as T;
  }
  throw lastError;
}

/**
 * Скачивание файла с авторизацией (Bearer): GET → blob → ссылка <a download>.
 * Бэкенд отвечает файлом (DOCX и т.п.), при ошибке — JSON-конверт {error}.
 */
export async function apiDownload(path: string, filename: string): Promise<void> {
  const token = getAccessToken();
  const res = await fetch(apiUrl(path), {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    cache: "no-store",
  });
  if (!res.ok) {
    let message = `Ошибка скачивания (${res.status})`;
    try {
      const json = await res.json();
      if (json?.error?.message) message = json.error.message;
    } catch {
      /* бинарный ответ не распарсился */
    }
    if (res.status === 401) clearTokens();
    throw new ApiError(message, "DOWNLOAD_FAILED", res.status);
  }
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

export async function apiList<T = Record<string, unknown>>(
  path: string,
  opts?: { method?: string; body?: unknown }
): Promise<{ rows: T[]; total: number; page: number; pageSize: number }> {
  const token = getAccessToken();
  const res = await fetch(apiUrl(path), {
    method: opts?.method ?? "GET",
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: opts?.body !== undefined ? JSON.stringify(opts.body) : undefined,
    cache: "no-store",
  });
  // Единый конверт: успех {data, meta}, ошибка {error:{code,message,details,request_id}}
  const json = (await res.json().catch(() => ({}))) as
    (Partial<Envelope<T[]>> & { error?: { message?: string; code?: string } });
  if (!res.ok || json?.error) {
    if (res.status === 401) clearTokens();
    throw new ApiError(
      json?.error?.message ?? `Ошибка запроса (${res.status})`,
      json?.error?.code ?? "UNKNOWN",
      res.status
    );
  }
  return {
    rows: (json.data as T[]) ?? [],
    total: Number(json.meta?.total ?? (json.data as T[])?.length ?? 0),
    page: Number(json.meta?.page ?? 1),
    pageSize: Number(json.meta?.page_size ?? 25),
  };
}

/* ---------- Общие типы ---------- */

/** Биллинг-сводка организации (запрос 12: пробный период / тарифы / лимиты). */
export interface BillingInfo {
  plan: "TRIAL" | "FREE" | "PRO_MONTHLY" | "PRO_YEARLY";
  plan_label: string;
  plan_label_short: string;
  raw_plan: string;
  billing_cycle: string | null;
  trial_ends_at: string | null;
  plan_ends_at: string | null;
  hours_left: number | null;
  expires_soon: boolean;
  expired: boolean;
  is_demo: boolean;
  limits: Record<string, number | boolean>;
  catalog: PlanOffer[];
}

export interface PlanOffer {
  code: "FREE" | "PRO_MONTHLY" | "PRO_YEARLY";
  name: string;
  price: number;
  per: string;
  monthly_equivalent: number;
  savings_percent: number;
  description: string;
  limits: Record<string, number | boolean>;
}

export interface BillingStatus extends BillingInfo {
  usage: Record<string, number>;
  days_left: number | null;
}

export interface Me {
  user: { id: string; email: string; first_name: string; last_name: string; full_name: string };
  organization: {
    id: string; name: string; plan: string; is_demo: boolean; currency: string;
    org_code: string | null; billing: BillingInfo;
  };
  permissions: string[];
  roles: string[];
}

export function can(permissions: string[], required: string): boolean {
  if (permissions.includes(required)) return true;
  const resource = required.split(".")[0];
  return permissions.includes(`${resource}.*`);
}
