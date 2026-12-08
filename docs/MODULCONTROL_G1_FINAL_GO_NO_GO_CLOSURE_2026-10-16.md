# MODULCONTROL — G-1 FINAL GO/NO-GO CLOSURE

**Тип цикла:** CLOSURE — закрытие двух оставшихся вопросов итогового аудита; окончательное заключение о возможности активации G-1
**Дата:** 2026-10-16, 17:10–17:4x UTC (20:10–20:4x МСК)
**Trace:** `1a145b226980ede5` (chat `1877b2ad-2939-411e-9051-53396a5f077a`)
**Основание:** `MODULCONTROL_G1_FINAL_DEPLOYMENT_READINESS_2026-10-16.md` (вердикт B. GO WITH DOCUMENTED LIMITATION, 16:4x UTC)
**Полный аудит, регрессия, smoke, pilot trace — не повторялись** (код кандидата не менялся с 12:28:20 UTC; все предыдущие доказательства в силе).

---

## 1. ИТОГОВЫЙ ВЕРДИКТ

## **GO WITH DOCUMENTED LIMITATION**

Оба оставшихся вопроса закрыты фактическими доказательствами (разделы 2–3):

1. **Противоречие валидации разрешено.** Штатный валидатор возвращает для кандидата `status: INVALID` с **ровно одной** причиной — отсутствие `.env` в архиве (подтверждено кодом валидатора и фактическим прогоном 17:18:30Z). Это **документированное ограничение полной архивной валидации**, а не дефект тестов и не дефект кандидата: для выбранного способа активации (перенос ровно 14 файлов кода) `.env` не требуется — действующая конфигурация backend не зависит от содержимого архива и гарантированно сохраняется при переносе (раздел 2). Штатная валидация **не объявляется** успешной — её реальный статус `INVALID` зафиксирован как факт с доказанной единственностью причины.
2. **Безопасная последовательность переключения подготовлена и подтверждена кодом.** Supervisor (`backend-supervisor.ts`) физически не может заспавнить новый процесс, пока живой backend отвечает на `/health`; работающий процесс не перечитывает файлы (`--reload` отсутствует); **любая промежуточная смесь старых и новых файлов безопасна по построению** (статус-кво либо fail-closed; ImportError исключён порядком переноса). Единая файловая система делает перенос 14 файлов атомарным по файлу с окном < 1 с (раздел 3).

Активация **не выполняется** в этом цикле. Окончательная процедура активации (раздел 4) передаётся владельцу на подтверждение.

**Почему не `GO` без ограничений:** полная архивная валидация кандидата остаётся `INVALID` (как факт), историческая вечерняя версия не восстановлена побайтово (из итогового аудита), формальная атомарность 14-файлового переключения штатными средствами недостижима (компенсирована — см. 3.4).

---

## 2. ВОПРОС 1 — противоречие с валидацией кандидата

### 2.1. Кандидат зафиксирован фактически

| Параметр | Значение |
|---|---|
| Путь | `/home/sync/modulcontrol-master-recovery-20261016/checkpoint-candidate-20261016/repo.tar.candidate-master-recovery-20261016-153417.tar` |
| Размер | 721 776 640 байт |
| **SHA-256 (пересчитан в этом цикле)** | `9c1312b3399ff4087145bec6e75cc47e636a36f2620e7c4efadaf58bb233cd61` — совпадает с ожидаемым из постановки и с файлом `…153417.sha256` |
| Состав | 1006 members (files 1006, dirs 0) |
| `.env` в архиве | **ОТСУТСТВУЕТ** (поиск по составу: совпадения только `migrations/env.py` и `next-env.d.ts` — не `.env`) |
| Кандидат не изменялся | не перезаписывался, не удалялся; `/home/sync/repo.tar` не затрагивался |

### 2.2. Фактический вывод штатного валидатора (прогон этого цикла)

`/home/z/.venv/bin/python3 scripts/recovery/repo_tar_tool.py validate --archive <кандидат> --no-live` → **exit 2**, `checked_utc 2026-10-16T17:18:30Z` (JSON сохранён: `/tmp/g1-closure-validate-20261016.json`):

```text
status: "INVALID"
problems: [ РОВНО ОДНА: "нет обязательного файла: .env (boot: перезаписывается платформой (DATABASE_URL))" ]
mandatory_missing: [ ".env" ]
БД: status BACKUP_OK, integrity ok, 128 таблиц, счётчики (orgs 8 / users 16 / projects 1397 /
    quotes 658 / contracts 80 / PO 1105 / PO-items 1109 / costs 450 / revenues 6 / acts 1),
    baseline business-baseline-20261011
канон: PO-2025-0192 header 753340 / items 6 × 763340 / delta −10000 → match = true
freshness: (не сверялся — режим --no-live)   composition: members_total 1006
```

**Единственность причины `INVALID` подтверждена двумя независимыми способами:**

- **Фактом:** список `problems` содержит ровно один пункт; `mandatory_missing` = `[".env"]`; БД/канон/состав — без единой проблемы.
- **Кодом валидатора** (`scripts/recovery/repo_tar_tool.py`): `MANDATORY_MEMBERS` — фиксированный словарь обязательных файлов; `".env"` входит с комментарием *«boot: перезаписывается платформой (DATABASE_URL)»*; отсутствие любого пункта → problem → `status: INVALID` (ветка `structural_or_db`). Иного механизма формирования `INVALID` при пройденных БД/каноне/составе нет.

### 2.3. Почему `.env` отсутствует в кандидате и не нужен для выбранного способа активации

**Отсутствие `.env` — осознанная секрет-политика манифеста кандидата** (факт из `…153417.MANIFEST.json`):

> `"exclusions_note": "как в штатном манифесте repo.tar + .env (политика секретов нового checkpoint: env-файлы не включаются; в старом архиве .env содержал только DATABASE_URL без секретов) + .initial_snapshot.json"`

**Трассировка фактической конфигурации живого backend (код прочитан, значения секретов не читались и не выводились):**

| Компонент конфигурации | Фактический источник | Доказательство | Затрагивается переносом 14 файлов? |
|---|---|---|---|
| `DATABASE_URL` | Окружение спавна от supervisor: `process.env.MC_BACKEND_DATABASE_URL ?? "sqlite+aiosqlite:////home/z/my-project/mini-services/modulcontrol-backend/data/modulcontrol.db"` (`backend-supervisor.ts:74–80`); `MC_BACKEND_DATABASE_URL` нигде не задаётся (grep по `start.sh`, `.zscripts/`, `package.json` — пусто) → канонический sqlite-путь | код supervisor; grep | **НЕТ** (источник — код supervisor + env процесса Next, не архив) |
| `MODULCONTROL_ENVIRONMENT=development` | Окружение спавна от supervisor (`backend-supervisor.ts:79`) | код supervisor | **НЕТ** |
| Секреты (`MC_JWT_SECRET`, `MC_FERNET_KEY`) | bootstrap.sh: **ЕДИНСТВЕННЫЙ** источник — PFS `/home/user_skills/modulcontrol-secrets/modulcontrol-secrets.env` (fail-closed; существование и права 700/600 проверены в этом цикле; содержимое не читалось) | `bootstrap.sh:75–142` (живой) = `bootstrap.sh:75–157` (кандидатный; diff = только G-1-блок, проверено); этот блок кандидат не меняет | **НЕТ** (PFS вне дерева проекта и вне архива) |
| `.env` (pydantic-settings) | `app/core/config.py:10,14`: `env_file = BASE_DIR/.env`, где `BASE_DIR` = **каталог backend** → ищется `mini-services/modulcontrol-backend/.env` — файла **нет** (проверено); pydantic-settings штатно пропускает отсутствующий env_file | код config.py; `ls` | **НЕТ** |
| Корневой `/home/z/my-project/.env` | **СУЩЕСТВУЕТ** (50 байт, mode 755, mtime 2026-10-16 05:59:58 UTC — создан платформой при boot пересозданной среды); относится к Next.js-части и **backend'ом не читается** (BASE_DIR backend'а ≠ корень проекта) | `ls`/`stat`; код config.py | **НЕТ** (не входит в 14 файлов) |

**Уточнение формулировки прошлого отчёта (без изменения вывода):** фраза итогового аудита «в живом дереве `.env` также отсутствует» должна читаться как «в дереве backend'а `.env` отсутствует» — в каталоге backend'а файла нет, тогда как корневой платформенный `.env` существует с 05:59 UTC. На выводы это не влияет: оба варианта не зависят от содержимого архива кандидата и не затрагиваются переносом 14 файлов. Grep-проверка boot-цепочки backend (`bootstrap.sh`, `bootstrap_test.sh`, `package.json` backend) — ни одного обращения к `.env` (единственное совпадение — слово `process.env` в комментарии).

### 2.4. Вывод по вопросу 1

1. `INVALID` действительно вызван **единственной** причиной — отсутствием `.env` (код + факт).
2. `.env` **не требуется** для выбранного способа активации G-1: развёртываются ровно 14 подтверждённых файлов кода; действующий bootstrap получает секреты только из PFS, `DATABASE_URL`/`MODULCONTROL_ENVIRONMENT` — из окружения штатного supervisor'а; ни один из этих источников не является частью архива и не затрагивается переносом.
3. Активация **возможна без замены полного архива** (14 файлов поверх живого дерева) и **без изменения секретов** (PFS, supervisor-env, платформенный `.env` не трогаются).
4. **Фиксация:** «Штатная валидация полной архивной реплики для кандидата возвращает `INVALID` по единственной причине — секрет-политика исключения env-файлов. Для способа активации «перенос 14 файлов» полная архивная валидация не является предусловием; все содержательные проверки валидатора (состав 1006, БД BACKUP_OK + integrity ok + непустое ядро + базлайн, бизнес-канон) — пройдены.» Это **документированное ограничение полной архивной валидации**, а не дефект тестов.

---

## 3. ВОПРОС 2 — безопасная последовательность переключения

### 3.1. Фактические пути всех 14 файлов (цель — живое дерево)

Все пути относительно `/home/z/my-project/mini-services/modulcontrol-backend/`:

| # | Файл | Состояние в live (17:2x UTC, факт) | SHA-256 live (16) | SHA-256 целевой (полный, из кандидата) |
|---|---|---|---|---|
| 1 | `app/services/storage_guard.py` | **ОТСУТСТВУЕТ** (новый) | — | `6bf4ee8939705d1805ca577a4ac9b2ab6fc8fbe42e0f4bd8bdcfc9c20eb26800` |
| 2 | `app/services/maintenance_service.py` | существует | `2adac41ab7fd7c4c` | `bd3ae33db1407169d4790b6c1f698e1d72dba797fff2249ab281ce2ac693fca6` |
| 3 | `app/services/storage_monitor.py` | существует | `aa86baaa8d3a1daf` | `bc1fc37b879042377f8e1b4ccd32cfdfbc2fbe2084a6b7c2352023fa663bcf47` |
| 4 | `app/workers/scheduler.py` | существует | `3ba47e2e0fc02d5d` | `71895a7b978879244b6bbfad37169cb17b29da0bdfba38bce8652322eadd97ca` |
| 5 | `bootstrap.sh` | существует | `99c366c6dbd4787e` | `754470cefcdf7bb640d8c667b8e9395574cf1269b1218b23da3569012edbac00` |
| 6 | `bootstrap_test.sh` | существует | `62a82da7cac46d78` | `f72d4b9ea347615eda17b4feb0b36aefcb25a2e1592087ca9c8e4c067d593555` |
| 7 | `scripts/start_pilot.sh` | существует | `63d820f32219ea44` | `7bf901fd593b0735be6ed62eec6434dcaccc5b1329b742a6d9c1fd0c1ed8e0ec` |
| 8 | `tests/storage_isolation.py` | **ОТСУТСТВУЕТ** (новый) | — | `585a843c9d3c7cb86bbc7b808842c9e1a2b825a21037889aa37878e05f9beabb` |
| 9 | `tests/regression_storage_isolation.py` | **ОТСУТСТВУЕТ** (новый) | — | `eb8ece55390057357cdf8155b672345fe686f40549f18fbfd8aaa425c073cd91` |
| 10 | `tests/run_isolated.py` | существует | `e50c50ed2a636d53` | `34be2eb1ba9be111880867b28e46907736eeb0ed3a752762641861bb3b585d80` |
| 11 | `tests/isolated_backend.py` | существует | `ca78398965c42628` | `27aad77166ae2c48d4d4c8609a1b6f5b7cf131f01623c56d44ed8bac6d8ef4fd` |
| 12 | `tests/backup_selftest.py` | существует | `13d8e626825c1d08` | `d49c6d17f2baadee82380e2f30bac7d4ece3844112d153be4a28a3a5fa51ada1` |
| 13 | `tests/e2e_p1_10_backup_restore.py` | существует | `25d54c8445c35705` | `259630a8ed85903ce0d6c38c751f434f78e9f86079206f5fdfcd348929afb3fd` |
| 14 | `tests/p1_6_pilot_readiness.py` | существует | `15f03d00787ea671` | `57cf879e6862c04c5f92d877dfa1c887839e0659e4902d7a1fbbf5007294a65b` |

Соответствие «целевые SHA = код, на котором гонялись финальные прогоны» доказано тройной сверкой прошлого аудита (кандидат ≡ workspace по всем 14). Git: 11 файлов tracked в live-HEAD `7a3863f` (проверено `git ls-files` = 11), 3 новых — добавляемые; рабочий статус живого дерева — только `M data/modulcontrol.db` (heartbeat). Права `.sh`-членов кандидата — `rwxrwxrwx` (исполняемость сохранится при mv; фактический запуск идёт через `bash bootstrap.sh`, x-бит не обязателен).

### 3.2. Фактический механизм запуска/перезапуска (код прочитан полностью)

**`src/lib/backend-supervisor.ts` (135 строк):**

- Спавн происходит **только** внутри `ensureBackend()`. `ensureBackendInternal()`: сначала `isBackendUp()` = GET `http://127.0.0.1:3010/health` (таймаут 1.2 с) → **если backend отвечает, спавна НЕ происходит вообще** (при любом числе одновременных запросов — параллельные вызовы делят один promise-guard, сброс через 5 с после завершения).
- Если backend не отвечает → `spawnBackend()`: `bash <cwd>/bootstrap.sh --host 127.0.0.1 --port 3010 --timeout-graceful-shutdown 15`, detached-потомок Next-сервера, env = `{...process.env, DATABASE_URL: …, MODULCONTROL_ENVIRONMENT: "development"}`, лог → `supervisor.log` (append); затем `waitForHealth(150_000)`.
- **Точек вызова `ensureBackend` ровно две** (grep по `src/` — 3 файла, из них один — сам supervisor):
  1. `src/instrumentation.ts:register()` — однократно при старте Next-сервера (+500 мс);
  2. `src/app/api/mc/[...path]/route.ts` — **только при получении `502`** от backend (не отвечает) или при несостоявшемся SSE-стриме; после успешного `ensureBackend` запрос повторяется.
- **Мониторинга процесса нет**: supervisor не отслеживает PID, не реагирует на смерть процесса сам по себе — только через входящие события (старт Next / запрос `/api/mc/**`).
- **`--reload` отсутствует осознанно** (комментарий в коде: «файлы backend в ходе сессии не меняются») → **работающий Python-процесс не перечитывает файлы с диска**: замена файлов при живом PID не влияет на работающий процесс и не может его уронить.

### 3.3. Ответ на ключевой вопрос: может ли supervisor автоматически запустить процесс во время переноса файлов?

**Пока живой backend отвечает на `/health` — НЕТ, не может.** Спавн исключён кодом supervisor'а (`isBackendUp() → return true` до всякого `spawnBackend`), и это не зависит от состояния файлов на диске. Замена файлов под живым процессом безопасна (п. 3.2, отсутствие `--reload`) и не влияет на ответы `/health`.

**Единственный сценарий запуска на промежуточной смеси:** внештатная смерть PID 1170 точно в окно переноса (секунды) **и** входящий запрос `/api/mc/**` (или рестарт Next) в том же окне. Ниже — компенсирующие меры, делающие даже этот сценарий безопасным.

### 3.4. Доказательство безопасности ЛЮБОЙ промежуточной смеси (компенсирующая архитектура)

Файловая система единая (`df /tmp /home/z /home/z/my-project` — один mount `rootfs`), поэтому `mv` = `rename(2)` — атомарен по файлу; полный перенос 14 файлов — < 1 с.

Порядок переноса делает каждую промежуточную смесь заведомо безопасной:

- **Фаза A — сначала 3 новых файла** (`app/services/storage_guard.py`, `tests/storage_isolation.py`, `tests/regression_storage_isolation.py`). Старый живой код их **не импортирует** → смесь = текущий живой статус-кво.
- **Фаза B — затем 11 замен.** Единственный новый импорт production-кода — `storage_guard` (`maintenance_service.py:43`, `storage_monitor.py:29`, `scheduler.py:54`) — к началу фазы B уже на месте → **ImportError невозможен на любой смеси**. Файлы `tests/*` production-кодом не импортируются.
- **Смесь «новые app/* + старый bootstrap.sh»** (середина фазы B): старый bootstrap не экспортирует `MODULCONTROL_LIVE_MODE` → новая версия кода работает **fail-closed** (любая операция обслуживания хранилища → `REFUSED_NO_LIVE_PERMISSION`) — безопасно.
- **Смесь «новый bootstrap.sh + старые app/*»**: флаг экспортируется в окружение, но старый код не содержит гардов и флаг игнорирует → поведение = текущий живой статус-кво — безопасно.

**Вывод:** даже в наихудшем тайминге процесс, запущенный на промежуточной смеси, либо воспроизводит текущее штатное поведение, либо отказывается от опасных операций fail-closed. Неконтролируемые операции обслуживания хранилища (единственная категория риска, ради которой создаётся G-1) на смеси **невозможны**.

**Честная фиксация:** 100 % формальной гарантии «процесс вообще не стартует на смеси» штатные средства не предоставляют — у supervisor'а нет переключателя спавна, и придумывать его запрещено. Требуемая безопасность обеспечивается совокупностью: (а) при живом backend спавн исключён кодом; (б) перенос не может убить процесс; (в) окно < 1 с; (г) смесь безопасна по построению; (д) SHA-сверка всех 14 целевых файлов **до** запуска новой версии; (е) процедурный шаг обнаружения форс-мажора (проверка PID после сверки) с немедленной коррекцией.

### 3.5. Проверка «12 требований-ограничений» процедуры (все подтверждены фактами)

1. Сохранение 14 текущих production-файлов — 11 существуют с зафиксированными SHA-256 (п. 3.1) + git-tracked (HEAD `7a3863f`); 3 отсутствуют (фиксируется факт отсутствия).
2. Staging-извлечение из кандидата — архив читается штатно (валидатор извлёк БД, tar-операции этого цикла успешны); SHA-сверка по таблице п. 3.1.
3. Невозможность автозапуска на смеси при живом backend — доказана кодом supervisor (п. 3.2/3.4).
4. Переключение всех 14 до запуска + SHA-сверка перед запуском — шаги 5–6 процедуры (раздел 4).
5. Запуск штатным supervisor через фактический `bootstrap.sh` — kill старого PID → self-heal `ensureBackend` (единственный штатный механизм перезапуска) → спавн нового `bootstrap.sh` (единственная каноническая точка запуска).
6. Откат — сохранённые файлы + штатный механизм запуска + независимый fallback (git checkout / извлечение из `/home/sync/repo.tar`, SHA `0aa88aa7…`) — шаг 9 процедуры.

---

## 4. ОКОНЧАТЕЛЬНАЯ ПРОЦЕДУРА АКТИВАЦИИ G-1 (передаётся владельцу; НЕ ИСПОЛНЯТЬ без отдельного явного разрешения)

Все команды — из фактического окружения; ничего не придумано. Рабочие каталоги — на той же ФС (`rootfs`).

**Шаг 0. Pre-flight (read-only, ~1 мин)**
```bash
sha256sum /home/sync/modulcontrol-master-recovery-20261016/checkpoint-candidate-20261016/repo.tar.candidate-master-recovery-20261016-153417.tar
# ожидание: 9c1312b3399ff4087145bec6e75cc47e636a36f2620e7c4efadaf58bb233cd61 — иначе СТОП
ps -o pid,lstart,cmd -p 1170     # живой uvicorn; запомнить PID (если изменился — взять фактический из ps -ef | grep uvicorn)
curl -s -m 5 http://127.0.0.1:3010/health   # ожидание: "status":"HEALTHY" — иначе СТОП (сначала выяснить здоровье)
```

**Шаг 1. Сохранение текущего состояния 14 файлов (гарантия 1)**
```bash
TS=$(date -u +%Y%m%d-%H%M%SZ)
BK=/tmp/g1-rollback-$TS; mkdir -p $BK
cd /home/z/my-project/mini-services/modulcontrol-backend
tar -cpf $BK/live-before-g1.tar app/services/maintenance_service.py app/services/storage_monitor.py \
  app/workers/scheduler.py bootstrap.sh bootstrap_test.sh scripts/start_pilot.sh \
  tests/run_isolated.py tests/isolated_backend.py tests/backup_selftest.py \
  tests/e2e_p1_10_backup_restore.py tests/p1_6_pilot_readiness.py
sha256sum app/services/maintenance_service.py app/services/storage_monitor.py app/workers/scheduler.py \
  bootstrap.sh bootstrap_test.sh scripts/start_pilot.sh tests/run_isolated.py tests/isolated_backend.py \
  tests/backup_selftest.py tests/e2e_p1_10_backup_restore.py tests/p1_6_pilot_readiness.py > $BK/live-before-g1.sha256
echo "app/services/storage_guard.py tests/storage_isolation.py tests/regression_storage_isolation.py : ОТСУТСТВОВАЛИ до активации" >> $BK/live-before-g1.sha256
ls -la $BK   # tar + sha256 рядом; копию каталога допускается перенести в /home/sync (по желанию владельца)
```
(Дублирующая защита: 11 файлов восстанавливаются и через `git checkout -- …` из HEAD `7a3863f`; код P0-baseline также в `/home/sync/repo.tar`, SHA `0aa88aa7…`.)

**Шаг 2. Staging-извлечение 14 целевых файлов + сверка (гарантия 2)**
```bash
STG=/tmp/g1-deploy-staging-$TS; mkdir -p $STG
CAND=/home/sync/modulcontrol-master-recovery-20261016/checkpoint-candidate-20261016/repo.tar.candidate-master-recovery-20261016-153417.tar
cd $STG && tar -xpf $CAND ./mini-services/modulcontrol-backend/app/services/storage_guard.py \
  ./mini-services/modulcontrol-backend/app/services/maintenance_service.py \
  ./mini-services/modulcontrol-backend/app/services/storage_monitor.py \
  ./mini-services/modulcontrol-backend/app/workers/scheduler.py \
  ./mini-services/modulcontrol-backend/bootstrap.sh \
  ./mini-services/modulcontrol-backend/bootstrap_test.sh \
  ./mini-services/modulcontrol-backend/scripts/start_pilot.sh \
  ./mini-services/modulcontrol-backend/tests/storage_isolation.py \
  ./mini-services/modulcontrol-backend/tests/regression_storage_isolation.py \
  ./mini-services/modulcontrol-backend/tests/run_isolated.py \
  ./mini-services/modulcontrol-backend/tests/isolated_backend.py \
  ./mini-services/modulcontrol-backend/tests/backup_selftest.py \
  ./mini-services/modulcontrol-backend/tests/e2e_p1_10_backup_restore.py \
  ./mini-services/modulcontrol-backend/tests/p1_6_pilot_readiness.py
cd $STG/mini-services/modulcontrol-backend
sha256sum app/services/storage_guard.py app/services/maintenance_service.py app/services/storage_monitor.py \
  app/workers/scheduler.py bootstrap.sh bootstrap_test.sh scripts/start_pilot.sh tests/storage_isolation.py \
  tests/regression_storage_isolation.py tests/run_isolated.py tests/isolated_backend.py \
  tests/backup_selftest.py tests/e2e_p1_10_backup_restore.py tests/p1_6_pilot_readiness.py
# СВЕРИТЬ каждый из 14 хешей с таблицей раздела 3.1 — любое расхождение = СТОП (кандидат повреждён/не тот)
```

**Шаг 3. Перенос 14 файлов в живое дерево — единым скриптом, окно < 1 с, порядок = безопасность смеси (гарантии 3–4, частично)**
```bash
DST=/home/z/my-project/mini-services/modulcontrol-backend
cd $STG/mini-services/modulcontrol-backend
# Фаза A — 3 новых файла (старый код их не импортирует; смесь = статус-кво):
for f in app/services/storage_guard.py tests/storage_isolation.py tests/regression_storage_isolation.py; do
  mkdir -p "$DST/$(dirname $f)"; mv -f "$f" "$DST/$f"; done
# Фаза B — 11 замен (storage_guard уже на месте → ImportError невозможен):
for f in app/services/maintenance_service.py app/services/storage_monitor.py app/workers/scheduler.py \
  bootstrap.sh bootstrap_test.sh scripts/start_pilot.sh tests/run_isolated.py tests/isolated_backend.py \
  tests/backup_selftest.py tests/e2e_p1_10_backup_restore.py tests/p1_6_pilot_readiness.py; do
  mv -f "$f" "$DST/$f"; done
```
Примечания: `mv` в пределах одной ФС = атомарный `rename(2)`; работающий процесс файлы не перечитывает (нет `--reload`); права исполняемости сохраняются (`rwxrwxrwx` у `.sh`).

**Шаг 4. Немедленная пост-перенос сверка (до всякого запуска — гарантия 4)**
```bash
cd /home/z/my-project/mini-services/modulcontrol-backend
sha256sum app/services/storage_guard.py app/services/maintenance_service.py app/services/storage_monitor.py \
  app/workers/scheduler.py bootstrap.sh bootstrap_test.sh scripts/start_pilot.sh tests/storage_isolation.py \
  tests/regression_storage_isolation.py tests/run_isolated.py tests/isolated_backend.py \
  tests/backup_selftest.py tests/e2e_p1_10_backup_restore.py tests/p1_6_pilot_readiness.py
# СВЕРИТЬ 14/14 с таблицей раздела 3.1. Любое расхождение = СТОП и откат (шаг 9).
ps -o pid= -p 1170   # PID прежний? Если ПУСТ (внештатная смерть в окно) или изменился:
#   — supervisor мог заспавнить процесс на смеси: он безопасен по построению (п. 3.4), НЕ использовать его
#     как целевой: kill <новый PID>; далее шаг 5 запустит целевую версию на полном наборе. В штатном
#     сценарии этот случай не возникает (живой backend исключает спавн — доказано кодом).
curl -s -m 5 http://127.0.0.1:3010/health   # живой процесс по-прежнему HEALTHY (замена файлов его не трогает)
```

**Шаг 5. Запуск новой версии штатным supervisor'ом (гарантия 5)**
```bash
kill 1170                       # graceful: uvicorn завершается (timeout-graceful-shutdown 15 с встроен)
sleep 3
# Триггер штатного self-heal: ЛЮБОЙ запрос через Next-прокси /api/mc/** (route.ts: 502 → ensureBackend →
# spawn bash bootstrap.sh → waitForHealth до 150 с → повтор запроса). Подойдёт и просто открытие UI MODULCONTROL.
curl -m 180 -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:3000/api/mc/system/status
# Ожидание: любой код, ОТЛИЧНЫЙ от 502 (401/404/422 — норма без JWT): значит backend поднялся и ответил.
# 502 = backend не поднялся за таймаут → НЕ повторять хаотично: смотреть supervisor.log (шаг 6), при FATAL — откат (шаг 9).
```
Запуск идёт через ЕДИНСТВЕННУЮ каноническую точку — `bash bootstrap.sh` (новый): fail-closed проверки (секреты PFS, maintenance-lock, venv/зависимости, непустая БД, контрольный импорт `app.main`) → `export MODULCONTROL_LIVE_MODE="${MODULCONTROL_LIVE_MODE-1}"` → `exec uvicorn`. Ручной спавн uvicorn вне bootstrap ЗАПРЕЩЁН (обход G-1).

**Шаг 6. Post-start проверки (все read-only, ~2 мин)**
```bash
NEWPID=$(ps -ef | grep '[u]vicorn app.main:app' | awk '{print $2}' | head -1)
ps -o pid,lstart,cmd -p $NEWPID           # команда = spec supervisor'а (без --reload)
curl -s -m 5 http://127.0.0.1:3010/health # HEALTHY, все компоненты OK
tail -n 40 /home/z/my-project/mini-services/modulcontrol-backend/supervisor.log
# ОБЯЗАТЕЛЬНО: строка "[mc-bootstrap] live storage permission: MODULCONTROL_LIVE_MODE='1'"
#   — уникальный признак НОВОГО bootstrap (старый её не пишет) + строки fail-closed проверок (секреты, БД, импорт)
grep -c MODULCONTROL_LIVE_MODE /proc/$NEWPID/environ   # ≥ 1 (имя переменной в окружении; значение не выводить)
```
Плюс, в течение первого тика воркера (≈1 мин): read-only SQL `SELECT value FROM system_status WHERE key='maintenance'` → ожидание `OK` (G-1-разрешение дошло до maintenance-контура); read-only канон-сверка (PO-2025-0192 753340 / 6×763340 / D-10; ACTUAL 82 000; АКТ-2025-0044 502 250) — значения должны совпасть с итоговым аудитом (раздел 6 того отчёта).

**Шаг 7. Условия немедленного отката (любое из):** `/health` не HEALTHY в течение 150 с; повторные FATAL в supervisor.log (секреты/venv/БД); `REFUSED_NO_LIVE_PERMISSION` в `system_status['maintenance']` при флаге='1'; ошибки бизнес-API на read-only запросах; `PRAGMA integrity_check` ≠ ok; неконтролируемый рост/удаление в `data/backups`/`offsite-backups`.

**Шаг 8. Ожидаемое штатное поведение после старта** (паритет с текущей версией): lifespan — идемпотентные init_db/sync_rbac/seed_if_empty (no-op на непустой БД); первый тик воркера — daily maintenance (backup → верификация → retention → offsite → rotation) с выданным разрешением и persistent-статусом.

**Шаг 9. Точный откат (исполняется только при условии шага 7)**
```bash
NEWPID=$(ps -ef | grep '[u]vicorn app.main:app' | awk '{print $2}' | head -1)
[ -n "$NEWPID" ] && kill $NEWPID; sleep 3
cd /home/z/my-project/mini-services/modulcontrol-backend
tar -xpf /tmp/g1-rollback-$TS/live-before-g1.tar          # вернуть 11 прежних файлов поверх
rm -f app/services/storage_guard.py tests/storage_isolation.py tests/regression_storage_isolation.py  # удалить 3 новых
# (эквивалент: git checkout -- <11 файлов> ; rm <3 новых>; либо извлечь из /home/sync/repo.tar)
curl -m 180 -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:3000/api/mc/system/status  # self-heal на прежнем коде
tail -n 40 supervisor.log   # в свежем хвосте НЕ должно быть "live storage permission"; /health → HEALTHY
grep -c MODULCONTROL_LIVE_MODE /proc/<новый PID>/environ   # 0 — флага нет (pre-G-1, как сейчас)
```
БД при откате не трогается (штатная проверенная копия `live-modulcontrol-db-20261016-final-audit.db`, SHA `c3e706fb…`, доступна при доказанной деградации — отдельная процедура раздела 7.2 итогового аудита).

---

## 5. Ограничения (итоговый перечень, без изменений по существу)

| # | Ограничение | Влияние на активацию |
|---|---|---|
| 1 | Полная архивная валидация кандидата: `INVALID` — единственная причина: секрет-политика исключения `.env` (раздел 2) | нет для способа «14 файлов»; документированное ограничение полной архивной валидации |
| 2 | Историческая вечерняя версия не восстановлена побайтово; платформенный снимок ~04:13 UTC не получен | нет (поведение полностью покрыто регрессией; откат не зависит) |
| 3 | F.8 (`e2e_p1_10` 10/12) — pre-existing, независим от G-1 | нет |
| 4 | Формальная атомарность 14-файлового переключения штатными средствами недостижима (нет переключателя спавна) | компенсировано: спавн исключён при живом backend + смесь безопасна по построению + окно < 1 с + SHA-сверка до запуска (раздел 3.4) |
| 5 | Корневой платформенный `.env` существует (создан при boot 05:59 UTC) — уточнение формулировки прошлого отчёта; backend его не читает, переносом не затрагивается | нет |

---

## 6. Список выполненных действий в этом цикле

**Read-only:** пересчёт SHA-256 кандидата; `tar -tf`/`tar -tvf` (состав/права членов); чтение кода (`scripts/recovery/repo_tar_tool.py` полностью, `src/lib/backend-supervisor.ts`, `src/instrumentation.ts`, `src/app/api/mc/[...path]/route.ts`, `bootstrap.sh` живой + diff с кандидатным, `app/core/config.py`, `package.json` backend, grep boot-цепочек и импортов `storage_guard`); `repo_tar_tool.py validate --no-live` (tempdir в /tmp, exit 2); `ls`/`stat` (`.env` корневой/бэкендовый, PFS наличие+права — значения секретов не читались и не выводились); `git status`/`git ls-files`; SHA-256 живых и целевых 14 файлов; `ps -p 1170`; `curl GET /health`; `df` (единая ФС); чтение манифеста кандидата (`exclusions_note`) и итогового отчёта аудита.

**Изменяющие (вне живого дерева и живых процессов):** JSON-отчёт валидатора в `/tmp/g1-closure-validate-20261016.json`; настоящий отчёт (workspace `docs/` + долговечная копия в `reports/`); запись worklog.

**НЕ выполнялись (запрещены):** активация G-1; остановка/перезапуск процессов; изменения живой БД/данных; миграции; замена `/home/sync/repo.tar` или кандидата; изменения `.env`/секретов/PFS; перенос 14 файлов; удаление чего-либо. Живой процесс PID 1170 (старт 06:00:28) не прерывался — подтверждён до и после проверок; `/health` HEALTHY на всём протяжении цикла.

---

*Метод: только фактические выводы и код; повторных тестов не было (код кандидата не менялся с 12:28:20 UTC — доказано в итоговом аудите); различение трёх объектов (рабочий каталог / архив / работающий процесс) сохранено; секреты не читались и не выводились.*

**ПУБЛИКАЦИЯ ОТЧЁТА. ОСТАНОВКА. Активация G-1 — только по отдельному явному разрешению владельца (процедура — раздел 4).**
