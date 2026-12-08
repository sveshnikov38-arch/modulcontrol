# STAGING RUNTIME TEST — продукт `74fa48c` на мигрированной копии D25 (2026-10-28)

## Условия запуска (доказано /proc/<pid>/environ → staging-env-proof.txt)

```
DATABASE_URL=sqlite+aiosqlite:////home/z/my-project/.rollout-staging/db/modulcontrol.db  (мигрированная копия, НЕ каноническая D25)
MC_STORAGE_DIR=/home/z/my-project/.rollout-staging/storage     (изолированная копия 232 файлов)
MC_BACKUP_OFFSITE_DIR=/home/z/my-project/.rollout-staging/offsite
MODULCONTROL_WRITE_LOCKDOWN=1
MODULCONTROL_LIVE_MODE=0
MC_KIT_AUTO_ENABLED=0
порт 3122 (3120/3121 — первые прогоны), uvicorn --no-proxy-headers
production workers: НЕ запущены (policy lockdown)
```

Код: рабочий каталог = git HEAD `32b32ce`; продуктовое дерево идентично `74fa48c`
(`git diff 74fa48c..32b32ce -- app/ alembic/ tests/ scripts/ src/` — пусто; см. code-head.txt).

## Результаты

| Проверка | Результат |
|---|---|
| Startup schema-проверка lockdown (read-only) | **PASSED** — `write_lockdown_startup mode=ACTIVE, policy: без create_all/миграций/sync_rbac/seed/worker` (при несовместимости был бы SchemaIncompatible → exit≠0) |
| GET /health | **HTTP 200**; `write_lockdown=ACTIVE`; компоненты: DATABASE=OK, OUTBOX=OK (pending 0, DL 0), STORAGE=OK, RECOVERY_KIT=OK, AI_PROVIDER=OK; WORKER/SCHEDULER=CRITICAL (фон в lockdown не стартует — штатно; heartbeat stale 226 990 c — от скопированной БД, ожидаемо) |
| GET /live, /ready | 200 / 200 |
| GET /api/v1/projects без токена | **401** fail-closed (маршрут и tenant-guard живы; мутаций не отправлялось) |
| GET /openapi.json | 404 — docs отключены в прод-конфигурации (не признак несовместимости) |
| Записи в каноническую D25 | НЕТ (env изолирован; канон перепроверен SHA после тестов — db62b818…, mtime 27.10 11:31) |
| Процессы | старт/остановка внутри одного tool-call (reaper песочницы снимает фоновые процессы на границе вызовов — свойство среды, учтено); порты освобождены, память возвращена (доступно 1.0 ГиБ) |

## Вывод

`STAGING_RUNTIME_TEST = PASS`: обновлённый backend продуктовой ревизии совместим с мигрированной
копией реальных данных D25 (`d1e2f3a4b5c6`) и корректно работает в режиме блокировки записей
без workers и без обращений к каноническому контуру.

HTTP 200 сам по себе не считался достаточным: совместимость доказана комбинацией
(a) прохождения строгой schema-проверки стартера, (b) отсутствия SchemaIncompatible,
(c) health-компонент, (d) 401 fail-closed, (e) доказанной изоляции env.
