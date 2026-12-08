# W16 RESET RECOVERY REPORT

Дата: 2026-11-16. Хронология восстановления после sandbox state-advance.

## 1. Хронология событий среды

| Время (UTC) | Событие |
|---|---|
| 2026-11-15 ~16:00 | rootfs `c-6afb2158`: W16-SECURITY-CONTAINMENT (404, карантин, evidence, watchdog, 5 docs в docs/security/) |
| 2026-11-16 ~15:30 | rootfs `c-6afb2158`: reset → реэкспозиция (200), карантин+evidence уничтожены → re-containment, инфраструктура пересоздана |
| 2026-11-16 ~18:30 | **новый rootfs `c-6afb4cc5` (state-advance)**: HEAD продвинут a3e88f0 → `bcc0376` (cron-коммит поверх a3e88f0), node_modules восстановлены (562 пакета), правки working tree (.gitignore data-w8/w9/fixture, globals.css source(none)) сохранены, evidence+quarantine уничтожены, `public/downloads/` отсутствует, архив 404 |

## 2. Первичная фиксация состояния (до изменений)

Пакет `/home/z/w16-preservation-20261116T1842Z` (копии в `/home/sync/` и
`/tmp/my-project/`, SHA закрытой копии архива сверен — `1f8873b6…36b5`,
HTTP-недоступность проверена на :3000 и :81):
- git-state: HEAD `bcc0376` (+ ANOMALY-NOTE: задача ожидала a3e88f0), полный
  `git status --porcelain`, полный `git diff`, log-8;
- config-changes: .gitignore, globals.css, backend .gitignore, next.config.ts,
  package.json (копии + diff);
- containment-facts: DOWNLOADS_DIR_ABSENT, NOTE об уничтоженном evidence;
- archive-inventory: SHA256 всех доступных архивов (OSSFS, PolarFS
  public/downloads, w16-work bundles, mc-final-hardened bundles);
- db-state: stat+SHA256 db/*.db, prisma-схема, backend-процессы, root-owned dirs;
- tree-state: top-структуры трёх хранилищ + ПОЛНАЯ SHA-инвентаризация
  rootfs-дерева до изменений (59 976 файлов).

## 3. Восстановление пилотной линии из bundle-08

- Источник: `/home/sync/w16-work/bundle-08-full-project.bundle`, 756 598 102 B,
  SHA256 `a8ba060d7c97e5e13c995cf615d0f070ba1d1d2221efc071e92f27a055620d8c`
  == манифесту ✓; `git bundle verify` = «records a complete history» ✓; 36 refs ✓.
- Ключевые коммиты присутствуют и верифицированы: `845762f` (pilot candidate
  tip), `ff7d48d` (w16-acceptance-final), `c3c2160` (W15 close-out),
  `8b26ae8` (main tip по манифесту).
- Fetch в изолированный namespace `refs/bundle08/*` (main не тронут);
  merge-base с текущим main: ОТСУТСТВУЕТ (подтверждено, histories unlinked).
- Worktree `/home/z/w16-pilot-wt` @ ветка `integration/w16-pilot-candidate`
  (= 845762f), 1313 файлов.

## 4. Восстановление runtime (rootfs)

1. Turbopack FATAL: «Unable to watch mini-services/modulcontrol-backend/data-w8
   — Permission denied» — директории `data*`, `upload` восстановились как
   root:root 700. Отклонённые пути: sudo (пароль недоступен), rename (нужен
   write на саму директорию для обновления `..`), symlink (запрещён sandbox),
   gitignore (Turbopack glob его игнорирует).
   Решение: `src/app/globals.css` → `@import "tailwindcss" source(none);` +
   `@source "../../src/**/*.{ts,tsx,js,jsx,mdx}"` — сканирование Tailwind
   ограничено `src/`, glob больше не обходит mini-services. Изменение сохранено
   и НЕ откатывается (верифицировано §7: build + страницы).
2. Диск: rootfs 100% → очистка регенерируемых кэшей (puppeteer/playwright/pip)
   + удаление 7 rootfs-директорий после пофайловой верификации против PolarFS
   (см. W16_ROOTFS_DEDUP_INTEGRITY.md) → 7.4G освобождено.
3. Запуск: штатный платформенный `.zscripts/dev.sh` (bun install → db:push →
   next dev → health check PASS → mini-services).

## 5. Верификация защиты в disposable-копии (старое состояние публикации)

Disposable-клон пилотной линии; в `public/downloads/` инъекция исторического
состояния: `MODULCONTROL_FULL_20261108_b13d4fb.tar.gz` (копия из закрытого
хранилища) + старый `index.html` + манифест.
- T1: `bun run dev` → guard ЗАБЛОКИРОВАЛ старт (exit 1; отчёт перечислил
  архив, index.html-нарушения). Файлы НЕ удалялись guard'ом.
- T2: старт в обход guard'а (прямой `next dev -p 3101`, симуляция неверной
  эксплуатации) → сервер работает, НО:
  - GET/HEAD/Range `/downloads/MODULCONTROL_FULL_20261108_b13d4fb.tar.gz` → 404
    (файл физически на диске; клиент не получил ни байта);
  - encoded `%64ownloads`, `./downloads`, `/public/downloads/…` → 404;
  - через Caddy `:81?XTransformPort=3101` → 404;
  - allowlist (`/robots.txt`) → 200.
- T3: clean-checkout из НОВОГО bundle-09 (защищённый tip) → приложение стартует
  (guard OK), `/downloads/*` → 404, исторические архивы не публикуются.
- T4 (справочно): clean-checkout из СТАРОГО bundle-08 (845762f) → в дереве
  присутствуют только манифест+index.html (тяжёлые архивы в той ветке не
  tracked) → реальные архивы 404; index.html отдаётся со «мёртвыми» ссылками —
  не утечка payload, но именно поэтому защитный tip (bundle-09) объявлен
  канонической точкой восстановления.

Disposable-копия после тестов удалена (включая инъекцию); PolarFS/OSSFS
источники не менялись. Настоящий sandbox reset НЕ выполнялся.

## 6. Хронология Turbopack/экспозиции (сводно)

Все проверки конечного состояния: `/downloads/*` → 404 (вкл. Range),
`/` → 200, guard OK, middleware в сборке, `public/downloads` отсутствует.
