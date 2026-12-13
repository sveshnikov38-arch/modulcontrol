/**
 * Supervisor backend MODULCONTROL: гарантирует, что FastAPI (:3010) жив.
 *
 * Особенность песочницы: процессы, запущенные из shell-сессий инструмента,
 * убиваются reaper'ом между вызовами. Процессы-потомки сервера Next.js
 * (запущенного супервизором песочницы) живут. Поэтому backend запускается
 * как отсоединенный (detached) потомок процесса Next.js:
 *   - при старте сервера через instrumentation.ts (register);
 *   - лениво, при первом же запросе через прокси /api/mc/** (self-heal).
 *
 * Спавн идет через ЕДИНЫЙ bootstrap.sh (mini-services/modulcontrol-backend),
 * который перед uvicorn проверяет/восстанавливает Python-окружение (инцидент
 * 11.10.2026: рестарт песочницы сбрасывал pip-пакеты /home/z/.venv, воркер
 * падал на import при «живом» reloader без порта → «Ошибка backend» в UI).
 * Неудачный bootstrap = отсутствующий порт = waitForHealth вернет false —
 * ложного статуса не возникает; guard сбрасывается и следующая попытка
 * повторяет запуск (повторный спавн не дает второго сервера: flock в
 * bootstrap + bind-конфликт uvicorn на занятом порту).
 *
 * Глобальный guard не дает запустить дубликаты из параллельных запросов.
 */

import { spawn } from "child_process";
import fs from "fs";
import path from "path";

const BACKEND_PORT = 3010;
const HEALTH_URL = `http://127.0.0.1:${BACKEND_PORT}/health`;
// 150с: холодный bootstrap после рестарта песочницы восстанавливает pip-пакеты
// (typ. 1–2 мин) до bind-а порта; за это время все запросы делят один promise.
const SPAWN_TIMEOUT_MS = 150_000;

/**
 * DEMO-КОНТУР (:3014) — живое демо для ЛК (W17-RUNTIME-RECOVERY, 20.11.2026).
 *
 * Governed :3010 заморожен WRITE_LOCKDOWN=1 по решению владельца (W16.6/W17):
 * POST /auth/* там отклоняются (правило 4 lockdown), поэтому авторизация в ЛК
 * в принципе невозможна на governed-контура. Pilot :3012 — операционный контур
 * владельца (start_pilot.sh, production-гейты). Demo-контур — штатный
 * demo-режим продукта (development + seed_on_start = полный сценарий
 * «Северный завод» на свежей disposable БД PolarFS), launcher —
 * scripts/start_demo.sh (свои гейты + demo.env на PolarFS, секреты ≠ governed/pilot).
 *
 * Запуск — тот же доказанный паттерн, что и governed: detached потомок
 * процесса Next.js (переживает reaper shell-сессий), ленивый self-heal
 * через proxy при 502 (contour-aware: MC_BACKEND_URL определяет контур).
 * Первый старт дольше: init_db + полный demo-seed до bind-а порта.
 *
 * DEMO-GATE (DEMO-CONCURRENCY, 20.11.2026): конкурентный/повторный спавн
 * launcher'а безопасен — start_demo.sh сам выполняет атомарную
 * последовательность CHECK → LOCK → RESET → SEED → START под эксклюзивным
 * flock (<DB>.runtime.lock, наследуется exec'ом uvicorn'ом): существующий
 * healthy backend → REUSE без reset; живой demo-runtime/чужой PID/занятый
 * порт → fail-closed отказ reset. Guard-промис ниже дедуплицирует
 * параллельные ensure-вызовы внутри одного процесса Next.js; lock в
 * launcher'е — кросс-процессный уровень защиты.
 */
const DEMO_PORT = 3014;
const DEMO_HEALTH_URL = `http://127.0.0.1:${DEMO_PORT}/health`;
const DEMO_SPAWN_TIMEOUT_MS = 240_000;

/**
 * WRITE-LOCKDOWN IMPLEMENTATION GATE: явное управление автозапуском backend
 * из frontend-supervisor'а (задание §5).
 *
 * Флаг MC_BACKEND_AUTOSTART:
 *   - автозапуск ВКЛЮЧЕН по умолчанию (отсутствие переменной, "1", мусор) —
 *     штатное поведение сохраняется (обратная совместимость, сценарий 9);
 *   - автозапуск ОТКЛЮЧЕН только строгим значением "0" (после strip) — это
 *     отдельное явное решение владельца: supervisor не спавнит backend НИ
 *     ОДНИМ из триггеров (instrumentation.register, self-heal при 502 proxy,
 *     SSE reconnect — все они проходят через ensureBackend()), ошибка соединения
 *     возвращается вызывающему коду без spawn, штатный запуск остается
 *     отдельной операцией.
 */
export const BACKEND_AUTOSTART_ENV = "MC_BACKEND_AUTOSTART";

export function isBackendAutostartEnabled(): boolean {
  const raw = process.env[BACKEND_AUTOSTART_ENV];
  return (raw ?? "").trim() !== "0";
}

/**
 * Точная команда запуска backend (единая каноническая точка — bootstrap.sh).
 * Экспортируется для изолированной проверки wiring-тестом (без реального спавна).
 */
export function getSpawnSpec(): { cmd: string; args: string[]; cwd: string } {
  const backendDir = path.join(process.cwd(), "mini-services", "modulcontrol-backend");
  return {
    cmd: "bash",
    args: [
      path.join(backendDir, "bootstrap.sh"),
      "--host", "127.0.0.1",
      "--port", String(BACKEND_PORT),
      // P1.6-2: graceful shutdown не должен висеть вечно на SSE-соединениях
      // (EventSource-стримы держат соединение открытым → reload/рестарт зависал).
      "--timeout-graceful-shutdown", "15",
    ],
    cwd: backendDir,
  };
}

/** Спецификация запуска demo-контура (launcher scripts/start_demo.sh, :3014). */
export function getDemoSpawnSpec(): { cmd: string; args: string[]; cwd: string } {
  const backendDir = path.join(process.cwd(), "mini-services", "modulcontrol-backend");
  return {
    cmd: "bash",
    args: [
      path.join(backendDir, "scripts", "start_demo.sh"),
      "--host", "127.0.0.1",
      "--port", String(DEMO_PORT),
      "--timeout-graceful-shutdown", "15",
    ],
    cwd: backendDir,
  };
}

type NextJSGlobal = typeof globalThis & {
  __mcBackendEnsure?: Promise<boolean>;
  __mcDemoBackendEnsure?: Promise<boolean>;
};

const g = globalThis as NextJSGlobal;

async function isBackendUp(timeoutMs = 1200, url: string = HEALTH_URL): Promise<boolean> {
  try {
    const res = await fetch(url, {
      signal: AbortSignal.timeout(timeoutMs),
      cache: "no-store",
    });
    return res.ok;
  } catch {
    return false;
  }
}

function spawnBackend(): void {
  const spec = getSpawnSpec();
  const logFile = path.join(spec.cwd, "supervisor.log");
  const env: NodeJS.ProcessEnv = {
    ...process.env,
    DATABASE_URL:
      process.env.MC_BACKEND_DATABASE_URL ??
      `sqlite+aiosqlite:////home/z/my-project/mini-services/modulcontrol-backend/data/modulcontrol.db`,
    // W18-HARDENING (аудит 2026-12): среда контура больше не «прошита»
    // литералом. Песочница/preview по умолчанию — development (поведение
    // governed-контура не меняется), но развертывание задает
    // MC_BACKEND_ENVIRONMENT=production явно — backend стартует с полными
    // production-гейтами validate_production_security (P1-7, W18).
    // Профили контуров: deploy/README.md (Preview/Demo/Pilot/Production).
    MODULCONTROL_ENVIRONMENT: process.env.MC_BACKEND_ENVIRONMENT ?? "development",
  };
  // Отсутствие --reload осознанно: стабильность важнее в рантайме песочницы,
  // файлы backend в ходе сессии не меняются.
  let out: number | "ignore" = "ignore";
  try {
    out = fs.openSync(logFile, "a");
  } catch {
    out = "ignore";
  }
  try {
    const child = spawn(spec.cmd, spec.args, {
      cwd: spec.cwd,
      env,
      detached: true,
      stdio: ["ignore", out, out],
    });
    child.on("error", (err) => console.error("[backend-supervisor] spawn error:", err));
    child.unref();
    console.log(`[backend-supervisor] spawned backend (bootstrap.sh) pid=${child.pid}`);
  } catch (e) {
    console.error("[backend-supervisor] spawn threw:", e);
  }
}

async function waitForHealth(deadlineMs: number, url: string = HEALTH_URL): Promise<boolean> {
  const started = Date.now();
  while (Date.now() - started < deadlineMs) {
    if (await isBackendUp(1500, url)) return true;
    await new Promise((r) => setTimeout(r, 700));
  }
  return false;
}

async function ensureBackendInternal(): Promise<boolean> {
  // Автозапуск отключен владельцем: ни health-check-спавна, ни bootstrap —
  // вызывающий код (proxy/SSE/instrumentation) получает false и возвращает
  // ошибку соединения клиенту без spawn (задание §5).
  if (!isBackendAutostartEnabled()) {
    console.log(
      `[backend-supervisor] autostart disabled (${BACKEND_AUTOSTART_ENV}=0): ` +
      "backend не запускается автоматически"
    );
    return false;
  }
  if (await isBackendUp()) return true;
  spawnBackend();
  return waitForHealth(SPAWN_TIMEOUT_MS);
}

/**
 * Вернуть true, если backend поднят (при необходимости — поднять).
 * Параллельные вызовы разделяют один промис (нет дублей процессов).
 */
export function ensureBackend(): Promise<boolean> {
  if (!g.__mcBackendEnsure) {
    g.__mcBackendEnsure = ensureBackendInternal().finally(() => {
      // Сбросить guard через небольшую задержку: следующие сбои
      // должны снова уметь поднимать backend.
      setTimeout(() => {
        delete g.__mcBackendEnsure;
      }, 5_000);
    });
  }
  return g.__mcBackendEnsure;
}

function spawnDemoBackend(): void {
  const spec = getDemoSpawnSpec();
  const logFile = path.join(spec.cwd, "demo-supervisor.log");
  let out: number | "ignore" = "ignore";
  try {
    out = fs.openSync(logFile, "a");
  } catch {
    out = "ignore";
  }
  try {
    // demo.env читает сам launcher (секреты не проходят через supervisor);
    // окружение ребенка — чистое окружение сервера без MC_* наследования.
    const child = spawn(spec.cmd, spec.args, {
      cwd: spec.cwd,
      detached: true,
      stdio: ["ignore", out, out],
    });
    child.on("error", (err) => console.error("[demo-supervisor] spawn error:", err));
    child.unref();
    console.log(`[demo-supervisor] spawned demo backend (start_demo.sh) pid=${child.pid}`);
  } catch (e) {
    console.error("[demo-supervisor] spawn threw:", e);
  }
}

async function ensureDemoBackendInternal(): Promise<boolean> {
  if (!isBackendAutostartEnabled()) {
    console.log(
      `[demo-supervisor] autostart disabled (${BACKEND_AUTOSTART_ENV}=0): ` +
      "demo backend не запускается автоматически"
    );
    return false;
  }
  if (await isBackendUp(1200, DEMO_HEALTH_URL)) return true;
  spawnDemoBackend();
  return waitForHealth(DEMO_SPAWN_TIMEOUT_MS, DEMO_HEALTH_URL);
}

/**
 * Вернуть true, если demo-контур :3014 поднят (при необходимости — поднять).
 * Guard отдельный от governed: два контура независимы.
 */
export function ensureDemoBackend(): Promise<boolean> {
  if (!g.__mcDemoBackendEnsure) {
    g.__mcDemoBackendEnsure = ensureDemoBackendInternal().finally(() => {
      setTimeout(() => {
        delete g.__mcDemoBackendEnsure;
      }, 5_000);
    });
  }
  return g.__mcDemoBackendEnsure;
}
