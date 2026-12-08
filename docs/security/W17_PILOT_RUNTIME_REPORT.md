# W17-FINAL §6 — ОТЧЁТ: независимый операционный pilot runtime (2026-11-19)

## Архитектура
- **Governed runtime (:3010) НЕ ТРОНУТ**: WRITE_LOCKDOWN=ACTIVE (fail-closed env,
  любое значение кроме "0" = ACTIVE), SQLite governed pair на PolarFS
  `/tmp/my-project/governed-live/` (DB SHA256 `632160348d…` pristine W16,
  storage 232 объекта). Воркеры/схедулер governed-контура — выключены по design.
- **Pilot runtime (:3012)** — полностью независимый disposable контур на PolarFS
  `/tmp/my-project/w17-pilot-runtime/`:
  - `pilot.db` (свежая БД, init_db create_all через штатный entrypoint);
  - `storage/` (отдельное хранилище), `logs/`, `backups/`;
  - `pilot.env` (chmod 600) — ОТДЕЛЬНЫЕ pilot-секреты (новый JWT/Fernet,
    ≠ governed), `MODULCONTROL_ENVIRONMENT=production`,
    `MODULCONTROL_SEED_DEMO_ON_START=false`, явный CORS-allowlist,
    **`MODULCONTROL_WRITE_LOCKDOWN=0`** — ЯВНЫЙ задокументированный opt-out
    только для pilot (governed env не изменялся).
- Запуск штатным `scripts/start_pilot.sh start|restart|stop` (fail-fast гейты
  P1.6-3 прошли: production secrets, seed=false, CORS не `*`, не debug).
- **Воркеры ВКЛЮЧЕНЫ**: `python -m app.workers.runner` (jobs + outbox +
  scheduler), flock-гард; /health: WORKER=OK, SCHEDULER=OK.

## Организации и роли
- 3 организации: PILOT-ORG-A / PILOT-ORG-B / PILOT-ORG-C
  (регистрация через штатный POST /auth/register; email-домен —
  `pilottest.example.org`: `.test` отклоняется email-validator по RFC).
- 4 пользователя: 3 × OWNER (по одному на org) + VIEWER в org B
  (создан штатным POST /admin/users с role_id из GET /roles).

## Верификация
1. **Записи разрешены**: POST /leads → 200 в каждой организации (4 лида).
2. **Tenant isolation**: GET /leads под org A видит только лиды org A
   ('Probe A2', 'Pilot Lead OrgA'), org B — только свои; пересечений нет.
3. **RBAC**: VIEWER org B — GET /leads 200, POST /leads → 403 FORBIDDEN.
4. **Persistence после restart**: `start_pilot.sh restart` (stop→start, новые
   pid backend=17903/worker=17906) → все 3 организации и все лиды на месте
   (PERSISTENCE_AFTER_RESTART: True).
5. **Health gate**: HEALTHY после 10-18s на оба старта.

## Датасет
- pilot.db: organizations=3, users=4, leads=4 (+ системные справочники ролей/прав).
- Dataset остаётся на PolarFS как отдельный pilot dataset
  (`/tmp/my-project/w17-pilot-runtime/`), не смешан с governed.

## Ограничения (честно)
- Pilot-контур живёт в сессии песочницы: процессы backend/worker переживают
  смену tool-call'ов и рестарты, но sandbox reset уничтожит rootfs-процессы;
  dataset/env на PolarFS переживает reset — восстановление = повторный
  `start_pilot.sh start` с тем же pilot.env.
- Pilot email-домен синтетический (SMTP не подключён — по design для §6).
