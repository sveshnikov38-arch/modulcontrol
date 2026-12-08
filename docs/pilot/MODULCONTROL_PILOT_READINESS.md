# MODULCONTROL — PILOT READINESS (W16-PILOT-READINESS)

Дата: 2026-11-12. Исполнитель: сессия W16-PILOT-READINESS.
Задача: единая проверенная пилотная версия на основе принятой линии W16, устранение D-SI-500 в пилотной линии, восстановление изолированного runtime с данными W15, подтверждение готовности к ограниченному пилоту.

## 0. Итоговый статус

# **READY FOR RESTRICTED PILOT**

| Критерий | Статус | Обоснование |
|---|---|---|
| A. CODE READY | **READY** | Единая пилотная линия собрана; фикс D-SI-500 присутствует и верифицирован; регрессия проходит (см. §5) |
| B. RUNTIME READY | **READY** | Восстановленная БД W15 + storage + backend + frontend работают совместно в изолированном окружении (см. §4) |
| C. RECOVERY READY | **READY** | Резервные артефакты проверены и доступны владельцу для независимого сохранения (см. §6) |

Не объявляется production-ready: PostgreSQL-трек, внешние credentials, независимое
долговременное хранение и оставшиеся EXTERNAL_BLOCKED требуют отдельного закрытия
(docs/acceptance/MODULCONTROL_FINAL_BLOCKERS.md).

## 1. Фактическая версия исходного кода

- Исходная контрольная точка: ветка `w16-acceptance-final`, commit **`ff7d48dc828ca427a5347569266b2e14a8cc86f5`**.
- Локально в workspace после сброса среды #6 ветка/коммиты W16 отсутствовали
  (main = `a3e88f0`, линия W14-3; merge-base с ff7d48d **пуст** — истории несвязаны).
  Источник восстановления: bundle-07 (см. §6) — единственный
  полный источник (22 refs, полная история), `git bundle verify` = okay.
- Ancestry подтверждён: `034cfac` (W16 close-out), `ca2d331` (Module C), `c842860` (Module B),
  `7bf3acc` (Module A), `c3c2160` (W15 close-out) — все содержатся в `ff7d48d`.
- Пилотная ветка: **`integration/w16-pilot-candidate`** = `ff7d48d` (состояние приёмки,
  ровно без посторонних изменений) + пилотный commit (docs/worklog/.gitignore, §9).
- `main` не изменялся (коммит-состояние); в main-worktree обнаружены mode-изменения
  файлов (100644→100755) от восстановления среды — контент не менялся, вмешательства не было.
- Изолированный worktree: `/home/z/worktrees-pilot/candidate`.

### Отличия от main (tree-to-tree, истории несвязаны)

`git diff --stat main ff7d48d` (без tool-results): **322 файла, +50 445 / −1 085**.
Состав (по директориям): backend +88M/+69A (W15+W16: rules, warehouse, supply, integrations,
crypto/retention, industry/holding, D-SI-500 retry); UI src/components +16M/+6A (вкладки
Отрасль/Холдинг, палитра, таблицы); docs +40A/M (w14/w15/w16/acceptance/dev/adr);
diagnostics +11A (артефакты пост-restore диагностики); tests/artifacts 27M (скриншоты E2E);
удалены устаревшие архивы `public/downloads/MODULCONTROL_FULL_20261108_b13d4fb.tar.gz(+manifest)`.
Исторический мусор: tool-results/* (автокоммиты супервизора) присутствуют в принятой
линии ff7d48d — сохранены как есть, чтобы пилотная ветка была байт-в-байт состоянием
приёмки; удаление мусора потребовало бы нового коммита поверх принятого состояния.

## 2. D-SI-500 в пилотной линии (закрепление фикса)

Дефект: `POST /deliveries/{id}/stock-in → 500 INTERNAL_ERROR` при конкурентном доступе
(SQLite snapshot-upgrade race: BUSY_SNAPSHOT не покрывается busy_timeout).

Верификация в пилотной линии:
- `app/core/db.py:227` — `with_sqlite_locked_retry` (attempts=4, экспоненциальный backoff
  0.2/0.4/0.6, rollback при каждом повторе, нелок-ошибки пробрасываются немедленно).
- `app/api/v1/supply.py:714` — обвязка stock-in: операция `_do` идемпотентна по
  построению (per-item prior-проверка движения IN по delivery_id+equipment).
- Обе ветки соединений (`_sqlite_unicode_functions`, db.py:48-76): sync sqlite3.Connection
  и async aiosqlite — обе получают `PRAGMA journal_mode=WAL` + `PRAGMA busy_timeout=5000`.
- Транзакционность/rollback/повтор: fn выполняет чтения+записи+commit; при «database is
  locked» — session.rollback() и повтор с свежим снапшотом (снимает BUSY_SNAPSHOT).
- Регрессионный набор сохранён в линии: `tests/w16_dsi500_stock_in_retry.py` (14 проверок).
  Прогон на пилотной линии: **14/14 PASS, exit=0** (гонка индуцирована вживую, retry
  200@+1484ms, ровно 1 IN-движение, остаток корректен, идемпотентность подтверждена).
- История фикса: `179fcc1` (ветка w16-acceptance-fix) → cherry-pick `c2ad080` → `ff7d48d`.
  Перенос в пилотную линию НЕ потребовался (фикс уже в ff7d48d); дублирования кода нет.

## 3. Восстановление БД и storage (изолированно)

Источник: `/home/sync/MODULCONTROL_FULL_20261110_w15.tar.gz` (602 774 139 байт).
- SHA256 (поток + локальная копия): **`5b53f422d3091cb266e6cd25b510c1622855a535d92bc1222d2dabac8d07010e`**
  — совпадает с манифестом. `gzip -t`: OK. Исходный архив не изменялся.
- Расположение в архиве: `mini-services/modulcontrol-backend/data/modulcontrol.db`
  (410 554 368 байт, 2026-11-09) + `data/storage/` (232 файла, org-*/doc-*/vN-*).
- Первичное восстановление — в отдельную копию `/home/z/pilot-restore/w15/`; runtime-копия —
  `mini-services/modulcontrol-backend/data-pilot/` в worktree. Рабочий production-контур
  не затрагивался; пустая БД и synthetic seed не использовались.

Верификация восстановленной копии:
- SQLite `integrity_check` = ok; `foreign_key_check` = 0 нарушений.
- Alembic: снимок на `j2k3l4m5n6o7`; применён `alembic upgrade head` (RC=0):
  `k3l4m5n6o7p8` → `k4m5n6o7p8q9` (W15 block D) → `l4m5n6o7p8q0` (W16 Module A).
  ВАЖНО: boot-путь (create_all+run_migrations) НЕ добавляет `organizations.parent_org_id`
  на существующей таблице — на восстановленной БД `alembic upgrade head` ОБЯЗАТЕЛЕН
  (применён до старта backend).
- После миграции: `parent_org_id` ✓, industry_profiles/document_types ✓,
  project_health_findings/invoices ✓; integrity ok, FK 0.
- Объёмы: 8 организаций, 16 пользователей, 1397 проектов (SMOKE-контур 1374 + демо 21+смоук 1
  + реальная орг 2), 227 документов = 227 версий, 1105 заказов, 1052 поставки, 658 КП,
  80 договоров, 97 лидов.
- DB ↔ storage: **221/221 ORIGINAL-версий** — файл на диске, размер и SHA256 совпадают,
  org-привязка путей `org-{organization_id}/` корректна. Подмены реальных документов
  placeholder-ами НЕТ.
- Исключения охарактеризованы (не дефекты восстановления):
  - 6 версий `seed/*` с `provenance=SYNTHETIC_DEMO` (демо-организация «МодульИнжиниринг (демо)»):
    SHA256 в БД не совпадает с текущими файлами (генератор сидов пере-создаёт PDF),
    файлы лежат в общем `seed/`, а не org-пути. Скачивание таких файлов запрещено backend
    (409 DOCUMENT_FILE_CORRUPTED) — UI честно помечает бейджами.
  - 5 «осиротевших» SMOKE-файлов (org-контуры 07–09.10, документы отсутствуют в БД) —
    остатки исторических smoke-контуров, не ссылки из БД.
- Tenant-привязки: все 8 организаций на месте (демо, реальная «Ассоциация Байкальская Виза»,
  SMOKE-контур, 5×P17-outsider); данные реальной организации (2 проекта, 1 документ)
  не затронуты пилотными проверками.

## 4. Изолированный runtime

Конфигурация (не затрагивает основной preview :3000 и боевой backend :3010):
- Backend: `bootstrap.sh --host 127.0.0.1 --port 3110`,
  `DATABASE_URL=sqlite+aiosqlite:///…/data-pilot/modulcontrol.db`,
  `STORAGE_DIR=…/data-pilot/storage`, `MODULCONTROL_WRITE_LOCKDOWN=0`,
  `MC_KIT_AUTO_ENABLED=0`, `MODULCONTROL_SEED_DEMO_ON_START=false`,
  `MODULCONTROL_LIVE_MODE` снят (storage-guard защищает live-контуры).
  In-process worker стартует штатно (dev-контур «лёгкий старт») — только на изолированной БД;
  отдельные production worker-процессы, внешние сервисы и scheduler-обработчики не запускались.
- Frontend: `next dev -p 3100` из worktree, `MC_BACKEND_URL=http://127.0.0.1:3110`,
  `MC_BACKEND_AUTOSTART=0` (самоспавн боевого backend исключён).

Результаты (детали в MODULCONTROL_RUNTIME_RESTORE_REPORT.md):
- /health 200; PRAGMA живой БД: journal_mode=wal, busy_timeout=5000; write_lockdown=OFF.
- Авторизация: admin@modulcontrol.ru (демо-орг) — успешна; без токена → 401.
- Разделы на восстановленных данных: проекты (карточки), документы+provenance, склад,
  закупки, поставки, финансовые данные, Project Truth, «Холдинг», «Отрасль» — рендерятся,
  консоль браузера без ошибок, page errors отсутствуют.
- Tenant isolation: новая регистрация → собственная организация → 0 проектов/документов
  демо-орг; прямой GET чужого проекта → 404.
- Живой сценарий: клиент → лид → RFQ → КП (Margin Guard OK) → согласование → WON →
  договор+проект → спецификация v1 (утверждена) → заявка (planned_price) → place-order
  (price_source=request_planned_price, total=725 000) → поставка → приёмка → ACCEPTED →
  приход → **остаток на складе = 5** (авто-приход в точке приёмки; явный повторный
  stock-in → 0 движений — идемпотентность по построению). Итог смоука: **49/50 PASS**;
  единственный «FAIL» — несоответствие ожидания проверки (движения созданы авто-приходом
  РАНЬШЕ явного stock-in, дублей нет) — фактическое поведение корректно и соответствует
  документированному контракту идемпотентности.

## 5. Тестирование (реальные прогоны на пилотной линии)

Все наборы — изолированные контуры (`tests/run_isolated.py`: случайный порт, временная БД,
временный storage; постоянная БД не используется). Артефакты: `tests/artifacts/<stamp>-isolated/`.

| Набор | Результат | Exit | Артефакт |
|---|---|---|---|
| D-SI-500 `w16_dsi500_stock_in_retry` | **14/14 PASS** | 0 | 20261112-190204Z |
| W16 Block A `w16_block_a_industry_holding` | **42/42 PASS** | 0 | 20261112-190221Z |
| W16 Block B `w16_block_b_documents_integrations` | **28/28 PASS** | 0 | 20261112-190230Z |
| W16 Block C `w16_block_c_security` | **16/16 PASS** | 0 | 20261112-190241Z |
| Регрессия `master_spec_w5_documents_ocr` | PASS | 0 | 20261112-190252Z/01 |
| Регрессия `master_spec_w8_integrations` | PASS (252s) | 0 | 20261112-190252Z/02 |
| Регрессия `w14_block_e_integrations` | PASS | 0 | 20261112-190252Z/03 |
| Регрессия `e2e_p1_10_backup_restore` | PASS | 0 | 20261112-190252Z/04 |
| `w13_7_automated_e2e` прогон 1 | **54 checks, ALL 15 TRANSITIONS PASS** | 0 | 20261112-190842Z |
| `w13_7_automated_e2e` прогон 2 | **54 checks, ALL 15 TRANSITIONS PASS** | 0 | 20261112-190853Z |
| `w13_7_automated_e2e` прогон 3 | **54 checks, ALL 15 TRANSITIONS PASS** | 0 | 20261112-190904Z |
| `security_w12_def015_def023` | **9 PASS / 5 FAIL** (известный дрейф) | 1 | 20261112-190916Z |

- Три последовательных прогона полного W13-7 E2E на исправленной линии: **3/3 PASS**.
- `security_w12` drift: сигнатура **9/5** воспроизведена той же, что зафиксирована при
  приёмке (pre-existing на W15 c3c2160). Ожидания НЕ правились, исправление не выполнялось
  (по ограничению задачи) — зафиксирован как известный legacy drift.

## 6. Резервная копия для владельца (RECOVERY)

- `bundle-07-acceptance-final.bundle` (378 740 530 байт):
  - источник `/home/sync/w16-work/`: SHA256 **`6a46b4e5f35288244575bb095ff9dd5a1a60960784e1fd69d342ad54a4610cd3`**
    (совпадает с манифестом), `git bundle verify` = okay, 22 refs, полная история;
  - копия владельцу: `/home/z/my-project/public/downloads/bundle-07-acceptance-final.bundle`;
    SHA256 копии == источнику; `git bundle verify` копии = okay;
    HTTP: `GET /downloads/bundle-07-acceptance-final.bundle` → 200 OK,
    Content-Length 378 740 530, range-запросы работают (206);
  - манифест рядом: `public/downloads/bundle-07-acceptance-final.bundle.manifest.txt`.
- W15-архив не пересоздавался и не перезаписывался: `/home/sync/MODULCONTROL_FULL_20261110_w15.tar.gz`
  hash подтверждён в этой сессии (см. §3).
- `/home/sync` НЕ является независимым долговременным хранилищем (OSS-маунт той же
  инфраструктуры; среда неоднократно сбрасывалась — сбросы #5/#6). Владелец должен
  сохранить bundle-07 и W15-архив на внешнем носителе. Последняя задокументированная
  Recovery Drill приёмки: disposable clone из bundle-07 (2026-11-12, session 2 приёмки);
  в этой сессии восстановление БД+storage из W15-архива выполнено фактически (§3) —
  это и есть свежая успешная Recovery Drill уровня данных.

## 7. Реестр требований (сохранён без изменений)

`docs/w14/MODULCONTROL_MASTER_REQUIREMENTS_REGISTRY.csv`: **1105 уникальных Requirement ID**
= VERIFIED 737 + IMPLEMENTED 330 + EXTERNAL_BLOCKED 14 + NOT_APPLICABLE 22 + SUPERSEDED 2
+ PARTIAL 0. Переводов IMPLEMENTED→VERIFIED в этой сессии не выполнялось.

## 8. Выявленные дефекты и ограничения

Дефекты (новые): не выявлены.
Ограничения/известные особенности:
1. security_w12 drift 9/5 — pre-existing (см. §5), вне батареи 17/17.
2. 6 SYNTHETIC_DEMO seed-файлов: SHA в БД ≠ файлу (демо-орг), скачивание запрещено (409);
   UI помечает бейджами. Не влияет на реальные документы.
3. 5 осиротевших SMOKE-файлов storage (остатки контуров 07–09.10).
4. Мобильная ширина 390px: горизонтальный скролл на некоторых разделах (косметика,
   не блокирует пилот).
5. Среда: RAM 4 ГБ — совместный запуск main preview + pilot backend + pilot frontend +
   Chrome приводит к OOM (в этой сессии :3000 падал один раз, восстановлен; pilot-контур
   следует запускать по мере необходимости, не постоянно).
6. В data-pilot остались артефакты пилотного смоука: объекты PILOT-SMOKE-20261112(-R2)
   в демо-организации + тестовый пользователь изоляции (pilot-iso-…@example.com, org
   PILOT-ISO-…). Чистый снимок: `/home/z/pilot-restore/w15/…/data` → data-pilot +
   `alembic upgrade head`.
7. `views/warehouse.tsx` — легаси-сирота без импортов (не участвует в nav).
8. Отдельный production-воркер, scheduler-обработчики и внешние интеграции не запускались
   (ограничения задачи); in-process worker изолированного контура — штатный dev-режим.

## 9. Фиксация

Отдельный commit в `integration/w16-pilot-candidate`: документы `docs/pilot/*`, worklog,
`.gitignore` (+`data-pilot/`). Merge в main НЕ выполнялся. Рекомендуемая пилотная версия:
commit `integration/w16-pilot-candidate` (см. OWNER_HANDOFF).

---

## W16-PERSISTENT-SECURITY ADDENDUM (2026-11-16)

- Статус пилота НЕ изменился: READY FOR RESTRICTED PILOT (условия запуска —
  ранее определённые G1–G6/owner-действия). Защитный слой публикации добавлен
  на линию (middleware + fail-closed guards), сборка и guard PASS.
- Каноническая точка восстановления пилотной линии: bundle-09
  (`integration/w16-pilot-candidate` @ защитный tip) — закрытые хранилища;
  bundle-08 (845762f) — исторический снимок ДО защитного слоя (в нём public
  index.html со ссылками на архивы; payload-архивы в дереве отсутствуют).
- Пилот не запускался в рамках W16-PERSISTENT-SECURITY.
