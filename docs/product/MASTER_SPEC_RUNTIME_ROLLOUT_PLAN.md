# ROLLOUT PLAN — MODULCONTROL runtime a3d0a93 → 74fa48c (ПОДГОТОВЛЕН, НЕ ВЫПОЛНЯЕТСЯ)

> **Требуется отдельное решение владельца.** Миграции на live-БД D25 и переключение runtime
> в рамках настоящего плана НЕ выполнялись и не могут выполняться без явного разрешения.
> Доказательная база: `/home/sync/modulcontrol-rollout-prep-20261028T<TS>/` (миграционная
> репетиция на байт-точной копии D25 + staging-старт нового кода в lockdown).

## 0. Результаты подготовки (entry evidence)

| Проверка | Результат |
|---|---|
| Миграционная репетиция на изолированной копии D25 | 6 миграций `d6e7f8a9b0c1 → … → d1e2f3a4b5c6` применены штатно, integrity ok, fk=0 |
| Финансовый канон до/после | 7/7 инвариантов идентичны (PO-2025-0192: 753 340 / 763 340 / 6 позиций; ACTUAL 52 000 + 30 000; Cost COMMITTED 753 340; АКТ-2025-0044 502 250 v1 + ACTUAL-выручка 502 250) |
| Счётчики строк всех таблиц до/после | идентичны (0 удалений/перезаписей); 4 НОВЫЕ пустые таблицы (notification_deliveries, ai_evaluation_runs, knowledge_revisions, knowledge_usage_log) |
| Документные ссылки / storage | 227 версий, 221 реальный файл — все на месте, 0 SHA-расхождений |
| Staging-старт нового кода на мигрированной копии | health 200, `write_lockdown=ACTIVE`, DATABASE OK, worker/scheduler не запущены, защищённый роут 401 fail-closed, env полностью изолирован |
| Известные особенности | `users.mfa_enabled` INTEGER↔BOOLEAN affinity (унаследовано от create_all-эры D25; from-zero alembic — чисто; данные совместимы; lockdown-проверку не блокирует); `/openapi.json` в прод-конфигурации отключён (404) |

## 1. Условия допуска (все обязательны)

1. Владелец явно разрешил переключение (фиксация в worklog: дата, решение, окно).
2. `PRODUCT_CODE_HEAD` = `74fa48c` (или новее только документация; продуктовый diff пуст).
3. Контрольная точка rollout-prep верифицирована (MANIFEST + restore drill PASS).
4. Свободная память ≥ 600 МБ available; Chrome/browser-процессы и лишние Next-серверы остановлены (правила после OOM 28.10).
5. Нет незавершённых обслуживающих операций (kit/backup/reindex).

## 2. Предварительное резервное копирование (до любых действий)

1. SQLite Backup API: `scripts/backup_db.sh` → целевой backup + durable offsite-копия (`/home/sync/modulcontrol-offsite/`).
2. Фиксация SHA-256 и размера БД (ожидается `db62b818…`, 393 900 032 B) и storage (232 файла).
3. `git bundle --all` текущего состояния в новый каталог `/home/sync/` (drill + MANIFEST).
4. Отметить позицию kit-состояния (durable state) — без изменений в этой фазе.

## 3. Подтверждение согласованности БД и storage (pre-flight)

- `PRAGMA integrity_check` = ok; `foreign_key_check` = 0.
- Канон-проверка 7/7 (значения §0) — read-only, на live-БД только SELECT (mode=ro).
- Storage: 232/232 файлов, 0 SHA-расхождений (reconciliation-скрипт), сироты == документированные.
- alembic_version live-БД == `d6e7f8a9b0c1`.

**Стоп-критерий:** любое расхождение канона/SHA/storage → переключение отменяется до разбирательства (без авто-выравнивания сумм).

## 4. Порядок применения миграций (на live-БД — только в согласованное окно)

1. Убедиться, что писателей нет: live backend остановлен (шаг 5) ИЛИ работает в lockdown (запись невозможна).
2. Штатный путь: `DATABASE_URL=<live> alembic upgrade head` (та же цепочка, что прошла репетицию: 6 миграций) — ожидаемый итог `d1e2f3a4b5c6`.
   - Альтернатива (эквивалент по приёмке): boot-путь нового кода применяет миграции при старте вне lockdown — НЕ использовать, предпочтителен явный alembic (контролируемость и лог).
3. Post-check: integrity ok, fk=0, alembic_version=d1e2f3a4b5c6, канон 7/7, счётчики строк не изменились (кроме 4 новых таблиц = 0 строк), storage не затронут.

## 5. Окно переключения (единственная остановка)

1. Объявить окно обслуживания; зафиксировать время начала.
2. Остановить старый backend (PID 4491) штатно (SIGTERM, дождаться выхода; убедиться :3010 свободен).
   - Live frontend :3000 НЕ трогать — он проксирует /api/mc/** и покажет недоступность backend на минуты окна.
3. Немедленно запустить новый backend в lockdown (шаг 6) — целевое время простоя ≤ 5 минут.

## 6. Запуск нового backend в lockdown

```
cwd = mini-services/modulcontrol-backend
env: MODULCONTROL_WRITE_LOCKDOWN=1
     MODULCONTROL_LIVE_MODE=0
     MC_KIT_AUTO_ENABLED=0
     MC_TRUSTED_PROXY_HOPS=1        # за Caddy (W9)
     DATABASE_URL=<канонический live>
launch: bootstrap.sh (штатный путь supervisor-цепочки)
```

- Lockdown-lifespan выполнит read-only schema-проверку: alembic_version == HEAD миграций кода (`d1e2f3a4b5c6`), core-таблицы на месте. Несовпадение → fail-closed exit≠0 (БД не модифицируется) → см. §10.

## 7. Проверка health и schema head

- `GET /health` (через :81/?XTransformPort=3010 и локально): HTTP 200, `write_lockdown=ACTIVE`, `DATABASE=OK`, `OUTBOX=OK`, `STORAGE=OK`; WORKER/SCHEDULER CRITICAL — штатно (фон в lockdown не запускается).
- `alembic_version` БД == `d1e2f3a4b5c6`; лог стартера содержит `write_lockdown_startup mode=ACTIVE`.
- `/live`, `/ready` → 200; защищённый GET без токена → 401 (fail-closed жив).

## 8. Read-only проверки и связь frontend

- Read-only SELECT-канон 7/7 на live-БД; storage reconciliation без изменений.
- Frontend :3000 → `/api/mc/health` отвечает из нового backend (прокси-цепочка работает).
- Авторизованный read-only сценарий владельца (просмотр проектов/финансов) — по возможности.
- Память: RSS нового uvicorn ≈ 130–170 МБ; контроль `free -h` после старта и через 10 минут.

## 9. Контроль памяти (правила после OOM 28.10)

- Не запускать одновременно: Chrome/browser automation, изолированный контур :3100/:3110, второй frontend.
- В окне переключения разрешены: live frontend, новый backend, контрольные curl-проверки.
- При available < 300 МБ — остановить изолированный контур до продолжения.

## 10. Условия немедленной остановки (abort)

- `write_lockdown_startup` завершился SchemaIncompatible (схема/версия не совпали).
- Канон 7/7 нарушился после миграции (расхождение сумм без объяснимой причины).
- integrity_check ≠ ok или fk_violations > 0.
- RSS backend растёт без стабилизации / доступная память < 150 МБ.
- Любая ошибка записи в БД при read-only проверках.

## 11. Rollback-план

1. Остановить новый backend.
2. Восстановить БД из pre-переключательного backup (шаг 2) в канонический путь; SHA должен совпасть с зафиксированным до миграции (db62b818…, если миграция не применялась, или зафиксированный post-миграционный SHA — если применялась, но откат именно кода).
3. Перезапустить СТАРЫЙ код из bundle ревизии `a3d0a93` (checkpoint R2: `/home/sync/modulcontrol-r2-rollout-20261027T110900Z/`) через bootstrap.sh с теми же lockdown-env.
4. Post-verify: /health ACTIVE, канон 7/7, :3010 отвечает.
5. Зафиксировать инцидент в worklog; повторное переключение — только после анализа причины.

## 12. Критерии, при которых переключение НЕЛЬЗЯ продолжать

- Не выполнен любой пункт §1 (в т.ч. нет явного решения владельца).
- Репетиция миграции не воспроизводится на текущей копии (SHA источника ≠ db62b818…).
- Storage не согласован (расхождения SHA/сироты сверх документированных).
- Недостаток памяти без возможности освободить.
- Любое расхождение канона без внятного объяснения — автокоррекция сумм запрещена.

## 13. После переключения (отдельные решения владельца, НЕ в этом окне)

- Снятие lockdown (`MODULCONTROL_WRITE_LOCKDOWN=0`) и включение `LIVE_MODE=1`/`KIT_AUTO=1`.
- Активация worker/scheduler, inbox-секрет `MC_INBOX_WEBHOOK_SECRET`, LLM-провайдер `MC_AI_*` (опционально).
- Наблюдение 24–48 ч (outbox pending/dead_letters, storage monitor, аудиты).
