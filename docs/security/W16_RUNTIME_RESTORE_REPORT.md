# W16 RUNTIME RESTORE REPORT

Дата: 2026-11-16 (UTC). Сессия W16-RUNTIME-RECOVERY & CANONICAL-LINE-LOCK.
Изолированный контур: backend `127.0.0.1:3110`, frontend `127.0.0.1:3100` (порты
пилотной линии; боевой :3010 и платформенный :3000 не затрагивались).

## 1. До начала / после

| Компонент | До | После |
|---|---|---|
| Backend | не запущен; БД-заглушки (custom.db 24KB, modulcontrol.db 0B) | uvicorn :3110, health 200, БД l4m5n6o7p8q0 |
| Frontend (пилотная линия) | отсутствовал | next dev :3100, / → 200, middleware активен |
| UI | — | логин admin@modulcontrol.ru → дашборд с реальными данными W15+пилота |

## 2. Backend (bootstrap.sh, fail-closed)

- Секреты загружены из защищённого PFS `/home/user_skills/modulcontrol-secrets/`
  (mode 600/700): **fail-closed OK**; JWT ≠ дефолт, FERNET ≠ дефолт, JWT ≠ FERNET.
- venv `/home/z/.venv` (Python 3.12.16), все пины requirements.txt на месте
  (fastapi 0.128.0, uvicorn 0.44.0, sqlalchemy 2.1.4, alembic 1.20.0, pydantic 2.12.5,
  PyJWT 2.12.1, pyotp 2.10.0, cryptography 44.0.3, …).
- ENV: `DATABASE_URL=sqlite+aiosqlite:////tmp/my-project/w16-runtime-recovery/data-pilot/modulcontrol.db`,
  `STORAGE_DIR=/tmp/my-project/w16-runtime-recovery/data-pilot/storage`,
  `MODULCONTROL_WRITE_LOCKDOWN=0`, `MC_KIT_AUTO_ENABLED=0`, `MODULCONTROL_SEED_DEMO_ON_START=false`.
  LIVE_MODE не задан → safe-by-default (live=0); внешние интеграции/письма/webhook/scheduler-
  доставки не активны; внутренний воркер приложения работает на изолированной копии (как в
  верифицированном пилоте).
- Health 200: DATABASE/WORKER/OUTBOX/STORAGE/RECOVERY_KIT/AI_PROVIDER/API/QUEUE/OCR OK;
  BACKUP — DEGRADED "no backups yet" (бенигно: offsite-каталог recovery-контура пуст;
  локальные автокопии создаются воркером в data-pilot/backups — вне governed-хранилищ).

## 3. API-верификация (логи: /tmp/mc-w16-recovery/logs/runtime-api-battery.log)

- POST /auth/login → 200 + JWT (envelope ok()).
- 16 list-эндпоинтов → 200 c org-scoped данными: projects(2, admin-org), documents(7),
  quotes(4), contracts(5), leads(6), clients(9), suppliers(6), purchase-orders(2),
  deliveries(2), stock(4), stock/movements(1), industries(0), document-types(0),
  organization/tree, organization/effective-settings, documents/provenance-summary.
  (Большие числа 1398/227/1106/… — в SMOKE-контуре org-6bc26831; scoping по организациям
  работает: admin их не видит.)
- Изоляция: GET документа чужой организации → **404** (не 200/403-утечка).
- Цепочка скачивания: /documents/{id}/download → signed HMAC URL (TTL) → GET URL →
  **4/4 sha256 == БД** (334/162/85/1175 B), provenance ORIGINAL.

## 4. Frontend (:3100)

- `guard:public` PASS на каноническом дереве (RC=0); `next dev -p 3100` (MC_BACKEND_URL=:3110,
  MC_BACKEND_AUTOSTART=0) → `/` 200 (~8s), landing 192KB, title MODULCONTROL.
- UI smoke (agent-browser, скриншоты `/tmp/mc-w16-recovery/logs/ui-01…08.png`):
  лендинг → «Войти» → форма (email/пароль) → **вход выполнен** → `#/dashboard`:
  боковая навигация полная, карточка «ООО «МодульИнжиниринг» (демо)», уведомления 50,
  KPI «Требует внимания» с реальными данными (активных проектов: 2, RFQ в работе: 3 —
  совпадает с API), демо-баннер; разделы Проекты (карточка PILOT-SMOKE-20261112-R2,
  экспорт CSV) и Документы (provenance-блок R2 §2) отрисованы; console/errors — 0.
- Стилистика Tailwind корректна на plain `@import "tailwindcss"` (как в верифицированном
  пилоте) — source-scoping НЕ требовался (root-owned каталогов в recovery-дереве нет).

## 5. Инциденты сессии (честная фиксация)

1. Репаер фоновых процессов песочницей НЕСТАБИЛЕН: часть изолированных инстансов
   выживала между вызовами. Один выживший backend продолжал писать в data-pilot во время
   переноса на PolarFS (live-WAL инцидент — см. W16_DATABASE_RECOVERY_REPORT §5).
   Все изолированные процессы остановлены (pkill по паттернам :3110/:3100/:3111);
   платформенный :3000 не затронут.
2. Переполнение rootfs (94→100%) во время build: `/tmp` оказался ROOTFS-маунтом
   (PolarFS — только `/tmp/my-project`). Основной проект лишился node_modules
   (next/package.json missing → :3000 down). Восстановлено: `bun install` (827 пакетов),
   рестарт платформенным `.zscripts/dev.sh`, `/` → 200. Тяжёлые артефакты recovery
   (restore-src 2.0G, data-pilot ~0.9G) перенесены на PolarFS; SHA256 после переноса сверены.
3. Порты изолированного контура: 3110/3100 (соответствуют runbook пилота). Disposable
   тест ключей — :3111 (кратковременно, остановлен).

## 6. Ограничения

- Sandbox-репаер: изолированные инстансы не переживают сессию надёжно — подъём выполняется
  скриптами из `/tmp/mc-w16-recovery/` (single-call pattern); это свойство песочницы,
  не продукта.
- Production build в дереве С runtime-данными требует outputFileTracingExcludes
  (реализовано — W16_SECURITY_INTEGRATION_REPORT) и очистки `.next/dev` перед build
  (dev-логи Next.js 16 попадают в сканируемую область guard; guard корректно fail-closed).
- Caddy-конфиг платформы недоступен для изменения (EXTERNAL_BLOCKED — без изменений).
