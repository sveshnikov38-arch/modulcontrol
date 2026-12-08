/**
 * Next.js instrumentation: при старте сервера поднимает backend MODULCONTROL
 * (:3010), если он не отвечает. Запуск выполняется в фоне, старт сервера
 * не блокируется. Backend становится потомком процесса Next.js и не зависит
 * от жизненного цикла shell-сессий.
 *
 * WRITE-LOCKDOWN IMPLEMENTATION GATE (задание §5): автозапуск управляется
 * флагом MC_BACKEND_AUTOSTART. При значении "0" instrumentation НЕ вызывает
 * ensureBackend() вовсе — сервер Next.js стартует без попытки подъёма backend
 * (один из трёх известных триггеров автозапуска; остальные два — self-heal
 * при 502 proxy и SSE reconnect — гейтятся той же проверкой внутри
 * ensureBackend()). Штатный запуск остаётся отдельной операцией.
 */
export async function register() {
  // Динамический импорт: instrumentation может загружаться и в edge-контексте,
  // где child_process недоступен.
  if (process.env.NEXT_RUNTIME !== "nodejs") return;
  if ((process.env.MC_BACKEND_AUTOSTART ?? "").trim() === "0") {
    console.log(
      "[backend-supervisor] autostart disabled (MC_BACKEND_AUTOSTART=0): " +
      "instrumentation.register не поднимает backend"
    );
    return;
  }
  setTimeout(() => {
    // W17-RUNTIME-RECOVERY: поднимаем ОБОА независимых контура (guards раздельные):
    //  - governed :3010 (bootstrap.sh; WRITE_LOCKDOWN=1 — заморозка по решению владельца);
    //  - demo :3014 (start_demo.sh; живое демо для ЛК, штатный demo-режим продукта).
    import("@/lib/backend-supervisor")
      .then(({ ensureBackend, ensureDemoBackend }) =>
        Promise.allSettled([ensureBackend(), ensureDemoBackend()])
      )
      .then((results) => {
        const state = (r: PromiseSettledResult<boolean>) =>
          r.status === "fulfilled" && r.value ? "ready" : "FAILED to start";
        console.log(
          `[backend-supervisor] backend :3010 ${state(results[0])}; demo :3014 ${state(results[1])}`
        );
      })
      .catch((e) => console.error("[backend-supervisor] error:", e));
  }, 500);
}
