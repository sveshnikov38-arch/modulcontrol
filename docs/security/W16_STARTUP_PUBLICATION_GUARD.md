# W16 STARTUP / PUBLICATION GUARD

Дата: 2026-11-16. Компонент: `scripts/public-publication-guard.mjs` + `src/middleware.ts`.

## 1. Режимы

| Режим | Скоуп | Политика | Точка подключения |
|---|---|---|---|
| `--target public` | `./public/**` | strict fail-closed allowlist | `bun run dev`, `bun run start`, (косвенно `.zscripts/dev.sh` → `bun run dev`) |
| `--target build` | `./.next/**` + `.next/standalone/public` | blacklist-only для дерева сборки; strict allowlist для public-зон | `bun run build` (после копирования standalone) |

## 2. Политика (fail-closed)

- **Allowlist (публичные файлы)**: `robots.txt`, `logo.svg`,
  `modulcontrol-katalog.xlsx`, `favicon.ico`, `site.webmanifest` — разрешены
  явно, приоритет над остальными правилами.
- **Safe-расширения** (остальные файлы в public): txt, svg, png, jpg, jpeg,
  webp, gif, ico, xml, webmanifest, woff, woff2, ttf, otf, css, map.
- **Запрещено всегда**: `.tar/.tar.gz/.tgz/.gz/.zip/.7z/.rar/.bz2/.xz/.zst`,
  `.bundle/.pack/.idx`, `.db/.sqlite/.sqlite3/.dump/.sql`, `.env*`,
  `.pem/.key/.p12/.pfx/.crt`, `.pdf/.csv/.doc/.docx/.xlsx/.pptx/.xls/.ppt`,
  `.log/.out/.bak/.old/.orig/.swp`; имена директорий `downloads/storage/backup*/
  dumps/archive*/.git-backup*`.
- **Нарушение → диагностический отчёт (каждый файл + причина) → exit 1.**
  Ничего не удаляется, права не меняются, файлы не перемещаются автоматически.

## 3. Результаты самотестирования (2026-11-16)

- Чистый public (3 allowlist-файла): `OK — no forbidden content`, exit 0.
- Инъекция тестовых нарушений в `public/.guardtest-downloads/`:
  `.env` → VIOLATION (secret file), `test.db` → VIOLATION (forbidden extension),
  `backup.tar.gz` → VIOLATION (archive). Отчёт содержит полный список. Exit 1.
- Ложных срабатываний на allowlist нет (katalog.xlsx разрешён).

## 4. Реальный улов build-режима

Первая production-сборка пилотной ветки БЫЛА ЗАБЛОКИРОВАНА guard'ом:
`.next/standalone/` содержал `db/custom.db`, `db/modulcontrol.db`,
`download/MODULCONTROL_DATA_RECOVERY_20261009.tar.gz` (124.6MB),
`download/MODULCONTROL_SOURCE_RECOVERY_20261009.tar.gz`,
`offsite-backups/*.db` (DB-снимки), `mini-services/modulcontrol-backend/data-w12/`
(БД + file storage с бизнес-документами), `log-archive/*.gz`, `upload/*`.
Причина: пилотная ветка (845762f) содержала эти файлы в tracked-состоянии.
Исправление: `git rm --cached` + перенос копий в закрытую директорию
`/home/z/w16-pilot-sensitive-offtree/` (700) + `.gitignore`. Повторная сборка
прошла чисто. Без guard'а конфиденциальные файлы ушли бы в deployment-артефакт.

## 5. Тест disposable-копии (восстановлено старое состояние публикации)

В disposable-клон восстановлено старое состояние публикации (b13d4fb.tar.gz +
index.html + манифест в `public/downloads/`):
1. `bun run dev` (через guard) → старт ЗАБЛОКИРОВАН (exit 1, отчёт с перечнем
   нарушений) — fail-closed подтверждён.
2. Обход guard'а (прямой `next dev`, симуляция неправильной конфигурации) →
   сервер поднялся, но middleware вернул 404 на все векторы (GET/HEAD/Range/
   encoded/Caddy) при физически существующем файле — клиент не получил ни
   байта архива. Детали: W16_RESET_RECOVERY_REPORT.md §5.

## 6. Ограничения

- Guard выполняется в контексте приложения: если кто-то запускает сервер в
  обход всех entrypoints (прямой `next start` без guard), остаётся middleware —
  последний обязательный слой в составе сборки.
- Guard не сканирует произвольные каталоги вне public/ и .next/ (сущности вне
  публикации не входят в скоуп задачи).
