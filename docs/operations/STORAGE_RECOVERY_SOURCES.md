# STORAGE RECOVERY SOURCES — MODULCONTROL (проверенная цепочка восстановления)
**Дата верификации:** 2026-11-14 · Все проверки выполнены read-only; восстановление не запускалось, рабочие данные не менялись.

## 1. Канонические источники (категория A)

| # | Объект | Размер | SHA256 (проверен 14.11) | Manifest | Что восстанавливает |
|---|---|---|---|---|---|
| 1 | `/home/sync/w16-work/bundle-08-full-project.bundle` | 756,598,102 | `a8ba060d7c97e5e13c995cf615d0f070ba1d1d2221efc071e92f27a055620d8c` ✓ | SHA256SUMS.txt, w16pilot.manifest | **Git-история всех веток** (36 refs: main @ 8b26ae8, integration/w16-pilot-candidate @ 845762f, w16-acceptance-final @ ff7d48d, w16-acceptance-fix, w5-*, bundle-c14/*, witness/*, bundle07/*) |
| 2 | `/home/sync/w16-work/bundle-07-acceptance-final.bundle` | 378,740,530 | `6a46b4e5f35288244575bb095ff9dd5a1a60960784e1fd69d342ad54a4610cd3` ✓ | bundle-07…manifest.txt | Линия приёмки W16 (ff7d48d) + все legacy refs (22 refs). Защищён спецификацией W16 |
| 3 | `/home/sync/MODULCONTROL_FULL_20261110_w15.tar.gz` | 602,774,139 | `5b53f422d3091cb266e6cd25b510c1622855a535d92bc1222d2dabac8d07010e` ✓ (совпал с ожидаемым из спецификации W15) | MODULCONTROL_FULL_20261110_w15.tar.gz.manifest.txt | Код W15 (git c3c2160) + **БД-снапшот** `data/modulcontrol.db` + `data-w12/modulcontrol-w12.db` + **storage `upload/`** (127 членов) + docs/tests |
| 4 | `/home/sync/public-store/MODULCONTROL_FULL_PROJECT_20261112_w16pilot.tar` | 4,154,603,520 | `b3a37a80f16b811c4c7caa7d9f2aaf83cbd76ece46993a9a9ed68238e13be74e` ✓ | MODULCONTROL_FULL_PROJECT_20261112_w16pilot.tar.manifest.txt | **Самодостаточный полный пакет (12.11):** my-project (main @ 8b26ae8, без .git/node_modules/.next) + candidate/ (pilot @ 845762f с **data-pilot: БД 401MB + storage + 2 автокопии**) + bundle-08 + копия w15-архива + data-w12 + download + log-archive. 3393 членов |
| 5 | `/home/sync/modulcontrol-db-w15-migrated-20261110T0649Z.db` | 410,595,328 | `517948eb0de8a8173a2c9bb8d91c64fecbefe633d058d3c881739e3cc100e61e` (зафиксирован впервые 14.11) | нет (SHA внесён в SHA256SUMS-приёмку обзора) | Актуальный БД-снапшот W15 (мигрированный; 150 таблиц) |
| 6 | `/home/sync/README-RESTORE.txt` + `/home/sync/SHA256SUMS.txt` + manifests | ~12 KB | — | — | Инструкции восстановления и контрольные суммы |

## 2. Результаты верификации (2026-11-14)

| Проверка | Объект | Команда/метод | Результат |
|---|---|---|---|
| SHA256 | bundle-07 (w16-work) | sha256sum | ✓ 6a46b4e5… = manifest |
| SHA256 | bundle-07 (public-store копия) | sha256sum | ✓ идентичен w16-work (побайтный дубликат) |
| SHA256 | bundle-08 | sha256sum | ✓ a8ba060d… = SHA256SUMS.txt |
| SHA256 | w15-архив | sha256sum | ✓ 5b53f422… = manifest = ожидаемый из спецификации |
| SHA256 | w16pilot.tar | sha256sum | ✓ b3a37a80… = manifest |
| Git | bundle-07 | `git bundle verify` | rc=0, **«The bundle records a complete history»** |
| Git | bundle-08 | `git bundle verify` + `list-heads` | rc=0, complete history, 36 refs, ключевые refs подтверждены |
| Tar | w15-архив | `tar -tzf` (полный листинг) | rc=0, 3119 членов, без ошибок; DB-члены и `upload/` (127 файлов) присутствуют |
| Tar | w16pilot.tar | `tar -tf` (полный листинг) | rc=0, 3393 членов; data-pilot 481 членов; bundle-08 и w15-архив присутствуют как члены |
| SQLite | db-w15-migrated | `PRAGMA integrity_check` (read-only) | **ok**, FK-нарушений 0, 150 таблиц |
| SQLite | db-recovery2 (09.11) | `PRAGMA integrity_check` | ok, FK 0, 148 таблиц (B) |
| SQLite | db-post-reset (09.11) | `PRAGMA integrity_check` | ok, FK 0, 138 таблиц (B) |
| SQLite | db-pre-w13 (07.11) | `PRAGMA integrity_check` | ok, FK 0, 138 таблиц (B) |
| gzip | **w16pilot.tar.gz** | `gzip -t` | **ОШИБКА: unexpected end of file** — файл обрезан (листается только 1008 членов из 3393). Для восстановления НЕ использовать |

## 3. Карта «что чем восстанавливается»

| Компонент | Первичный источник | Резервные источники |
|---|---|---|
| Git-история (все ветки) | bundle-08 | bundle-07 (линия приёмки), .git в w15-архиве (до c3c2160) |
| Код рабочего дерева main @ 8b26ae8 | w16pilot.tar (my-project/) | bundle-08 → checkout main; w15-архив (более ранний c3c2160) |
| Код пилота integration/w16-pilot-candidate @ 845762f | w16pilot.tar (candidate/) | bundle-08 → checkout integration/w16-pilot-candidate |
| БД пилота (восстановленная изолированная среда) | w16pilot.tar → candidate/…/data-pilot/ | db-w15-migrated + alembic upgrade head |
| БД W15 | db-w15-migrated | w15-архив → data/modulcontrol.db (+ миграции) |
| Storage (upload/, 127 файлов) | w15-архив → upload/ | w16pilot.tar (в составе) |
| data-w12 (БД + storage, 228 tracked файлов) | moved-from-root/data-w12 (ossfs) | my-project/…/data-w12 (rootfs, побайтный двойник); git restore (tracked); w15-архив |
| offsite-backups (2 БД 22.10) | moved-from-root/offsite-backups | my-project/offsite-backups (двойник); git restore (tracked) |
| download/ + log-archive/ | moved-from-root/ | my-project/ (двойники); git restore (tracked) |
| Исторические БД (07–09.11) | modulcontrol-db-*.db (4 шт.) | — (уникальные снапшоты; integrity ok) |

**Вывод о полноте:** комбинация «bundle-08 + w15-архив» покрывает git + код + БД + storage; w16pilot.tar покрывает всё перечисленное одним файлом (включая БД+storage пилота) и является единственным полным SINGLE-файлом восстановления. Потеря w16pilot.tar некритична при сохранности bundle-08 + w15-архива + db-w15-migrated, но SINGLE-источник лучше не терять.

## 4. Дубликаты канонических объектов (категория C, побайтно проверены)

| Объект | Копия 1 | Копия 2 | SHA256 |
|---|---|---|---|
| bundle-07 | w16-work (A) | public-store (C) | 6a46b4e5… ✓ |
| w15-архив | /home/sync (A) | член w16pilot.tar | 5b53f422… ✓ |
| bundle-08 | w16-work (A) | член w16pilot.tar | a8ba060d… ✓ |
| b13d4fb-архив | public/downloads (rootfs) | public-store + moved-from-root | 1f8873b6… ✓ (3 копии) |
| offsite-backups | my-project (rootfs) | moved-from-root (ossfs) | 261e7b95… / fc1682b1… ✓ (diff чист) |
| data-w12 | my-project/…/data-w12 | moved-from-root/data-w12 | 9b467d0b… ✓ (diff чист) |
| download | my-project/download | moved-from-root/download | diff чист, размеры 53,670,216 ✓ |
| log-archive | my-project/log-archive | moved-from-root/log-archive | diff чист, размеры 12,998,074 ✓ |

## 5. Ограничения и предупреждения

1. **`MODULCONTROL_FULL_PROJECT_20261112_w16pilot.tar.gz` повреждён (обрезан).** Полный `.tar` цел и проверен. Восстанавливаться должен только из `.tar`.
2. Git bundle не содержит БД/storage/runtime-конфигурации — не использовать как единственный источник.
3. `node_modules`, `.next` не входят ни в один архив (по проектным исключениям) — восстанавливаются `bun install` / dev-сборкой.
4. Восстановление не выполнялось (по условию задачи). Команды для будущей проверки приведены в STORAGE_RETENTION_POLICY.md §4.
