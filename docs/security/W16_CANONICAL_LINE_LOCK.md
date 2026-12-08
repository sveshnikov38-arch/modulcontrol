# W16 CANONICAL LINE LOCK

Дата: 2026-11-16 (UTC), сессия W16-RUNTIME-RECOVERY & CANONICAL-LINE-LOCK.
Статус: **ЗАКРЕПЛЕНО** (canonical line lock). Только фиксация фактов; никакая
история не переписывалась, никакие ветки не объединялись, `main` не изменялся.

## 1. Верифицированные источники (проверено в этой сессии)

| Артефакт | Хранилище | Размер (B) | SHA256 | Проверка |
|---|---|---|---|---|
| bundle-09-persistent-security.bundle | PolarFS `/tmp/my-project/w16-preservation-20261116T1842Z/bundles/` | 126 223 484 | `924a12bf5fe2403080c190732f8abc216b667394996fd9c97c406a5b24e93fc1` | SHA256 == manifest; `git bundle verify` = "The bundle records a complete history" |
| bundle-09-persistent-security.bundle | OSSFS `/home/sync/w16-work/` | 126 223 484 | `924a12bf5fe2403080c190732f8abc216b667394996fd9c97c406a5b24e93fc1` | SHA256 идентичен PolarFS-копии |
| bundle-08-full-project.bundle | OSSFS `/home/sync/w16-work/` | 756 598 102 | `a8ba060d7c97e5e13c995cf615d0f070ba1d1d2221efc071e92f27a055620d8c` | SHA256 == manifest 2026-11-12; `git bundle verify` OK (в репозитории) |

Примечание: `/home/sync` — OSSFS-монтирование (НЕ независимый облачный
провайдер). Два пути хранения (OSSFS + PolarFS) используются как раздельные
хранилища, но не декларируются как независимое резервирование провайдеров.

## 2. Refs bundle-09 (3 refs, восстановлены и подтверждены)

```
refs/heads/integration/w16-pilot-candidate        = 5004bd1bf6ee1772e275cfd440264a661b4ebf6e
refs/heads/security/w16-publication-containment   = 5004bd1bf6ee1772e275cfd440264a661b4ebf6e
refs/bundle08/heads/integration/w16-pilot-candidate = 845762f2b83ca59cdbb3b7aec80d21e8480b8f3d
```

## 3. Refs bundle-08 (восстановлены в namespace `refs/bundle08/*`, только fetch)

```
refs/heads/main                                   = 8b26ae8449b5565a18689f96815b547fc4943f81
refs/heads/integration/w16-pilot-candidate        = 845762f2b83ca59cdbb3b7aec80d21e8480b8f3d
refs/heads/w16-acceptance-final                   = ff7d48dc828ca427a5347569266b2e14a8cc86f5
refs/heads/w16-acceptance-fix                     = 179fcc196f03f3507aa9858e17d086937ad395a8
refs/heads/w16-acceptance                         = 32f33a683e4fbb5d5dc2e2bdf216222cfd487c7f
refs/bundle07/main                                = a3e88f060d0cb86ed505a327480933c226f82d9c (W14-3)
refs/bundle07/witness/*, refs/bundle07/w5-*, refs/bundle07/bundle-c14/* — см. git for-each-ref refs/bundle08/
```

## 4. Родословная (проверено `git merge-base` / `rev-parse`)

- `5004bd1` parent = `845762f` (W16-PILOT-READINESS) — подтверждено.
- `845762f` — предок `5004bd1` — подтверждено.
- W15 checkpoint `c3c2160` — предок `5004bd1` — подтверждено.
- Линия main (`8b26ae8`, `a3e88f0`, `bcc0376`) и линия пилота — **НЕ имеют
  общего merge-base** (disjoint histories, подтверждено повторно). Автоматическое
  объединение невозможно и запрещено; не предпринимается.

## 5. Решение: каноническая линия

**Каноническая линия продолжения W16: `integration/w16-pilot-candidate` @ `5004bd1bf6ee1772e275cfd440264a661b4ebf6e`.**

Обоснование:
1. Оба refs (integration + security) указывают на ОДИН и тот же коммит —
   различий между ветками нет (git: identical tips).
2. `5004bd1` = «W16-PERSISTENT-SECURITY: publication fail-closed protection +
   sensitive data out of tree + docs» — содержит весь защитный слой:
   - `src/middleware.ts` (allowlist статики, /downloads/* → 404, traversal-нормализация);
   - `scripts/public-publication-guard.mjs` (fail-closed startup/build guard,
     подключён в package.json `dev`/`build`/`start`, `guard:public`/`guard:build`);
   - public/ allowlist: только `robots.txt`, `logo.svg`, `modulcontrol-katalog.xlsx`;
   - sensitive-данные удалены из tracked-дерева (data-w12 227 файлов, upload/*,
     public/downloads/*, offsite-backups/*.db);
   - docs/security/* (5 документов W16-PERSISTENT-SECURITY).
3. Рабочая защитная функциональность подтверждена ранее (S4 disposable-тесты
   2026-11-16: T1 fail-closed startup, T2 HTTP-вектора, T3 clean-checkout).

Рабочая ветка восстановления (создана в этой сессии, изолированный clone из
bundle-09 в `/tmp/mc-w16-recovery/recovery-git`):

```
recovery/w16-runtime-20261116  @ 5004bd1bf6ee1772e275cfd440264a661b4ebf6e
```

## 6. W16 security commits, включённые в каноническую линию

| Commit | Содержание |
|---|---|
| `5004bd1` | W16-PERSISTENT-SECURITY: весь защитный слой (см. §5.2) — единственный security-коммит поверх пилота |

(Защитные изменения пилотной линии 845762f включены по наследству; список
предшествующих commits — см. `git log` от `281d47f` до `845762f`.)

## 7. Изменения, ОТСУТСТВУЮЩИЕ в канонической линии (оценка, не переносились механически)

| Изменение (rootfs main-line, коммит `bcc0376` или утраченные незакоммиченные правки) | Статус для канонической линии | Решение |
|---|---|---|
| Tailwind `@import "tailwindcss" source(none)` + `@source "../../src/**/*"` | НЕ входит в 5004bd1 (там plain `@import "tailwindcss";`) | В recovery-среде НЕ требуется, пока root-owned каталоги данных отсутствуют (все файлы recovery-дерева принадлежат z). Применяется ТОЛЬКО если Turbopack-fatal воспроизведётся; в этом случае — отдельный коммит с полной проверкой рендера UI |
| `.gitignore` root-уровня: `data-w8/`, `data-w9/`, `data-w8-fixture/`, `/upload/` | Покрыто правилом `/mini-services/modulcontrol-backend/data*/` + `/upload/` в 5004bd1 | Дополнительных правок не требуется |
| «Зеркальная» middleware-реализация в main-линии | Утрачена при reset до коммита (в `bcc0376` middleware отсутствует); main — НЕ линия продолжения W16 | Не восстанавливается в main (main заморожен, §0.3); защита живёт в канонической линии |

## 8. Правила зафиксированы

1. `main` НЕ изменяется и не используется как источник восстановления.
2. Никаких merge/rebase/history-rewrite; новые коммиты — только поверх `5004bd1`
   в ветке восстановления.
3. Никаких искусственных snapshot-коммитов, подменяющих исходные commits.
4. bundle-08/bundle-09 и все существующие архивы/манифесты — только чтение.
5. Runtime-данные (БД/storage) в git НЕ включаются (guard + .gitignore).

## 9. Воспроизведение (runbook)

```bash
git clone /home/sync/w16-work/bundle-09-persistent-security.bundle <dir> && cd <dir>
git checkout -b recovery/w16-runtime-20261116 5004bd1bf6ee1772e275cfd440264a661b4ebf6e
git fetch /home/sync/w16-work/bundle-08-full-project.bundle \
  'refs/heads/*:refs/bundle08/heads/*' 'refs/bundle07/*:refs/bundle08/bundle07/*'
```
