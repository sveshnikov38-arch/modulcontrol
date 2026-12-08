# W16 DATABASE RECOVERY REPORT

Дата: 2026-11-16 (UTC). Сессия W16-RUNTIME-RECOVERY & CANONICAL-LINE-LOCK.
Правило сессии: миграции и изменения схемы — ТОЛЬКО на отдельных recovery-копиях;
исходные/governed БД не изменялись; оригинальные архивы/манифесты не перезаписывались.

## 1. Источники (проверены SHA256 в этой сессии)

| Источник | Путь | Размер (B) | SHA256 | Статус |
|---|---|---|---|---|
| w16pilot tar (полный архив 2026-11-12) | `/home/sync/public-store/MODULCONTROL_FULL_PROJECT_20261112_w16pilot.tar` | 4 154 603 520 | `b3a37a80f16b811c4c7caa7d9f2aaf83cbd76ece46993a9a9ed68238e13be74e` | VERIFIED == manifest |
| W15-архив (2026-11-10) | `/home/sync/MODULCONTROL_FULL_20261110_w15.tar.gz` | 602 774 139 | `5b53f422d3091cb266e6cd25b510c1622855a535d92bc1222d2dabac8d07010e` | VERIFIED == manifest (листинг: 3119 членов) |

## 2. Кандидаты БД из data-pilot (w16pilot tar, извлечены в изолированную область)

| Кандидат | Размер (B) | SHA256 | integrity_check | foreign_key_check | alembic |
|---|---|---|---|---|---|
| `data-pilot/modulcontrol.db` (main, mtime 19:22) | 421 068 800 | `632160348d766f70e1465e637816e71c203760b86fb2544e99ab785aca65a325` | ok | 0 нарушений | `l4m5n6o7p8q0` (head) |
| `backups/full/…192036/database.db` | 421 068 800 | `dccabcb8f1fd2aa8bc4fb45bd274941e4dda0a5a31418104898bfbcfc5350b7e` | ok | 0 | `l4m5n6o7p8q0` |
| `backups/full/…192136/database.db` | 421 068 800 | `68e90eb9f19ca6bfd57ce5d0d340e161d502800ac569fb46d5eeeec622e542d4` | ok | 0 | `l4m5n6o7p8q0` |

- SHA256 обеих автокопий совпадают с их `manifest.json` (integrity: "ok").
- Entity-состав идентичен у всех трёх (см. §4). Выбран **main `modulcontrol.db`**
  (самый поздний, mtime 19:22 UTC 2026-11-12) — согласован с рядом storage.

## 3. Согласование с источником W15 (родословная)

W15-БД из архива (`my-project/.../data/modulcontrol.db`):
- 410 554 368 B, SHA256 `00fcf760d708338d41fc96b9cbdb3575ea37f16e6cb621b188640240a021b0fe`;
- integrity ok, FK 0, alembic `j2k3l4m5n6o7` (pre-head), `organizations.parent_org_id` отсутствует (ожидаемо);
- counts: orgs 8, users 16, projects 1397, documents 227, versions 227, PO 1105, deliveries 1052, quotes 658, contracts 80, leads 97, stock 6/0
  — **точно соответствует** runbook пилота (`docs/pilot/MODULCONTROL_RUNTIME_RESTORE_REPORT.md` §3).

Миграционная линия подтверждена: `j2k3l4m5n6o7 → k3l4m5n6o7p8 → k4m5n6o7p8q9 → l4m5n6o7p8q0` (выполнена на пилоте 2026-11-12 на КОПИИ; в этой сессии upgrade НЕ требовался — БД уже на head; никаких миграций не выполнялось).

## 4. Выбранная пара: БД + storage (counts на выбранной БД)

organizations 9, users 17 (все ACTIVE), projects 1398, documents 227, document_versions 227, purchase_orders 1106, deliveries 1053, quotes 660, contracts 82, leads 99, stock_items 7, stock_movements 1, invoices 0, industry_profiles 0, document_types 0; `organizations.parent_org_id` присутствует; alembic head `l4m5n6o7p8q0`; W16-B/C таблицы (crypto_domains, retention_policies) создаются create_all при старте (штатный путь пилота).

Дельта к W15 (+1 org/user/project/PO/delivery, +2 quotes/contracts, +1 stock) —
артефакты пилотного смоука 2026-11-12 (документированы в runbook §7). Исторические
данные W15 не изменены и не утеряны.

## 5. Инцидент live-WAL при переносе (честная фиксация)

При переносе `data-pilot` на PolarFS (`/tmp/my-project/w16-runtime-recovery/data-pilot/`)
одна из живых изолированных uvicorn-инстансов сессии оказалась ещё активна и писала WAL
(созданы `modulcontrol.db-shm/-wal`, автокопии 19:51–19:54). Перемещённая живая копия
(SHA256 `791bc596…`) сохранена как `modulcontrol.db.live-20261116T1951.bak` (+wal/shm .bak).
В runtime-контур восстановлена **pristine-копия** `632160348d…` (sha совпадает с исходником,
integrity ok, counts подтверждены повторно). Потеря данных: НЕТ (live-дельта = только
runtime-события аудита/бэкап-манифесты тестов сессии; бизнес-записей тесты не создавали).
Zombie-артефакты (0-байтный recreation + пустой backup 19:54:31) архивированы в
`zombie-artifacts-20261116T195431/` (не удалены).

## 6. Итоговое расположение (recovery, вне git/public)

- Рабочая БД runtime: `/tmp/my-project/w16-runtime-recovery/data-pilot/modulcontrol.db`
  (SHA256 `632160348d766f70e1465e637816e71c203760b86fb2544e99ab785aca65a325`);
- Pristine-источник: `/tmp/my-project/w16-runtime-recovery/restore-src/w16pilot/…`;
- Исходные архивы НЕ изменены (чтение из tar/ossfs, извлечение в новые каталоги).

## 7. Проверки (обязательные по §3 ТЗ)

- PRAGMA integrity_check: ok (3 кандидата + итоговая копия)
- PRAGMA foreign_key_check: 0 нарушений
- alembic revision: `l4m5n6o7p8q0` == head кода
- counts ключевых сущностей: подтверждены (§4)
- documents/versions/links: 227/227, связи проверены через storage-mapping (см. W16_STORAGE_RECOVERY_REPORT)
- tenant isolation: объекты чужой организации → 404, списки org-scoped (runtime-проверка)
- исторические финансовые/проектные данные: доступны (projects/PO/deliveries/quotes/contracts/leads считаются, W15-данные на месте)

## 8. Статусы

- Выбор и восстановление согласованной пары БД+storage: **VERIFIED**
- Миграционная линия: **VERIFIED** (head, upgrade не требовался)
- Целостность/FK: **VERIFIED**
- Потери данных: **НЕТ** (MISSING/CORRUPTED = 0)
- Задержанные операции (owner-approved, вне этой сессии): ротация секретов, W15-контур на rootfs
