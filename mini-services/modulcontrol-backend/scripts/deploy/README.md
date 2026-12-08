# scripts/deploy — прод-подобный запуск (R-14-046, R-03-075)

ЧЕСТНО: файлы — артефакты (в песочнице нет Docker-демона, запуск не выполнялся).
Валидация YAML/команд — статическая; фактический запуск — на хосте с Docker.

## Запуск

```bash
# SQLite-топология (пилот, один инстанс — flock-гард воркера):
docker compose -f scripts/deploy/docker-compose.yml up -d

# Прод-подобная с PostgreSQL (statement_timeout выставлен в command):
docker compose -f scripts/deploy/docker-compose.yml --profile postgres up -d
```

## Состав (ТЗ 14.55, R-03-068)

| сервис   | роль                                    | примечание                                   |
|----------|------------------------------------------|----------------------------------------------|
| api      | uvicorn app.main:app :3010              | healthcheck /ready                           |
| worker   | `python -m app.workers.runner`          | jobs + outbox + scheduler; flock single-guard |
| postgres | опционально (profile `postgres`)        | statement_timeout=15s (ТЗ 14.48)             |

Очередь задач — таблица `jobs` в БД (external Redis не требуется, ТЗ 3.15-3.18).
Секреты — через `.env`/secret store, НЕ в репозитории (ТЗ 13.x).

## Проверки после старта

```bash
curl -fsS localhost:3010/live   # liveness
curl -fsS localhost:3010/ready  # readiness
curl -fsS localhost:3010/health # deep health (DB/QUEUE/STORAGE/AI/OCR/BACKUP…)
```

Дальнейшее: environments, миграции (expand/contract), rollback, canary —
`docs/dev/DEPLOYMENT.md`; эксплуатационная модель — `docs/dev/OPERATIONS_MODEL.md`.
