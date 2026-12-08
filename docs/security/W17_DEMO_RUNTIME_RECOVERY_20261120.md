# W17-RECOVERY — восстановление живого демо и ЛК после сброса песочницы (2026-11-20)

Запрос владельца: «авторизация в ЛК выдает ошибку 502, живое демо не доступно —
запусти полный анализ проекта и исправь баги».

## 1. Диагноз (три слоя одной аварии)

1. **Sandbox reset стёр runtime-пару backend'а** (`mini-services/modulcontrol-backend/
   data/modulcontrol.db` + `data/storage/`). Runtime-данные НЕ входят в файловый
   snapshot checkout'а; fail-closed bootstrap корректно отказал запуску
   («БД отсутствует — запуск прерван, чтобы не поднять backend на новой пустой БД»).
   Итог: порта :3010 нет → proxy отвечает 502 на `POST /api/mc/auth/demo`.
2. **Смешанные версии файлов после восстановления**: `app/domain/source_priority.py`
   и `app/domain/workflows.py` были старой ревизии (без `ORG_SETTINGS_KEY`) →
   `ImportError` при контрольном импорте `app.main` (второй отказ bootstrap).
   Остальное дерево совпадало с каноническим tip (проверено `diff -rq`: только 2 файла).
3. **Архитектурный слой (не дефект, а решение владельца)**: governed :3010 —
   WRITE_LOCKDOWN=1 (W16.6, fail-closed восстановлен намеренно). Правило 4 lockdown:
   login/demo/refresh (POST) отклоняются наравне с прочими записями. При этом
   ЛК (:3000) проксировал именно на :3010 → авторизация в принципе невозможна
   на governed-контура. «Живое демо» требовало записываемый контур.

## 2. Исправления (канонический tip `5feff98`, mirror `dc7efbe`)

1. **bootstrap.sh 1.0.8 — GOVERNED-FALLBACK**: если конфигурированный файл БД
   отсутствует/пуст, а каноническая governed-пара на PolarFS
   (`/tmp/my-project/governed-live/`) цела — DATABASE_URL/STORAGE_DIR
   перепривязываются на неё (тот же путь, что у штатного restart-backend.sh;
   копия НЕ создаётся — исключено расщепление WAL/-shm между путями).
   Fail-closed сохранён (governed-пара отсутствует → прежний FATAL + runbook).
   Opt-out: `MC_BOOTSTRAP_GOVERNED_FALLBACK=0`.
2. **Ре-синк смешанных версий**: 2 доменных файла восстановлены из канонического
   tip; dry-run bootstrap зелёный (секреты → зависимости → governed-fallback →
   импорт app.main → OK).
3. **Demo-контур :3014** (`mini-services/modulcontrol-backend/scripts/start_demo.sh`)
   — штатный demo-режим продукта: `MODULCONTROL_ENVIRONMENT=development` +
   `MODULCONTROL_SEED_DEMO_ON_START=true` → при первом старте init_db + полный
   демо-сценарий «Северный завод» на свежей disposable PolarFS-паре
   (`/tmp/my-project/demo-live/`: demo.env chmod 600 со СВОИМИ секретами ≠
   governed/pilot, собственные БД/storage). Гейты launcher'а: DATABASE_URL только
   внутри `/tmp/my-project/demo-live/` (fail-closed против указания боевой БД),
   секреты ≠ дефолт, CORS allowlist, без debug/reload.
4. **Supervisor/proxy wiring**: `ensureDemoBackend()` — тот же доказанный паттерн
   (detached потомок процесса Next.js, переживает reaper shell-сессий; отдельный
   guard); proxy self-heal стал contour-aware (MC_BACKEND_URL определяет контур);
   instrumentation поднимает ОБОА контура; `.env`: `MC_BACKEND_URL=http://127.0.0.1:3014`.
5. **Deployment-mirror восстановлен**: platform index/HEAD откатился к W14-эпохе
   при сбросе (файлы на диске — W17). `git fetch` канонического tip +
   `read-tree -u --reset` + mirror-коммит `dc7efbe`; tree-equality vs canonical
   VERIFIED (diff = 0), worktree чист.

## 3. Верификация (свежая, 2026-11-20)

- governed :3010 ready (lockdown ACTIVE; CRITICAL по WORKER/SCHEDULER —
  штатно: в lockdown фон не стартует, §4.8; DATABASE/STORAGE/API — OK).
- demo :3014 ready, `/health` = HEALTHY, все компоненты OK, демо-сценарий засеян
  (worker/scheduler работают, overdue/rule-события демо-данных видны).
- `POST /api/mc/auth/demo` через proxy → **200**, JWT выдан; GET projects/leads/
  clients → 200 с данными («Северный завод — модернизация КИПиА», договор,
  недопоставки, Margin Guard-риски).
- Браузерная E2E (agent-browser): лендинг → «Посмотреть живое демо» → ЛК
  («ДП Демо Пользователь», «ДЕМО-СТЕНД») → раздел «Проекты» с трассировкой;
  консоль без ошибок. Скриншот: `tool-results/w17-demo-projects-verified.png`.
- Полный owner-цикл: `POST /auth/register` 200 (org создана) →
  `POST /auth/login` 200 (JWT). `.local`-домены корректно отклоняются 422
  (RFC-строгость email-validator — по design).
- `bun run lint` — чисто.

## 4. Контурная архитектура (после восстановления)

| Контур | Порт | Launcher | Режим | Назначение |
|---|---|---|---|---|
| Governed | 3010 | bootstrap.sh (1.0.8, governed-fallback) | WRITE_LOCKDOWN=1, фон off (§4.8) | замороженная доказательная база; read-only API-верификация |
| Pilot | 3012 | start_pilot.sh (не изменён) | production-гейты, записи разрешены | операционный пилот владельца (§6 W17) |
| Demo | 3014 | start_demo.sh (новый) | development demo-mode, seed_on_start | живое демо ЛК (:3000 → MC_BACKEND_URL) |

Данные demo-контура disposable и персистентны на PolarFS: после сброса
процессы поднимаются supervisor'ом автоматически (первый спавн засеивает
сценарий при пустой БД; повторные — переиспользуют существующую demo-БД,
данные между сбросами сохраняются).

## 5. Ограничения (честно)

- governed :3010 CRITICAL по WORKER/SCHEDULER — ожидаемое следствие lockdown,
  не дефект (фон в заморозке запрещён решением владельца).
- Demo-БД мала (<10MB) — maintenance-офсайт-гейт помечает её копию
  BACKUP_INVALID («подозрительно мала») — эвристика боевого порога, для
  disposable demo-контура не является сбоем.
- `db/custom.db` (Prisma-скаффолд User/Post, продуктом не используется) удалён
  из mirror-трекинга по каноническому дереву; копия сохранена в
  `/tmp/my-project/w17-platform-recovery-backups/`.
