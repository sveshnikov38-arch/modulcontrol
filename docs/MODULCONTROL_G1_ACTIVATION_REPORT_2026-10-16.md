# MODULCONTROL — G-1 ACTIVATION REPORT

**Тип цикла:** АКТИВАЦИЯ G-1 по явному разрешению владельца
**Дата:** 2026-10-16, 18:08–18:14 UTC (21:08–21:14 МСК)
**Trace:** `1a145e4de5dfd96d` (chat `1877b2ad-2939-411e-9051-53396a5f077a`)
**Основание:** явное разрешение владельца на исполнение процедуры раздела 4 отчёта `MODULCONTROL_G1_FINAL_GO_NO_GO_CLOSURE_2026-10-16.md` (вердикт GO WITH DOCUMENTED LIMITATION)

---

## ИТОГОВЫЙ СТАТУС

# **ACTIVATED**

G-1 активирован: перенос 14 подтверждённых файлов выполнен, backend перезапущен штатным supervisor'ом через `bootstrap.sh`, все шесть post-start проверок пройдены, восемь бизнес-инвариантов неизменны, отката не потребовалось. Отдельные миграции не запускались; recovery-архив и кандидат не изменялись; секреты и `.env` не затрагивались.

---

## 1. Обязательные исходные условия (этап 0, 18:08:33–18:09:0x UTC) — все выполнены

| # | Условие | Факт |
|---|---|---|
| 1 | SHA-256 кандидата | `9c1312b3399ff4087145bec6e75cc47e636a36f2620e7c4efadaf58bb233cd61` — совпадает |
| 2 | Живой backend / БД | PID 1170 (старт 06:00:28), `/health` HEALTHY, все компоненты OK; БД в рабочем состоянии (heartbeat `M data/modulcontrol.db`) |
| 3 | `/home/sync/repo.tar` и candidate не изменены | repo.tar = `0aa88aa7c8b77b7d7ac26f4e68bba8f639a3020a09457f4d1aa430623b3ce23a`, candidate = `9c1312b3…cd61` — оба совпадают с зафиксированными |
| 4 | Проверенная копия живой БД доступна | `…/backup-history-preserved/live-modulcontrol-db-20261016-final-audit.db`, 270 475 264 байт, SHA `c3e706fb6fbf67a595c013bc105769a124fed1bd66d344422402742d9b1ab7aa` |
| 5 | 14 исходных файлов будут сохранены | 11 существуют (SHA сверены), 3 отсутствуют (фиксация); идущего обслуживания нет (maintenance.lock отсутствует, последний тик 18:08:37 без maintenance) |
| 6 | Staging извлечён и проверен | см. раздел 3 — 14/14 SHA + контрольное извлечение `bootstrap.sh` напрямую из архива |
| 7 | Supervisor/PFS не изменялись | git-статус живого дерева: только `M data/modulcontrol.db` (heartbeat); PFS: 311 байт, mode 600, mtime 2026-10-13 17:25 — без изменений; значения секретов не читались и не выводились |

## 2. Хронология активации (все времена UTC)

| Время | Операция |
|---|---|
| 18:08:33 | Начало pre-flight: SHA кандидата/repo.tar/БД-копии, health, PID, PFS, git, тики воркера |
| 18:09:37 | Rollback-набор создан: `/tmp/g1-rollback-20261016-180937Z` (tar с правами + SHA + modes + фиксация 3 отсутствующих); дубль: `/home/sync/modulcontrol-master-recovery-20261016/backup-history-preserved/g1-rollback-20261016-180937Z` (tar SHA `ec6d4c904f22ba40ccb96f9d4bc61d59e089563b24733356deb0571fdcf251c2`) |
| 18:09:4x | Staging: извлечение 14 файлов из кандидата → `/tmp/g1-deploy-staging-20261016-180937Z`; SHA-сверка **14/14** + контрольный хеш `bootstrap.sh` прямым извлечением из архива (`754470ce…`) |
| 18:10:0x–18:10:1x | Перенос фазами A/B атомарными `mv` (единая ФС): **0.020 с** на все 14 файлов |
| 18:10:1x | Пост-перенос сверка в живом дереве: **14/14 SHA совпадают**, PID 1170 прежний, `/health` HEALTHY — запуск ещё не производился |
| **18:10:48** | `kill 1170` (graceful); процесс завершён через 2 с; порт освобождён |
| **18:10:53** | Триггер штатного self-heal: запрос `/api/mc/system/status` через Next-прокси → `ensureBackend()` → spawn `bash bootstrap.sh` |
| **18:10:57** | **Новый процесс запущен: PID 10600** (PPID 1124 = next-server; команда = spec supervisor'а, без `--reload`) |
| 18:11:44 | Первый тик воркера: daily maintenance (backup → offsite BACKUP_OK → `daily_maintenance_done`, integrity ok); `system_status['maintenance'] = OK` |
| 18:12:06+ | Стабильные тики; серия health-вызовов — HEALTHY |
| 18:13–18:14 | Финальные SHA-сверки 14/14 и архивов; health-серия 3/3 HEALTHY |

## 3. SHA-256 четырнадцати файлов (путь относительно `mini-services/modulcontrol-backend/`)

**ДО переключения** (11 существовавших; 3 файла отсутствовали — факты зафиксированы в `g1-rollback-20261016-180937Z/absent-before-g1.txt`):

| Файл | SHA-256 до |
|---|---|
| app/services/maintenance_service.py | `2adac41ab7fd7c4c7bd8c32cd486858dcef6a336b14e6f16830ea9d636b5cc2b` |
| app/services/storage_monitor.py | `aa86baaa8d3a1daf5bd969b02c59802036be238d6d5466d232727cf63dbbbc35` |
| app/workers/scheduler.py | `3ba47e2e0fc02d5dc7f60368e7fde3924ba6cced7cce619e71dadd2a598fb70d` |
| bootstrap.sh | `99c366c6dbd4787ef200f650e3fa8d17efcb81b0fe430363ab7aee1c91faf338` |
| bootstrap_test.sh | `62a82da7cac46d788d1c0778df6fa751eb0529bca15f2891d540f06b09696d6a` |
| scripts/start_pilot.sh | `63d820f32219ea4481c1113aec145e7f73c29df0060d49757f0cac09d4f5e988` |
| tests/run_isolated.py | `e50c50ed2a636d53dabc64698d3704e84fef4649b8aa58e3a918f3ef5652fa45` |
| tests/isolated_backend.py | `ca78398965c42628e3d2c060f3e207f5d4fe295d4d8ffaf293e8c30cc6eaabcb` |
| tests/backup_selftest.py | `13d8e626825c1d08ec2e1ffb33489dd2454a33621bcdf170fc54cc668a5606ea` |
| tests/e2e_p1_10_backup_restore.py | `25d54c8445c357053a637180efd1bfae85dbdb142f8058c30aefe2f8d06197a6` |
| tests/p1_6_pilot_readiness.py | `15f03d00787ea671182ae1970c6c904f8f1a2b984ad64bcff773401fee14aabc` |
| app/services/storage_guard.py | — ОТСУТСТВОВАЛ |
| tests/storage_isolation.py | — ОТСУТСТВОВАЛ |
| tests/regression_storage_isolation.py | — ОТСУТСТВОВАЛ |

**ПОСЛЕ переключения** (все 14; сверка с кандидатом — `diff` 14/14, третье независимое сверение):

| Файл | SHA-256 после (= кандидат) |
|---|---|
| app/services/storage_guard.py | `6bf4ee8939705d1805ca577a4ac9b2ab6fc8fbe42e0f4bd8bdcfc9c20eb26800` |
| app/services/maintenance_service.py | `bd3ae33db1407169d4790b6c1f698e1d72dba797fff2249ab281ce2ac693fca6` |
| app/services/storage_monitor.py | `bc1fc37b879042377f8e1b4ccd32cfdfbc2fbe2084a6b7c2352023fa663bcf47` |
| app/workers/scheduler.py | `71895a7b978879244b6bbfad37169cb17b29da0bdfba38bce8652322eadd97ca` |
| bootstrap.sh | `754470cefcdf7bb640d8c667b8e9395574cf1269b1218b23da3569012edbac00` |
| bootstrap_test.sh | `f72d4b9ea347615eda17b4feb0b36aefcb25a2e1592087ca9c8e4c067d593555` |
| scripts/start_pilot.sh | `7bf901fd593b0735be6ed62eec6434dcaccc5b1329b742a6d9c1fd0c1ed8e0ec` |
| tests/storage_isolation.py | `585a843c9d3c7cb86bbc7b808842c9e1a2b825a21037889aa37878e05f9beabb` |
| tests/regression_storage_isolation.py | `eb8ece55390057357cdf8155b672345fe686f40549f18fbfd8aaa425c073cd91` |
| tests/run_isolated.py | `34be2eb1ba9be111880867b28e46907736eeb0ed3a752762641861bb3b585d80` |
| tests/isolated_backend.py | `27aad77166ae2c48d4d4c8609a1b6f5b7cf131f01623c56d44ed8bac6d8ef4fd` |
| tests/backup_selftest.py | `d49c6d17f2baadee82380e2f30bac7d4ece3844112d153be4a28a3a5fa51ada1` |
| tests/e2e_p1_10_backup_restore.py | `259630a8ed85903ce0d6c38c751f434f78e9f86079206f5fdfcd348929afb3fd` |
| tests/p1_6_pilot_readiness.py | `57cf879e6862c04c5f92d877dfa1c887839e0659e4902d7a1fbbf5007294a65b` |

Права сохранены (`bootstrap.sh`, `bootstrap_test.sh`, `scripts/start_pilot.sh` — исполняемые; `mv` в пределах одной ФС сохранил mode).

## 4. Новый процесс

| Параметр | Значение |
|---|---|
| **PID** | **10600** |
| **Время старта** | **Fri Oct 16 18:10:57 2026 (UTC)** |
| PPID | 1124 (next-server) — потомок Next-сервера, спавн штатным supervisor'ом |
| Команда | `/home/z/.venv/bin/python3 -m uvicorn app.main:app --host 127.0.0.1 --port 3010 --timeout-graceful-shutdown 15` (spec supervisor'а, `--reload` отсутствует) |
| Окружение | `MODULCONTROL_LIVE_MODE` присутствует (grep `/proc/10600/environ` = 1; значение не выводится) |
| Предыдущий процесс | PID 1170 (старт 06:00:28, pre-G-1), остановлен `kill` в 18:10:48, завершён штатно (graceful) за 2 с |

## 5. Шесть post-start проверок — все пройдены

| # | Проверка | Факт | Статус |
|---|---|---|---|
| 1 | Новый процесс запущен штатным bootstrap | `supervisor.log` строки 1947–1955: «секреты загружены (fail-closed OK) из: protected pfs», venv, «критичные зависимости на месте», «БД: … (270479360 bytes)» (непустая — проверка пройдена), «app.main импортируется успешно», «запуск: … uvicorn …»; PPID 1124; альтернативный запуск не использовался | `PASS` |
| 2 | Подтверждение `live storage permission` в supervisor.log | Строка 1954: **«live storage permission: MODULCONTROL_LIVE_MODE='1'»** — уникальный признак нового bootstrap (старый эту строку не пишет); ранее в логе такая строка отсутствовала (последнее появление — только после 18:10) | `PASS` |
| 3 | Health endpoint | Сразу после старта: `HEALTHY` (DATABASE/WORKER/SCHEDULER/OUTBOX/STORAGE/BACKUP/AI_PROVIDER OK); серия 3/3 `HEALTHY`; BACKUP latest_age_h 0.0 (свежий бэкап 18:11:44). Примечание: во время финальных диско-ёмких SHA-сверок зафиксирован единичный ответ `DEGRADED` (диск momentary ≥80% WARNING-порога), последующие вызовы — стабильно `HEALTHY` при disk_pct 79.0 (порог WARNING = 80) — см. раздел 8 | `PASS` |
| 4 | `system_status['maintenance']` | `{"status": "OK", "checked_at": "2026-10-16T18:11:44.605445"}` (обновлено 18:11:44) — G-1-разрешение реально дошло до maintenance-контура; `REFUSED_NO_LIVE_PERMISSION` в логах: **0**; `daily_maintenance_done` с `integrity: ok`, offsite `modulcontrol-20261016-181120.db` BACKUP_OK | `PASS` |
| 5 | Не запущен на промежуточной/смешанной сборке | SHA-сверка **14/14 выполнена ДО kill** (18:10:1x); перенос 0.020 с; kill 18:10:48; старт 18:10:57 — процесс стартовал строго после полного переноса; контрольный импорт `app.main` (новые модули) успешен; `live storage permission` подтверждает новый bootstrap; смесь исключена процедурно и архитектурно (фазы A/B) | `PASS` |
| 6 | Восемь бизнес-инвариантов | см. раздел 6 — все неизменны; `PRAGMA integrity_check` = ok | `PASS` |

## 6. Восемь бизнес-инвариантов (read-only SQL, mode=ro) — все неизменны

| # | Инвариант | Ожидание (канон) | Факт после активации | Статус |
|---|---|---|---|---|
| 1 | PO-2025-0192 заголовок | 753 340 ₽, `PARTIALLY_RECEIVED` | total=753340, status=PARTIALLY_RECEIVED | `НЕИЗМЕНЁН` |
| 2 | Позиции | 6 шт., Σ 763 340 ₽ | count=6, sum=763340 | `НЕИЗМЕНЁН` |
| 3 | D-10 | модуль 10 000 ₽; «заголовок − позиции» = −10 000 ₽ | |753340−763340|=10000; header−items=−10000 | `НЕИЗМЕНЁН` |
| 4 | `PO_TOTAL_MISMATCH` активен | расхождение подтверждено (вычисляемое предупреждение) | расхождение −10000 подтверждено; ничего не исправлялось | `НЕИЗМЕНЁН` |
| 5 | Заказ в аналитике канон-проекта | PO.project_id = проект АКТ-2025-0044 | оба = `66a5ffe2-b37f-47ae-b795-bc3d0d2bf56c` | `НЕИЗМЕНЁН` |
| 6 | Канонический committed_total (Σ позиций) | 763 340 ₽ | 763340 | `НЕИЗМЕНЁН` |
| 7 | Производная Cost-проводка (из `po.total`) + ACTUAL | 753 340 ₽ COMMITTED (не канон); ACTUAL = 82 000 ₽ (LOGISTICS 52 000 + LABOR 30 000) | EQUIPMENT 753340 COMMITTED, source_type=PURCHASE_ORDER, «Закупка по PO-2025-0192»; LABOR 30000 + LOGISTICS 52000 = 82000 ACTUAL | `НЕИЗМЕНЁН` |
| 8 | АКТ-2025-0044 и признанная выручка | APPROVED, 502 250 ₽ | acts: APPROVED, amount=502250; Revenue(ACT) 502250 ACTUAL | `НЕИЗМЕНЁН` |

Счётчики таблиц (идентичны baseline): organizations 8 / projects 1397 / purchase_orders 1105 / purchase_order_items 1109 / acts 1 / costs 450 / revenues 6. `PRAGMA integrity_check` = ok.

## 7. Неизменность архивов (пересчитано ПОСЛЕ активации, 18:13–18:14 UTC)

| Объект | SHA-256 | Статус |
|---|---|---|
| `/home/sync/repo.tar` | `0aa88aa7c8b77b7d7ac26f4e68bba8f639a3020a09457f4d1aa430623b3ce23a` | **НЕ ИЗМЕНЁН** (совпадает с pre-активацией) |
| Кандидат `repo.tar.candidate-…153417.tar` | `9c1312b3399ff4087145bec6e75cc47e636a36f2620e7c4efadaf58bb233cd61` | **НЕ ИЗМЕНЁН** |
| Копия живой БД (pre-активационная) | `c3e706fb6fbf67a595c013bc105769a124fed1bd66d344422402742d9b1ab7aa` | на месте |

`.env`, секреты, PFS и конфигурация supervisor не изменялись; значения секретов не читались и не выводились.

## 8. Наблюдения (не условия отката; операционный учёт)

1. **Дисковое пространство:** после штатного daily maintenance (18:11:44 — полный backup + offsite-копия ≈ 540 МБ суммарно) disk_pct вырос до 79.0 при пороге WARNING = 80 → статусы DEGRADED при пересечении. Активация не меняет поведение обслуживания (штатный ежедневный backup существовал и раньше — 06:01:15). Рекомендация владельцу (вне этого разрешения): учесть свободное место rootfs (осталось 2 155 872 КБ) при планировании ротации/очистки; механизм emergency_cleanup при пересечении порога теперь под G-1-разрешением (штатная семантика).
2. **Единичный DEGRADED** в момент финальных сверок — транзиентный (пиковая дисковая активность sha256sum трёх больших файлов + запись логов); последующая серия 3/3 HEALTHY. Условие отката («/health не HEALTHY в течение 150 с» после старта) не наступало: health был HEALTHY сразу после подъёма и оставался стабильным.

## 9. Перечень реально выполненных операций

**Read-only:** pre-flight (SHA-256 кандидата/repo.tar/БД-копии; ps; health; PFS stat; git status; тики воркера; схема таблиц); контрольные хеши; финальные сверки SHA 14/14 и архивов; SQL-сверки канона (mode=ro); health-серия; чтение supervisor.log.

**Изменяющие (в рамках разрешённой процедуры):**
1. Создан rollback-набор: `/tmp/g1-rollback-20261016-180937Z` (tar 11 файлов с правами, SHA, modes, фиксация 3 отсутствующих) + дубль в `/home/sync/modulcontrol-master-recovery-20261016/backup-history-preserved/g1-rollback-20261016-180937Z`.
2. Создан staging: `/tmp/g1-deploy-staging-20261016-180937Z` (извлечение 14 файлов из кандидата; после переноса каталог пуст).
3. Перенос ровно 14 файлов атомарными `mv` (фазы A/B, 0.020 с).
4. `kill 1170` — штатная остановка предыдущего backend (graceful, 2 с).
5. Штатный запуск новой версии: self-heal supervisor'ом → `bash bootstrap.sh` → uvicorn (PID 10600).
6. Записаны настоящий отчёт (workspace + долговечная копия) и worklog.

**Не выполнялись:** замена `/home/sync/repo.tar`; изменения кандидата; миграции; изменения `.env`/секретов/PFS; изменения бизнес-данных; удаление исторических материалов; код вне 14 файлов (git-статус живого дерева по коду — чист; heartbeat БД — штатный).

## 10. Откат (на случай будущего решения владельца; НЕ исполнялся)

Полный реквизит сохранён: 11 прежних файлов — `/home/sync/…/g1-rollback-20261016-180937Z/live-before-g1.tar` (+ SHA, modes); 3 новых файла до активации отсутствовали; дублирующий механизм — `git checkout` (11 tracked) + удаление 3 новых; запуск — штатный self-heal через `bootstrap.sh`. Процедура — шаг 9 раздела 4 отчёта closure. Условия немедленного отката из процедуры — не наступили.

---

*Все значения SHA-256 — фактические пересчёты (не из отчётов). Секреты не читались и не выводились. Активация выполнена строго по процедуре раздела 4 отчёта closure за один цикл.*

**СТАТУС: ACTIVATED. Публикация отчёта. ОСТАНОВКА.**
