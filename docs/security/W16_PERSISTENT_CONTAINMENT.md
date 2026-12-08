# W16 PERSISTENT CONTAINMENT

Дата: 2026-11-16 (UTC). Линия: `integration/w16-pilot-candidate`. Приоритет: CRITICAL.

## 1. Первопричина повторной экспозиции

Конфиденциальные архивы были добавлены в публичное дерево Git в коммите
`ea15465` (основная линия, «ae335017-c02f-4654-ba76-bafd7cb63785»): файлы
`public/downloads/MODULCONTROL_FULL_20261108_b13d4fb.tar.gz` (253 177 420 B,
SHA256 `1f8873b6dcb911d96bce490a98610b902f00aaf59b44d47f302624a6887036b5`),
его манифест и `index.html` стали tracked. Любой checkout этого состояния или
восстановление снапшота rootfs возвращает файлы на диск, а Next.js раздаёт
`public/**` статически — отсюда повторные экспозиции после sandbox reset.

Пилотная линия (845762f) не содержит тяжёлых архивов, но её
`public/downloads/index.html` содержал публичные ссылки на оба конфиденциальных
архива (b13d4fb и w15) — также устранено в рамках этой задачи.

## 2. Реализованная защита (слои)

1. **Удаление из дерева пилотной ветки** (commit на `integration/w16-pilot-candidate`):
   `git rm public/downloads/index.html` + манифест; тяжёлые archive/DB/storage/bundle
   файлы убраны из tracked-состояния (`git rm --cached`: `db/`, `download/`,
   `log-archive/`, `offsite-backups/`, `upload/`,
   `mini-services/modulcontrol-backend/data-w12/`) с сохранением локальных копий
   в закрытой директории `/home/z/w16-pilot-sensitive-offtree/` (700).
   История Git не переписывалась; старые объекты остаются только в закрытых
   recovery-источниках (bundle-07/08/09, OSSFS, PolarFS).
2. **`.gitignore` fail-closed**: `public/downloads/`, `public/**` запрещённые
   расширения (архивы, БД, bundle, .env*, ключи, документы, логи, backup),
   запрещённые имена директорий; allowlist-исключение для katalog.xlsx.
3. **HTTP-уровень: `src/middleware.ts`** (Next.js 16, подключён к сборке —
   «ƒ Proxy (Middleware)» подтверждён production-сборкой):
   - `/downloads/*` — ВСЕГДА 404;
   - любой путь с расширением вне allowlist (robots.txt, logo.svg,
     modulcontrol-katalog.xlsx, favicon.ico, site.webmanifest) и вне внутренних
     префиксов (/api/, /_next/) — 404;
   - нормализация encoded/traversal-обходов (decodeURIComponent, `..`, NUL,
     двойные слэши) — отказ.
4. **Fail-closed startup guard** `scripts/public-publication-guard.mjs --target public`:
   сканирует `public/` перед стартом; при нарушениях печатает диагностический
   отчёт и завершает процесс (exit 1). Ничего не удаляет.
5. **Build guard** `--target build`: сканирует весь `.next/` включая
   `.next/standalone/public` после production-сборки; блокирует «успешную»
   сборку, если конфиденциальные файлы попали в артефакт. Внутренние зоны:
   public-области — strict allowlist; остальное дерево сборки — blacklist-only
   (легитимные .js/.mjs), `docs/**` (csv/md/tsv) — исключены как документация.

## 3. Честное заявление об уровне edge-защиты

Caddy управляется платформой (`caddy run --config /app/Caddyfile`, файл недоступен
для записи пользователю приложения) и выполняет ТОЛЬКО reverse-proxy на :3000
(+ маршрутизацию `XTransformPort`). Edge-фильтрация на Caddy **не реализована и
не заявляется**. Фактическая точка HTTP-принуждения — Next.js middleware внутри
приложения. Это охватывает весь трафик, проходящий через Caddy (он проксирует
в приложение), но защита зависит от корректности приложения, а не от edge.

## 4. Верификация (2026-11-16)

Тест на РЕАЛЬНОМ runtime: в `public/downloads/guard-probe.txt` был физически
размещён файл (безобидный маркер), после чего:

| Вектор | Результат |
|---|---|
| GET /downloads/guard-probe.txt | 404 |
| HEAD (тот же путь) | 404 |
| Range: bytes=0-10 | 404 |
| Через Caddy :81 | 404 |
| Encoded `%64ownloads` | 404 |
| `./downloads` | 404 |
| `/public/downloads/...` префикс | 404 |
| allowlist /robots.txt | 200 |
| allowlist /logo.svg, /modulcontrol-katalog.xlsx | 200 |

Probe удалён после теста. Тест с тяжёлым архивом проведён в disposable-копии
(см. W16_STARTUP_PUBLICATION_GUARD.md §4 и W16_RESET_RECOVERY_REPORT.md).

## 5. Остаточные риски

- Защита живёт в коде приложения: при checkout старого коммита (до этой ветки)
  middleware/guards отсутствуют; восстановление снапшота rootfs может вернуть
  старое дерево без защиты. Компенсация: bundle-09 (закрытый), watchdog,
  cron-проверка 531932, и то, что тяжёлые архивы больше не tracked в актуальной
  пилотной линии.
- `.txt`-манифесты архивов вне `downloads/` разрешены политикой как «safe ext» —
  риск ссылки без payload, не конфиденциальное содержимое.
- Caddy edge-уровень недоступен без действий платформы.
