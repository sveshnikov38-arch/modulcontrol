# W16.5 PROXY HARDENING (§2)

Дата: 2026-11-17 (UTC). Направление 2 W16.5-OWNER-GATE.
Статусы: VERIFIED / IMPLEMENTED / PARTIAL / MISSING / CONFLICT / EXTERNAL_BLOCKED / UNKNOWN.
Коммит направления: `b43fe41` (ветка `w16-5-owner-gate` от recovery tip `a92f429`).

## 1. Что было до

- `src/middleware.ts` (W16-PERSISTENT-SECURITY §3-B): fail-closed HTTP-гард
  публикации — hard-deny `/downloads/*`, deny статических файлов вне allowlist,
  нормализация encoded/traversal. Работал, но Next.js 16.1.3 при сборке
  фиксировал deprecation: «The middleware file convention is deprecated. Please
  use proxy instead» (наблюдение W16, подтверждено W16.5 в baseline-логе).

## 2. Миграция (реализовано)

| Пункт | Статус | Доказательство |
|---|---|---|
| Официальный механизм Next 16 изучен | VERIFIED | installed next 16.1.3: `PROXY_FILENAME`, template `middleware.js`: `handlerUserland = (isProxy ? mod.proxy : mod.middleware) || mod.default`; proxy.ts обязан экспортировать функцию `proxy` или default |
| `src/middleware.ts` → `src/proxy.ts` | IMPLEMENTED | `git mv`, функция `middleware()` → `proxy()`; политика, allowlist и matcher (`/((?!_next/static|_next/image).*)`) БЕЗ изменений |
| Поведение авторизации/tenant isolation не изменено | VERIFIED | изменения касаются ТОЛЬКО HTTP-гарда публикации; бэкенд-авторизация не затронута |
| Старая реализация удалена после доказанной эквивалентности | VERIFIED | удаление — часть коммита `b43fe41`, выполнено ПОСЛЕ прохождения батареи (§3) |
| Deprecation warning устранён | VERIFIED | baseline-лог: 1×"deprecated"; proxy-лог: 0 |

## 3. Эквивалентность до/после (17-векторная батарея)

Батарея: `scripts/security/http-containment-battery.sh` (новый переиспользуемый
артефакт, W16 13 векторов + 4 дополнения; allowlist-позитивы: robots.txt,
logo.svg, `/`; deny-векторы: /downloads/* ×6 включая HEAD/Range/encoded,
traversal, dot-segment, .env, db-direct, package.json, double-slash).

| Режим | Реализация | Результат |
|---|---|---|
| dev :3100 | middleware.ts (ДО) | **17/17 PASS** |
| dev :3100 | proxy.ts (ПОСЛЕ) | **17/17 PASS**, статусы по-векторно идентичны (404/308/200) |
| production standalone :3100 | proxy.ts | **17/17 PASS** |
| recovered workspace :3100 (dev) | proxy.ts | **17/17 PASS** |

## 4. Production build + UI smoke

| Проверка | Результат |
|---|---|
| `bun run build` (RC=0) с guard:build | VERIFIED |
| Независимый sweep .next/standalone на .db/.bundle/.tar.gz/.out/.sql/.env* | VERIFIED (0 файлов) |
| UI smoke (agent-browser, production standalone) | VERIFIED: лендинг рендерится полностью, console errors 0, скриншот ui-landing.png; encoded traversal из адресной строки браузера → навигация отклонена (404-ответ) |

## 5. Важные находки (честная фиксация)

1. **Next 16 Turbopack игнорирует `outputFileTracingExcludes`** — контрольный
   эксперимент: probe-файл `mini-services/.../tracing-probe-7f3a.txt` попал в
   `.next/standalone` несмотря на exclude `mini-services/**`. Следствие:
   W16-исключения (11b72dd) при Turbopack-сборках НЕ действуют; единственный
   работающий enforcement — fail-closed publication guard (подтверждён реальными
   позитивами: он остановил сборку с test-артефактами и katalog.xlsx).
   Защитная стратегия, которая фактически работает: runtime-данные живут ВНЕ
   build tree (PolarFS/governed-хранилища), guard — backstop.
2. **Workspace-root autodetection**: Next 16 определял корень трассировки как
   `/tmp/my-project` (PolarFS-зеркало с package.json/bun.lock выше по дереву) →
   анкерные excludes матчится не от корня приложения. Исправлено пином
   `outputFileTracingRoot: __dirname` (real positive до фикса: mini-services
   утекал в standalone; guard остановил сборку).
3. **guard build-mode refinement**: allowlist-ассеты в public-сcope внутри
   standalone не должны флагироваться как forbidden-extension
   (modulcontrol-katalog.xlsx); порядок проверок: forbidden-DIR → allowlist →
   forbidden-EXT (public/downloads/x остаётся violation).

## 6. Ограничения

- Caddy/edge — EXTERNAL_BLOCKED (см. W16_5_INFRASTRUCTURE_HANDOFF.md).
- Turbopack standalone включает весь проект (код/docs) минусWorking excludes —
  свойство платформы Next 16; чувствительных данных в scope нет (sweep 0),
  HTTP-доступ к ним закрыт батареей (17/17).
