# W16 SECURITY INTEGRATION REPORT

Дата: 2026-11-16 (UTC). Сессия W16-RUNTIME-RECOVERY & CANONICAL-LINE-LOCK.

## 1. Фактическое состояние защиты в канонической ветке

Канонический tip `5004bd1` УЖЕ содержит полный защитный слой (отдельный security-коммит
W16-PERSISTENT-SECURITY): `src/middleware.ts`, `scripts/public-publication-guard.mjs`
(подключён в package.json dev/build/start), public/-allowlist, .gitignore-hardening,
5 docs/security/*. Механический перенос не требовался; проверена СОВМЕСТИМОСТЬ на runtime.

## 2. Внесённые изменения (отдельный коммит в линии восстановления)

| Commit | Изменение | Обоснование |
|---|---|---|
| `11b72dd` | next.config.ts: `outputFileTracingExcludes` (mini-services/**, db/**, offsite-backups/**, download/**, log-archive/**, upload/**, *.bundle, *.tar*, *.db, *.sqlite*) | Build guard верифицирован fail-closed на РЕАЛЬНОМ позитиве: output-tracing Next.js затягивал runtime-данные (data-pilot DB/storage/backups) в `.next/standalone` → guard корректно блокировал build (RC=1, VIOLATION-лист). После excludes: build RC=0, `guard:build` = "OK — no forbidden content in publication scope", независимый скан standalone = 0 sensitive-файлов. Guard ОСТАЁТСЯ fail-closed backstop |

Коммиты линии восстановления: `4309900` (canonical line lock) → `11b72dd` (данный) →
docs-коммит (финальный). История не переписывалась; main не затронут.

## 3. Верификация HTTP-защиты на recovery-runtime (:3100)

| Вектор | Ожидание | Факт |
|---|---|---|
| GET /downloads/index.html | 404 | 404 |
| GET /downloads/archive.tar.gz | 404 | 404 |
| GET /downloads | 404 | 404 |
| GET /downloads/ | 404/redirect-без-контента | 308 (Next trailing-slash; последующий GET /downloads → 404; байт не отдаётся) |
| GET /%64ownloads/index.html (encoded) | 404 | 404 |
| GET /./downloads/index.html (dot-segment) | 404 | 404 |
| GET /downloads/../x (traversal) | 404 | 404 |
| HEAD /downloads/x | 404 | 404 |
| Range /downloads/x | 404 (без 206) | 404 |
| GET /db/custom.db, /db/modulcontrol.db | 404 | 404 |
| GET /offsite-backups/x.db | 404 | 404 |
| GET /bundle-09-persistent-security.bundle | 404 | 404 |
| GET /.env | 404 | 404 |
| GET /robots.txt, /logo.svg, /modulcontrol-katalog.xlsx (allowlist) | 200 | 200/200/200 |
| GET /secret.txt (не-allowlist статика) | 404 | 404 |

## 4. Startup guard (fail-closed) — негативный тест

Инъекция в public/: `downloads/leak-test-archive.tar.gz`, `.env.leak-test`,
`storage/x.db`, `backups/y.tar` (артефакты теста):
- `guard:public` → RC=1, все 4 VIOLATION классифицированы;
- `bun run dev` → **RC=1, next dev НЕ стартовал** (отказ ДО прослушивания порта);
- платформенный :3000 не затронут (200).
После теста инъекция удалена (собственные тестовые артефакты); public/ = allowlist из 3 файлов.

## 5. Build guard (fail-closed + чистый build)

- Реальный позитив: RC=1 + полный VIOLATION-лист (см. §2) — до excludes.
- После excludes: RC=0, guard "OK", независимый скан `.next/standalone` — 0 файлов
  (.tar/.bundle/.db/.sqlite/.env/.pem/.key/.sql/.dump/.log).
- `.next/standalone/public/` = allowlist (logo.svg, modulcontrol-katalog.xlsx, robots.txt).
- Операционное правило: перед build очищать `.next/dev` (dev-логи Next.js 16 внутри
  сканируемой области; guard корректно fail-closed) — задокументировано в runbook-части.

## 6. Middleware vs Next.js 16 Proxy

Next.js 16.1.3 при build предупреждает: "middleware file convention is deprecated,
please use proxy". Функционально `src/middleware.ts` РАБОТАЕТ (все вектора выше — на
реальном runtime). Переименование в `proxy.ts` отложено как отдельный hardening (вне
этой сессии — принцип минимальных изменений канонической линии).

## 7. Edge-level protection

Caddy-конфиг платформы недоступен для изменения → **EXTERNAL_BLOCKED** (честная
фиксация, как и в 5004bd1). Эффективная точка enforcement — middleware + guards +
gitignore + allowlist; fail-closed поведение подтверждено на каждом уровне.

## 8. Статусы

- Защита в канонической линии: **VERIFIED** (уже включена в 5004bd1)
- Интеграционный коммит (tracing excludes): **IMPLEMENTED** (11b72dd)
- Startup guard fail-closed: **VERIFIED** (негативный тест)
- Build guard fail-closed + чистый output: **VERIFIED**
- HTTP-вектора (13 шт): **VERIFIED**
- Edge-level (Caddy): **EXTERNAL_BLOCKED**
