# MODULCONTROL — RUNTIME RESTORE REPORT (W15 → pilot contour)

Дата: 2026-11-12. Сессия W16-PILOT-READINESS.

## 1. Источник

- Архив: `/home/sync/MODULCONTROL_FULL_20261110_w15.tar.gz`, 602 774 139 байт.
- Проверки ДО восстановления: SHA256 потока и локальной копии =
  `5b53f422d3091cb266e6cd25b510c1622855a535d92bc1222d2dabac8d07010e`
  (== манифесту архива); `gzip -t` = OK; свободное место проверено (сначала 4.6G,
  локальная копия 602M удалена после извлечения; на момент копии требовалось ~1.0G).
- Расположение данных в архиве (подтверждено листингом):
  - БД: `my-project/mini-services/modulcontrol-backend/data/modulcontrol.db`
    (410 554 368 байт, mtime 2026-11-09 11:14; WAL/SHM в архиве отсутствуют — чекпоинт чистый);
  - Storage: `my-project/mini-services/modulcontrol-backend/data/storage/`
    (232 файла, layout `org-{org_id}/doc-{doc_id}/v{N}-{filename}`).
- Исходный архив НЕ изменялся (чтение через поток; локальная копия — отдельный файл).

## 2. Процедура (первичное восстановление — только в отдельную копию)

1. Извлечение в изолированную область: `/home/z/pilot-restore/w15/` (tar -xzf, RC=0, 394M).
2. Копия в runtime-контур worktree:
   `mini-services/modulcontrol-backend/data-pilot/modulcontrol.db` + `data-pilot/storage/`.
   Рабочие пути (DATABASE_URL боевого backend, его data/) не затрагивались.
3. Миграция КОПИИ: `DATABASE_URL=…data-pilot/modulcontrol.db alembic upgrade head`
   → j2k3l4m5n6o7 → k3l4m5n6o7p8 → k4m5n6o7p8q9 → **l4m5n6o7p8q0** (RC=0).
   Обоснование: boot-путь init_db() (create_all+run_migrations) не добавляет колонку
   `organizations.parent_org_id` (W16 Module A) на уже существующей таблице organizations —
   без alembic-апгрейда SELECT по модели organizations упал бы «no such column».
   Манифест bundle-07 прямо предписывает: «БД из W15-архива + миграция l4m5n6o7p8q0».

## 3. Верификация БД (после миграции, mode=ro)

| Проверка | Результат |
|---|---|
| PRAGMA integrity_check | ok |
| PRAGMA foreign_key_check | 0 нарушений |
| alembic_version | l4m5n6o7p8q0 |
| organizations.parent_org_id | присутствует |
| Новые таблицы W15-D/W16-A | project_health_findings, invoices, industry_profiles, document_types — созданы |
| Таблицы W16-B/C (crypto_domains, retention_policies и др.) | создаются create_all при старте backend (модели в коде; для SQLite штатный путь) |
| organizations | 8 |
| users | 16 (все ACTIVE) |
| projects | 1397 (SMOKE-контур 1374, демо 21, «Ассоциация Байкальская Виза» 2, +1 пилотный смоук) |
| documents / document_versions | 227 / 227 |
| purchase_orders / deliveries | 1105 / 1052 |
| quotes / contracts / leads | 658 / 80 / 97 |
| stock_items / stock_movements | 6 / 0 (движения появятся в ходе пилота) |

Пустая БД и synthetic seed НЕ использовались — это реальный снимок W15.

## 4. Верификация DB ↔ storage

- Полная сверка 227 версий: **221/221 ORIGINAL** — файл существует, размер и SHA256
  совпадают с БД, путь содержит `org-{organization_id}` (tenant-привязка корректна).
- 6 версий `provenance=SYNTHETIC_DEMO` (seed/RFQ, seed/CONTRACT, seed/DELIVERY, seed/PROJECT×2;
  демо-организация): sha256 в БД ≠ текущему файлу (генератор сидов пере-создаёт PDF),
  путь `seed/*` без org-префикса — штатная компоновка сидов; скачивание запрещено backend
  (409 DOCUMENT_FILE_CORRUPTED), в UI помечены бейджами. Реальных документов среди них нет.
- Orphans: 5 файлов (`v1-SMOKE-20261007/09-*`) из org-контуров, документов которых нет
  в БД (исторические smoke-контуры) — остатки, не потеря данных.
- Пустых файлов (0 байт): 0. Placeholder-подмены реальных документов: НЕТ.

## 5. Tenant/org-привязки

- 8 организаций: «ООО «МодульИнжиниринг» (демо)», «ООО Ассоциация Байкальская Виза»
  (реальная, 2 проекта / 1 документ), «SMOKE Контур MODULCONTROL» (1374 проекта / 216
  документов), 5× «P17-… Чужая организация» (0/0 — тесты изоляции).
- Данные реальной организации в ходе пилотных проверок не изменялись
  (смоук-сценарий выполнялся в демо-организации; изоляционный пользователь получил
  собственную новую организацию).

## 6. Подъём runtime (изолированные порты)

- Backend :3110 (bootstrap.sh; env: DATABASE_URL→data-pilot, STORAGE_DIR→data-pilot/storage,
  WRITE_LOCKDOWN=0, KIT_AUTO=0, SEED_DEMO=false, LIVE_MODE снят).
  /health 200; health-детали: RECOVERY_KIT=KIT_DISABLED (штатно), write_lockdown=OFF;
  PRAGMA живой БД: journal_mode=wal, busy_timeout=5000.
- Frontend :3100 (next dev, MC_BACKEND_URL=:3110, MC_BACKEND_AUTOSTART=0).
- UI-обход (agent-browser): лендинг → логин admin@modulcontrol.ru → дашборд с данными
  W15 → Проекты/Документы/Закупки/Поставки/Финансы/Контроль/Исполнение/Центр внимания →
  Настройки → вкладки «Холдинг» (структура + эффективные настройки root→org) и «Отрасль»
  (профили + справочник типов документов) — рендер корректный; консоль/ошибки страницы —
  0; мобильная ширина 390px — рендер адаптивный (минорный горизонтальный скролл —
  косметика). Скриншоты: /home/z/pilot-restore/ui-shots/ (01–15).

## 7. Живой сценарий (пилотная линия на восстановленной БД)

Клиент → Лид → RFQ → КП+версия (total 906 250) → margin-check OK (порог 18%) →
согласование (Approval Engine) → APPROVED → send → WON → договор+проект (from-quote,
create_project) → спецификация+v1 → утверждение → заявка PR-00001 (planned_price) →
place-order (price_source=request_planned_price, PO total 725 000) → CONFIRMED →
поставка → RECEIVE (авто-приход: в демо-орг уже есть «Центральный склад», движение IN
qty=5 создано в точке приёмки) → INSPECTION → ACCEPTED → явный stock-in на новый склад →
movements_created=0 (prior-проверка: дубль исключён — контракт идемпотентности) →
**складской остаток = 5** ✓. Финансовые данные проекта (costs API) — OK.

Транскрипт: /home/z/pilot-restore/runtime-api-smoke-20261112.log (49/50 PASS; единственный
FAIL — завышенное ожидание скрипта на «movements_created≥1» у явного stock-in после
авто-прихода; поведение системы корректно).

## 8. Воспроизведение восстановления (runbook)

```bash
# 1) БД+storage из W15-архива в отдельную копию
tar -xzf /home/sync/MODULCONTROL_FULL_20261110_w15.tar.gz \
  -C <restore-dir> --strip-components=1 \
  my-project/mini-services/modulcontrol-backend/data
# 2) Копия в runtime-контур (НЕ в боевые пути)
cp -r <restore-dir>/mini-services/modulcontrol-backend/data/{modulcontrol.db,storage} \
  <worktree>/mini-services/modulcontrol-backend/data-pilot/
# 3) Миграция копии до head (обязательно)
cd <worktree>/mini-services/modulcontrol-backend
DATABASE_URL=sqlite+aiosqlite:///$PWD/data-pilot/modulcontrol.db \
  /home/z/.venv/bin/python3 -m alembic upgrade head
# 4) Запуск изолированного контура (:3110/:3100)
DATABASE_URL=sqlite+aiosqlite:///$PWD/data-pilot/modulcontrol.db \
STORAGE_DIR=$PWD/data-pilot/storage \
MODULCONTROL_WRITE_LOCKDOWN=0 MC_KIT_AUTO_ENABLED=0 \
MODULCONTROL_SEED_DEMO_ON_START=false \
bash bootstrap.sh --host 127.0.0.1 --port 3110
# frontend (из корня worktree):
MC_BACKEND_URL=http://127.0.0.1:3110 MC_BACKEND_AUTOSTART=0 \
  ./node_modules/.bin/next dev -p 3100
```
