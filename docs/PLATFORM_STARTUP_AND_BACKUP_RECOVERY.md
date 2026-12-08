# MODULCONTROL — Platform Startup & Backup Recovery Runbook

Единый документ по устойчивому запуску и восстановлению резервных копий.
Создан задачей «STARTUP RESILIENCE & BACKUP RECOVERY HARDENING» 11.10.2026
после двух подтверждённых инцидентов этого дня:

1. **Инцидент запуска (утро/день 11.10):** рестарт песочницы сбросил pip-пакеты
   `/home/z/.venv`; загрузочная цепочка запустила uvicorn напрямую (минуя
   self-healing), воркер упал на `ModuleNotFoundError: sqlalchemy`, а «живой»
   reloader-процесс без порта создал видимость запуска → «Ошибка backend» в UI.
2. **Инцидент бэкапа (07:56 11.10):** root `.db`-бэкап 07:56 (2.7 МБ) оказался
   **schema-only пустой БД** (124 таблицы, 0 строк бизнес-данных, integrity ok),
   и `copy_offsite` закопировал её в offsite как «свежую копию» — без проверки
   содержимого это не обнаруживается (hash/integrity ≠ полнота).

---

## 1. Каноническая цепочка запуска

```
Платформа (boot / Preview)
  └─ .zscripts/dev.sh
       ├─ bun install; bun run db:push          (frontend/Prisma)
       ├─ bun run dev                            → next dev :3000
       │    └─ src/instrumentation.ts (register, +500ms)
       │         └─ ensureBackend()  →  spawn bash bootstrap.sh   (detached потомок next-server)
       └─ для каждого mini-services/*/package.json с "dev":
            └─ bun run dev
                 └─ mini-services/modulcontrol-backend/package.json:
                    DATABASE_URL=… bash bootstrap.sh --host 127.0.0.1 --port 3010 --reload
```

**Все entrypoint'ы приводят к единому `mini-services/modulcontrol-backend/bootstrap.sh`:**

| Entrypoint | Как вызывает |
|---|---|
| `.zscripts/dev.sh` (загрузка платформы) | через `package.json "dev"` → `bash bootstrap.sh --port 3010 --reload` |
| `src/lib/backend-supervisor.ts` (self-heal по запросу `/api/mc/**` или при старте сервера) | `spawn("bash", [bootstrap.sh, --host, 127.0.0.1, --port, 3010, --timeout-graceful-shutdown, 15], {detached})` — без `--reload`; спецификация — экспорт `getSpawnSpec()` |
| `mini-services/modulcontrol-backend/start.sh` (ручной запуск) | `exec bash ./bootstrap.sh --port 3010 --reload --timeout-graceful-shutdown 15` |
| `.zscripts/start.sh` (production-упаковка, `/app/...`) | вне песочницы; не менялся (использует собранный python-runtime) |

Схема постоянства процесса сохранена: **Next.js → supervisor → detached-потомок
next-server** — только такие процессы переживают reaper песочницы. Процессы из
shell-сессий убиваются между tool-call'ами (доказано неоднократно, §15.7
FINANCIAL_CANON_IMPLEMENTATION.md).

## 2. Что делает bootstrap.sh (точный механизм)

Последовательно, с явным FATAL (exit 10) при любой неудаче — ложный статус
«работающего сервера» невозможен (нет ни reloader с мёртвым worker, ни порта):

1. **Санитизация `DATABASE_URL`** — в песочнице имя `DATABASE_URL` глобально
   занято Prisma (`file:/home/z/my-project/db/custom.db` — БД Next.js-стороны).
   Не-sqlite ambient значение замещается каноническим sqlite-URL сервиса с
   WARNING (sqlite-URL от вызывающего — уважается).
2. **Lock** — `flock` на соседний файл `$VENV_DIR.lock` ДО любых манипуляций с
   venv (иначе два одновременных холодных запуска оба создают venv — поймано
   тестом T9). Повторный запуск ждёт до 900с и убеждается, что всё готово.
3. **Интерпретатор** — только `$MC_VENV_DIR/bin/python3` (по умолчанию
   `/home/z/.venv`). Отсутствует → восстановление: `uv venv --seed` (системный
   python 3.13 собран без ensurepip) → fallback `python3 -m venv`. Проверка
   принадлежности: `sys.prefix` (realpath) == venv — случайное окружение
   (симлинк мимо venv) НЕ принимается молча.
4. **Зависимости** — контрольные импорты
   `sqlalchemy,aiosqlite,uvicorn,pydantic_settings,multipart,openpyxl,docx,pypdf,jwt,httpx`;
   если недоступны → `pip install -r requirements.txt` (версии закреплены `==`,
   без обновлений) → повторные импорты + `pip check`. Установка выполняется
   ОДИН раз при создании процесса backend — не на каждый HTTP-запрос.
5. **БД** — для sqlite-URL файл должен существовать и быть не пустым (0 байт
   = FATAL). Защита от подъёма backend на новой пустой БД вместо существующей.
6. **Импорт приложения** — `import app.main` (тот же импорт, что делает
   uvicorn): падение = FATAL с traceback.
7. **exec uvicorn** с аргументами вызывающего.

## 3. Диагностика ошибок запуска

| Признак | Причина | Где смотреть |
|---|---|---|
| UI: «Ошибка backend», :3010 не слушается, процесс uvicorn есть | bootstrap упал ДО exec | `mini-services/modulcontrol-backend/supervisor.log` (строки `[mc-bootstrap] FATAL: …`) |
| `FATAL: pip install завершился ошибкой` | сеть/индекс/конфликт версий | тот же лог; повторный запрос через `/api/mc/**` повторяет попытку (guard сбрасывается через 5с) |
| `FATAL: интерпретатор … не принадлежит venv` | venv сломан/подменён | удалить venv-каталог — bootstrap создаст заново (`uv venv --seed`) |
| `FATAL: БД отсутствует/пустая` | неверный DATABASE_URL или потеря БД | НЕ запускать seed/migrate! см. §7 восстановления |
| `ImportError: greenlet` / `email-validator` | устаревший requirements | исправлено 11.10: `sqlalchemy[asyncio]`, email-validator — прямые зависимости |
| Холодный старт ~1–2 мин | bootstrap ставит пакеты | норма; SPAWN_TIMEOUT supervisor = 150с, запросы делят один promise |

Ручная проверка окружения без запуска сервера:
```bash
cd mini-services/modulcontrol-backend
MC_BOOTSTRAP_DRY_RUN=1 MC_BOOTSTRAP_SKIP_DB_CHECK=1 bash bootstrap.sh --port 3010
```

## 4. Действующая БД и окружение

- **Живая БД:** `/home/z/my-project/mini-services/modulcontrol-backend/data/modulcontrol.db`
  (SQLite, ~190 МБ, 124 таблицы; `integrity_check ok`).
- **Python:** `/home/z/.venv/bin/python3` → CPython 3.12.14 (uv-managed);
  версии зависимостей закреплены в `requirements.txt` (proven-набор 11.10.2026).
- ВАЖНО: восстановление зависимостей — ТОЛЬКО `pip install -r requirements.txt`
  в app-venv. Не обновлять пакеты, не трогать системный Python, не запускать
  seed/migrate для «починки».

## 5. Backup workflow (штатный)

Ежедневная задача воркера `run_daily_maintenance()` (первый тик после старта
воркера + не чаще интервала):

```
create_full_backup("daily")     → data/backups/full/modulcontrol-full-<ts>/
                                  {database.db (SQLite backup API), storage.tar.gz, manifest.json}
verify_full_backup()            → sha по манифесту + integrity + orphan-проверки
full_retention(keep=2)          → слоты keep занимают ПРОВЕРЕННЫЕ копии; непроверяемые
                                  вне keep-set удаляются; если проверенных нет — ничего не удаляется
copy_offsite()                  → offsite-копия последней ПРОВЕРЕННОЙ копии; статусы
                                  BACKUP_OK / BACKUP_STALE (age>48ч) / BACKUP_INVALID
rotate_logs()                   → copytruncate dev.log при >100 МБ
```

Правила харденинга (реализованы и покрыты тестами):
- **Источник offsite** — проверенный full backup (sha+integrity+непустое ядро
  данных); fallback — root `.db` штатного имени, прошедший ту же проверку.
  Schema-only/битые кандидаты отбраковываются (регресс-тест B14 = инцидент 07:56).
- **Имя offsite-копии** — timestamp полного бэкапа (`modulcontrol-<ts>.db`),
  рядом `.manifest.json` (sha, источник, counts, baseline_id, статус).
- **Ретенция** (full/root/offsite, keep=2/3/2 — НЕ менялись): keep-слоты
  заполняют проверенные копии; при отсутствии проверенных — НИЧЕГО не удаляется.
- **Отказоустойчивость**: нехватка места (min 512 МБ) или нечитаемый источник →
  отказ БЕЗ удаления и без имитации успеха; копирование атомарное (.partial →
  os.replace) с sha-сверкой и проверкой содержимого после копирования.
- Нестандартные имена (`modulcontrol-fake-*.db` — мусор старых тестов)
  исключены из отбора/ретенции и не удаляются молча.

### Проверка полноты и пригодности копии

```bash
cd mini-services/modulcontrol-backend
python3 - <<'EOF'
from app.services import backup_verifier as bv
import json
baseline = json.load(open("data/backups/business-baseline.json"))
print(bv.verify_backup_file("<путь/к/копии.db>", baseline=baseline, max_age_hours=48))
EOF
```

Статусы: `BACKUP_OK` / `BACKUP_STALE` (содержимо-годная, старше 48ч) /
`BACKUP_INVALID`. Проверяется: открытие (mode=ro&immutable — без записей),
`integrity_check`, наличие ядра бизнес-таблиц, непустота ядра, размер
(≥10 МБ — schema-only ≈ 2.7 МБ), точное соответствие счетчиков базлайну.

**Базлайн** `data/backups/business-baseline.json` (id `business-baseline-20261011`):
счетчики 10 бизнес-таблиц + финансовые контрольные значения
(PO-2025-0192 total 753340 / items 763340; costs ACTUAL 82 000 + COMMITTED
753 340; revenues ACTUAL 1 002 500; acts 502 250). Перегенерировать ПОСЛЕ
легитимного изменения бизнес-данных (read-only скрипт из истории задач;
никогда — ради «подгонки» под битую копию).

## 6. Восстановление БД — только в отдельный временный каталог

```bash
# P1.6-4: изолированное восстановление DB+FILES (никогда не трогает живые пути)
cd mini-services/modulcontrol-backend
python3 -c "
from app.services.maintenance_service import restore_full_backup
print(restore_full_backup('data/backups/full/modulcontrol-full-<ts>', '/tmp/mc-restore-check'))
"
# затем: verifier по /tmp/mc-restore-check/database.db против базлайна
```

**Запрещено до подтверждения целостности (integrity ok + базлайн + финансовые
контрольные значения):** замена живого файла БД, миграции, seed, очистка,
запуск backend на восстановленном файле как на живом. Порядок замены живой БД —
только отдельным решением владельца (scripts/restore_db.sh делает safety-копию,
но в этой сессии не выполнялся).

## 7. Что где переживает рестарт песочницы (факты)

| Место | Переживает boot | Доказательство |
|---|---|---|
| `/home/z/my-project/**` (рабочее дерево) | ВОССТАНАВЛИВАЕТСЯ из repo.tar | start.sh: если /home/sync/repo.tar есть — УДАЛЯЕТ всё в my-project (кроме mount upload) и распаковывает tar (проверено по исходнику /start.sh + составу tar 17:05 11.10). «Переживание» 17:27 11.10 = файлы были ВНУТРИ tar. Всё, чего нет в tar на момент остановки, теряется |
| `/home/z/.venv` (пакеты) | ЧАСТИЧНО/НЕТ | 11.10: uvicorn/fastapi остались, sqlalchemy/aiosqlite и др. исчезли → bootstrap восстанавливает |
| `/home/z/*` вне my-project (напр. guard-каталоги) | НЕТ | `/home/z/backup-guard-20261011/` исчез при рестарте 17:27 |
| `/home/sync/**` (платформенный том) | ДА (evidenced) | `/home/sync/repo.tar` существует с 09.10, обновлён платформой 11.10 17:05; точка монтирования (mtime 1970). **Окончательное подтверждение — после следующего рестарта** |
| `/tmp/**` | НЕТ | — |

**Guard-копия вне зон ротации:** `/home/sync/modulcontrol-guard/` —
`modulcontrol-20261011-174024.db` (BACKUP_OK, sha = источнику, 190 МБ) +
storage.tar.gz + манифесты + базлайн. Создана аддитивно; ничего не удалено.
Рекомендация после первого подтверждения персистентности `/home/sync`:
`MC_BACKUP_OFFSITE_DIR=/home/sync/modulcontrol-offsite` (настройка уже
поддерживается кодом через `settings.backup_offsite_dir`).

**Ограничение инфраструктуры (честно):** независимое от песочницы внешнее
хранилище (S3/rsync-target) недоступно из окружения; `/home/sync` —
платформенный том с доказанной (наблюдаемой) персистентностью, но финальное
доказательство даст только следующий рестарт платформы.

## 8. Тесты (фактические результаты прогонов 11.10.2026)

**A. `tests/bootstrap_selftest.sh` — ИТОГ: PASS=17 FAIL=0**
(временный каталог `/tmp/mc-boot-tests-tHIX0W`; изоляция: temp venv/temp sqlite)

- T1 готовое окружение → проверки пройдены, DRY_RUN (exec uvicorn не выполнялся)
- T2 полный self-heal: venv создан bootstrap'ом (uv venv --seed), зависимости
  восстановлены из requirements.txt, импорты OK
- T3 pip install падает (несуществующий пакет) → FATAL, без имитации успеха
- T4 установка прошла, импорты недоступны → FATAL «критичные импорты по-прежнему недоступны»
- T5 БД отсутствует → FATAL; файл НЕ создан bootstrap'ом
- T6 БД 0 байт → FATAL «БД пустая»
- T7 валидная временная БД → OK
- T8 bin/python3 — симлинк мимо venv → FATAL «не принадлежит venv» (не молча)
- T9 два параллельных bootstrap → оба exit 0; установку выполнил РОВНО ОДИН
  процесс (flock); venv консистентен (pip check)
- T10 wiring: getSpawnSpec = `bash bootstrap.sh --port 3010` без --reload;
  ensureBackend при живом backend → true (спавна нет, дубль не создан)

**B. `tests/backup_selftest.py` — ИТОГ: PASS=25 FAIL=0**
(временные каталоги `/tmp/mc-backup-tests-*`; изоляция self-check S1: в тесте
нет ссылок на живую БД/реальные каталоги; все copy_offsite/retention — с
явными temp-путями)

- S1 изоляция подтверждена
- B1 корректная копия → BACKUP_OK (integrity + счетчики = базлайн)
- B2 усечённый sqlite → BACKUP_INVALID
- B3 schema-only пустая БД (инцидент 07:56) → BACKUP_INVALID, несмотря на integrity ok
- B4 full с битым sha в манифесте → отбракован → fallback на проверенный root .db
- B5 старая содержимо-годная копия → BACKUP_STALE
- B6 отсутствующий offsite-каталог → создан, копия из проверенного full backup + манифест
- B7 нехватка места → BACKUP_INVALID с диагностикой; существующие копии не тронуты
- B8 источник нечитаем → BACKUP_INVALID, ничего не скопировано/не удалено
- B9 слот keep заняла проверенная копия; schema-only мусор удалён
- B10 ротация 3→2 удаляет старейшую проверенную
- B11 «восстановленная» копия сверена с базлайном
- B12 offsite keep=2: прежняя проверенная осталась, junk удалён, новая на месте
- B13 fake-файлы игнорируются ротацией, не удаляются молча
- B14 РЕГРЕСС ИНЦИДЕНТА 07:56: schema-only root .db новее по mtime — источник =
  проверенный full backup

**Проверено на реальных данных (read-only):** full-174024 → BACKUP_OK против
базлайна; full-151209 → BACKUP_OK; root 20261007 → контентно устарела (базлайн
расходится — корректно); root 075649 (инцидентный) → BACKUP_INVALID фильтром
размера. Guard-копия `/home/sync/modulcontrol-guard/` → BACKUP_OK (sha=источнику).

## 9. Проверено статически / ограничено платформой

- **Статически (без запуска):** повторный спавн supervisor после неудачной
  попытки (guard `__mcBackendEnsure` сбрасывается через 5с → следующий запрос
  повторяет ensureBackend); защита от второго сервера (flock bootstrap +
  bind-конфликт uvicorn) — live-тест требовал бы остановки backend (запрещено).
- **Ограничено платформой:** финальное доказательство персистентности
  `/home/sync` и полного цикла «рестарт → bootstrap → восстановление» —
  следующий реальный рестарт песочницы (только по решению владельца; в этой
  задаче стек не перезапускался).
- Не выполнено и не требуется в этой задаче: реальная ротация/offsite-копия
  штатным планировщиком (первый запуск произойдёт на следующем daily-тике уже
  с новым кодом).

## 10. Изменённые файлы (11.10.2026)

- `mini-services/modulcontrol-backend/bootstrap.sh` — НОВЫЙ, единая точка запуска
- `mini-services/modulcontrol-backend/start.sh` — thin-wrapper → bootstrap
- `mini-services/modulcontrol-backend/package.json` — dev → bootstrap
- `src/lib/backend-supervisor.ts` — spawn через bootstrap; `getSpawnSpec()`;
  SPAWN_TIMEOUT 30с→150с (холодное восстановление)
- `mini-services/modulcontrol-backend/requirements.txt` — закреплены proven-версии;
  `sqlalchemy[asyncio]`; добавлен email-validator (был случайным транзитивным)
- `app/services/backup_verifier.py` — НОВЫЙ, проверка копий по содержимому
- `app/services/maintenance_service.py` — copy_offsite/retention харденинг,
  верификация в daily-цепочке
- `data/backups/business-baseline.json` — НОВЫЙ, базлайн (read-only генерация)
- `tests/bootstrap_selftest.sh`, `tests/backup_selftest.py` — НОВЫЕ, изолированные тесты
- `/home/sync/modulcontrol-guard/**` — НОВЫЙ, защитная копия вне зон ротации

Текущий работающий стек не перезапускался; изменения подхватятся при следующем
штатном старте backend.

## 11. Контролируемый рестарт 12.10.2026 — guard-артефакты и чек-лист

Перед единственным санкционированным владельцем рестартом песочницы создан
защитный каталог (вне зон ротации, на платформенном томе):

**`/home/sync/modulcontrol-restart-guard-20261012/`**

| Артефакт | Содержимое / верификация |
|---|---|
| `sources/modulcontrol-git-bundle-20261012.bundle` | `git bundle --all`; verify: complete history; HEAD=main=`d1f23fc8` |
| `sources/working-tree-snapshot-20261012.tar.gz` | снапшот рабочего дерева (без node_modules/.next/.git/данных); ключевые файлы SHA-256 = рабочим; рекурсивный diff пуст |
| `sources/working-tree-vs-HEAD-20261012.patch` | diff дерева к HEAD (правки runbook/worklog от 12.10); runtime-БД исключена |
| `sources/revision-info-20261012.txt` | HEAD, ветка, git status, примечания восстановления |
| `sources/MANIFEST.json` | SHA-256 всех артефактов + key_files_sha256 |
| `db/modulcontrol-20261012-041839.db` | SQLite Backup API (источник mode=ro); 194 875 392 байт = 100.0000% источника; integrity ok; 124 таблицы; счётчики = базлайну; НЕ schema-only; канон подтверждён |
| `db/…041839.db.manifest.json` | дата, размер, SHA-256, integrity, канон, происхождение |
| `logs/service-state-pre-restart.txt` | PID/PPID цепочки, /health, листенеры, env uvicorn, хвост supervisor.log |
| `RECOVERY-PLAN.txt` | чек-лист пост-рестарт проверки + процедура восстановления исходников (без git reset) |

Вторая независимая валидированная копия: `/home/sync/modulcontrol-guard/modulcontrol-20261011-174024.db`
(BACKUP_OK; sha/размер сходятся с манифестом; integrity ok; канон подтверждён 12.10.2026).

**Факты о `/home/sync/repo.tar` (11.10 17:05) — для восстановления НЕ годится:**
внутри git HEAD=`1ba5e457` (позади `d1f23fc`); dev-скрипт мини-сервиса — прямой
uvicorn (обход bootstrap); `bootstrap.sh`, `backup_verifier.py`, `tests/`,
runbook в архиве отсутствуют. Экстракция repo.tar поверх дерева при рестарте
НЕ подтверждена и НЕ исключена — после рестарта сверять `git rev-parse HEAD`
с `d1f23fc8`; при откате — восстановление по `RECOVERY-PLAN.txt` §4.

**Пост-рестарт чек-лист (кратко; полный — в RECOVERY-PLAN.txt §3):**
1. `git rev-parse HEAD` = `d1f23fc8…` (или восстановить по §4), `git status` чист.
2. supervisor.log: старт backend через `[mc-bootstrap]`; venv восстановлен из
   requirements.txt (пустой venv после рестарта — штатно); строка
   «БД: …/data/modulcontrol.db (~195 МБ)» — НЕ db/custom.db (24 КБ, Prisma).
3. `/health` → HEALTHY; uvicorn — потомок next-server с каноническим DATABASE_URL.
4. Read-only сверка счётчиков таблиц с `business-baseline.json` и канона
   PO-2025-0192 (753340/763340/Δ10000; costs ACTUAL 82000 демо-проекта; acts
   502250; revenues ACTUAL 1002500) + API-проверки финансовых страниц.
5. Backup-механизм: `/health` BACKUP=OK; новые копии по проверенному источнику;
   копии guard в `/home/sync` нетронуты; retention/offsite не запускать вручную.
6. Изменение runbook/worklog после bundle — фиксировать в patch/снапшоте guard
   (перегенерация), чтобы артефакты соответствовали финальному дереву.

**Дополнение 12.10 (наблюдение):** кнопка перезагрузки в тулбаре панели
Preview перезагружает только iframe предпросмотра — контейнер НЕ перезапускается
(uptime непрерывен, PID неизменны). Реальный рестарт = пересоздание контейнера
при новом открытии сессии (tini → /start.sh). После ходов агента платформа
делает авто-коммиты (subject = UUID): `d1f23fc` → `37aa476` (правки runbook/
worklog); критерий сохранности кода после рестарта — совпадение key_files_sha256
из `/home/sync/modulcontrol-restart-guard-20261012/sources/MANIFEST.json` и
наличие цепочки `d1f23fc`→`37aa476` в истории, а не фиксированный HEAD.
Закрытие сайта/браузерной сессии и повторный вход в проект контейнер также НЕ
пересоздают (проверено 12.10 ~07:33: PID 1 tini — тот же старт 11.10 17:25:39):
песочница живёт на стороне платформы независимо от браузера. Пересоздание
наблюдается при инициации новой сессии платформой (как 11.10 17:25).

## 12. Механика контролируемого рестарта 12.10 (факты из /start.sh и пробы)

- repo.tar — pre-stop снапшот платформы (prestop.py, root-only /app): пишется при
  платформенной остановке песочницы; при буте start.sh удаляет всё в my-project
  (кроме mount upload) и распаковывает tar. repo.tar 17:05 11.10 содержал БД
  2,9 МБ (113 таблиц, 2 orgs — старый срез; канон PO/acts/revenues в нём есть).
- /home/z/my-project лежит на overlay rootfs контейнера (не mount); /home/sync —
  ossfs, пережила пересоздание 17:25 11.10 (repo.tar существовал до и после).
- FC пересоздаёт инстанс при SIGTERM/unhealthy (инцидент boot-loop 2026-06-09 в
  комментариях /start.sh). При буте: .env перезаписывается, git без .git в tar
  инициализируется заново (init/add/commit с таймаутами 60s), dev.sh → bun
  install → db:push → next dev → mini-services.
- Перед агент-инициированным рестартом 12.10 собран СВЕЖИЙ repo.tar (зеркало
  состава prestop: без node_modules/skills/.next/.git/tool-results/data-backups;
  БД внутри — консистентная копия SQLite Backup API через tar --transform).
  Прежний tar сохранён: /home/sync/repo.tar.backup-20261012-<ts>.tar.
  Полная git-история — в bundle v2 на /home/sync (в tar .git не включён
  сознательно: 195 МБ blob'ов БД замедлили бы бут в бюджете FC 120s).

## 13. Штатная активация backend 12.10.2026 19:18 UTC — контролируемый рестарт только backend (факты)

Первое применение задокументированного механизма обновления кода при работающем Next.js:

- Способ: `kill -TERM <uvicorn>` (graceful, штатный `--timeout-graceful-shutdown 15`) →
  self-heal backend-supervisor (первый же запрос через прокси `/api/mc/**` получает 502 →
  `ensureBackend()` → spawn `bootstrap.sh`) → uvicorn загружает актуальные исходники.
  Старый PID 1263 (старт 17:11) завершился за 2 с; новый PID 7834 HEALTHY 7/7 через ~1 с.
  Frontend (next-server PID 1110) НЕ перезапускался; SSE-клиенты переподключились штатно.
- Что создалось штатно при старте: таблица `project_truth_conflict_resolutions` (create_all,
  таблиц 124 → 125) и аддитивный UNIQUE-индекс `ux_truth_snapshots_org_project_version`
  (run_migrations, `CREATE UNIQUE INDEX IF NOT EXISTS`; таблица снимков была пуста — 0 строк).
- Защита перед активацией: `/home/sync/modulcontrol-pre-activation-20261012-191540/`
  (git bundle полного HEAD a376005, патч незакоммиченных фиксов, полная копия БД через
  SQLite Backup API с integrity ok и каноном PO-2025-0192 753340/763340 + manual 82000,
  MANIFEST.json с SHA-256, RECOVERY-NOTE.txt с процедурой отката). Прежние guard-каталоги
  не изменялись и не перезаписывались.
- Пост-проверки: новые маршруты `/truth/snapshots|traceability|conflicts/*/resolve` отвечают
  401 без токена (код загружен, до активации — 404); `GET /truth` ×2 + `GET /truth/snapshots`
  + `GET /truth/traceability` на живом проекте → 0 снимков / 0 аудита / 0 событий (GET-чистота);
  сверка БД с копией pre-activation: все бизнес-счётчики Δ=0; из дельт — только
  11 × `issue/OCCURRENCE/RULE` (периодический прогон rule engine при старте) и +1 security_log
  (авторизация). Финансовый канон не изменён (D-10 активен: 753340 / 763340 / Δ−10000).

## 14. Контрольная точка 20261013-095245 — POST-CHANGE RECOVERY CHECKPOINT (RFQ TRACEABILITY HARDENING II)

Задача: безопасно зафиксировать состояние после цикла RFQ TRACEABILITY HARDENING II
(до обновления `/home/sync/repo.tar` архив 12.10 07:42 отставал от кода на 4 цикла:
TRUTH-FINALIZATION, ATTENTION-CENTER, RFQ-TRACE-1, RFQ-TRACE-2 — все их файлы
в архиве отсутствовали, а БД внутри была срезом 12.10 04:18, 194,9 МБ).

### 14.1 Состояние на момент фиксации (без рестартов)

- Git: `main` = `409e371` (полная цепочка a376005 → 9a4bafc → bc6f765 → 1591178 → 409e371);
  рабочее дерево чисто по исходникам; модифицирован только runtime-файл БД
  (в патч не включён), untracked — `tool-results/` (мусор, исключён).
- Backend PID 25856 (старт 13.10 08:19) обслуживает исходники этого дерева —
  в живом OpenAPI 257 путей, включая все маршруты HARDENING II;
  frontend PID 1110 (:3000); `/health` HEALTHY 7/7, BACKUP OK.
- Живая БД 218,5 МБ, 128 таблиц; таблицы HARDENING II созданы create_all, 0 строк;
  канон PO-2025-0192: 753 340 / Σ позиций 763 340 / Δ 10 000 — не тронут (D-10 активен);
  финансовые референсы демо-проекта PRJ-2025-0031: costs ACTUAL 82 000 / COMMITTED 753 340,
  revenues ACTUAL 1 002 500, acts 502 250. `quote_readiness_policy` = WARN (не менялся).

### 14.2 Инцидент, обнаруженный и устранённый в цикле: потерянный business-baseline.json

`data/backups/business-baseline.json` ОТСУТСТВОВАЛ в живой системе — файл не попал
в repo.tar 12.10 (состав исключал `data/backups` целиком) и был потерян при буте
12.10 17:25. Жёсткая проверка счётчиков (`verify_backup_file` с базлайном) деградировала
до мягкой (offsite работал без базлайна, т.к. `copy_offsite(baseline_path=None)`).
Файл восстановлен из guard-копии `/home/sync/modulcontrol-guard/business-baseline.json`
(базлайн business-baseline-20261011; все 10 счётчиков и финансовые референсы сверены
с живой копией — полное совпадение). Урок: базлайн ДОЛЖЕН входить в recovery archive.

### 14.3 Контрольная точка `/home/sync/modulcontrol-checkpoint-20261013-095245/`

| Артефакт | Верификация |
|---|---|
| `sources/modulcontrol-git-bundle-20261013-095245.bundle` (45 205 894 B, sha256 `e13a2ca5…7f1ac98f2`) | `git bundle verify` — complete history; тест-клон: все ключевые файлы 4 циклов на месте, sha ключевых файлов = рабочему дереву; БД-блоб HEAD: integrity ok, канон 753340/763340/Δ10000 |
| `sources/working-tree-snapshot-20261013-095245.tar.gz` (2 МБ, 568 элементов / 471 файл) | только исходники; без node_modules/.next/.git/skills/tool-results/upload/dev.log/offsite-backups/данных backend/runtime-логов; все 471 файл сверены sha256 с живым деревом (ALL-MATCH) |
| `sources/working-tree-vs-HEAD-20261013-095245.patch` | единственное незакоммиченное изменение — документация (добавление §14 в этот runbook); изменений кода нет; runtime-БД исключена |
| `sources/revision-info-20261013-095245.txt` | HEAD/история/состояние стека |
| `sources/MANIFEST.json` | sha256 всех артефактов + ключевых файлов кода |
| `db/modulcontrol-20261013-095245.db` (218 509 312 B, sha256 `76c0e40f…26df47053`) + `.manifest.json` | SQLite Backup API (источник mode=ro); integrity ok; 128 таблиц; verify_backup_file → **BACKUP_OK** (все счётчики = базлайну); канон подтверждён |

Полные sha256 — в `sources/MANIFEST.json` контрольной точки.

### 14.4 Обновление активного recovery archive `/home/sync/repo.tar`

Механизм (§12): при буте с существующим repo.tar start.sh удаляет всё в my-project
(кроме mount upload) и распаковывает tar; `.env` перезаписывается; skills ставятся
из официального образа; venv восстанавливает bootstrap.sh.

- Предыдущий архив сохранён как `/home/sync/repo.tar.backup-20261013-<utc-время замены>.tar`
  (точное имя и sha256 — в `sources/MANIFEST.json` контрольной точки, ключ `related`;
  прежний `repo.tar.backup-20261012-074205.tar` — не тронут).
- Новый архив собран зеркально составу 12.10 (то же исключение node_modules/
  skills/.next/.git/tool-results/upload/dev.log/tsconfig.tsbuildinfo/offsite-backups/
  data/backups/данных БД из дерева) + БД из контрольной точки консистентной копией +
  ОДНО сознательное отличие: `data/backups/business-baseline.json` ВКЛЮЧЁН
  (895 B) — устранение причины инцидента §14.2. Дополнительно исключены runtime-
  логи/PID, появившиеся после бута 12.10 (`.zscripts/dev.log`, `.zscripts/dev.pid`,
  `.zscripts/mini-service-modulcontrol-backend.log`, `supervisor.log` — в tar 12.10
  их ещё не было; механизм восстановления их не требует).
- Верификация до замены: состав (1047 элементов), присутствие всех файлов 4 циклов
  (truth_snapshot_service, attention_service, requirement_coverage_service,
  quote_readiness_service, regression-тесты, UI attention.tsx), sha256 БД внутри =
  контрольной точке, тест-распаковка в /tmp, канон БД из распаковки.
- Замена: сначала `cp` старого → backup, затем rename нового на `/home/sync/repo.tar`
  (ossfs; rename внутри тома — максимально близко к атомарной замене из доступных),
  после — контрольное чтение sha256 + tar -tf.

### 14.5 Ограничения и остаточные риски (честно)

- Документы, дописанные ПОСЛЕ сборки снапшота (этот раздел §14, worklog), входят в
  платформенный авто-коммит после хода агента — они не внутри tar-снапшота 095245,
  но попадут в repo.tar следующего цикла; критично только для документации, не для кода.
- repo.tar не содержит .git (сознательно, §12): полная история — в bundle'ах
  (/home/sync/checkpoint + restart-guard-20261012 + recovery-20261012).
- Если платформа остановится штатно, prestop перезапишет repo.tar срезом «на момент
  останова» (неизвестно, консистентно ли prestop копирует SQLite) — в этом сценарии
  наша контрольная точка 095245 остаётся эталоном для сверки.
- Финальное доказательство полного цикла «рестарт → бут из repo.tar → bootstrap →
  HEALTHY» даст только следующий реальный рестарт платформы (решение владельца).

## 15. RECOVERY DURABILITY & SECRET HYGIENE HARDENING (13.10.2026)

Задача: закрыть два риска после контрольной точки 095245 — (1) потеря актуального
кода/базлайна при штатном prestop-перезаписывании `/home/sync/repo.tar`;
(2) попадание секретов в repo.tar / bundle / Git history / recovery snapshots.

### 15.1 Механика prestop — установлено ПО АРТЕФАКТАМ (исходник недоступен)

- `/app` — root-only (700): `prestop.py` и `/app/main.py` НЕ читаются пользователем `z`.
  Механизм платформенный: прочитать или отредактировать его НЕЛЬЗЯ. Всё нижеследующее
  установлено по единственному артефакту, созданному самим prestop, — срезу 11.10
  17:05 (`/home/sync/repo.tar.backup-20261012-074205.tar`, 13 МБ, 1853 члена).
- ВКЛЮЧАЕТ: рабочее дерево (исходники, docs того времени, worklog.md), `.env`,
  `.git` целиком (объекты/refs/index/logs), `.zscripts/` (включая dev.pid),
  `db/custom.db` + `db/modulcontrol.db` (0 B), `data/modulcontrol.db` (RAW-копия
  файла, mtime сохранён), `data/storage/` (документы), `upload/extracted`,
  часть `tool-results/`.
- ИСКЛЮЧАЕТ (по факту отсутствия в срезе): node_modules, .next, skills,
  `data/backups/` (business-baseline.json отсутствовал!), `data/reports/`,
  `data/worker.lock`, runtime-логи (`*.log`).
- БД в срезе — RAW-файловая копия (не SQLite Backup API). В том экземпляре копия
  была консистентной (integrity ok, 113 таблиц, канон PO на месте), но при записи
  в БД в момент останова разрыв возможен — гарантий нет.
- Атомарность замены repo.tar и сохранение прежнего валидного архива при ошибке
  prestop — НЕИЗВЕСТНЫ (исходник закрыт). Считать неблагоприятный сценарий
  возможным.
- Урок из истории: HEAD prestop-среза 11.10 (`1ba5e457`) отсутствует в текущей
  истории — бут 12.10 17:11 шёл от агентского tar БЕЗ `.git`, git ре-инициализировался
  («Initial commit» `b097e1c`). `.git` переживает бут ТОЛЬКО если сидит в том tar,
  которым бутовались.

### 15.2 Новый инструмент: `scripts/recovery/repo_tar_tool.py` (stdlib-only)

- `validate --archive P [--no-live] [--json F]` → статус **VALID / STALE / INVALID**
  (exit 0/1/2): читаемость tar; обязательный состав (boot-файлы: package.json,
  bun.lock, prisma/schema.prisma, .zscripts/dev.sh, .env, instrumentation.ts,
  bootstrap.sh; все циклы: truth_snapshot/attention/requirement_coverage/
  quote_readiness/document_extractor/commercial/attention.tsx/commercial.tsx/
  regression_rfq_hardening2; БД; business-baseline.json; runbook); БД — ШТАТНАЯ
  проверка `backup_verifier.verify_sqlite_copy` (import по пути файла, без пакета
  app) + бизнес-канон PO-2025-0192 (753340 / 6×Σ763340 / Δ10000); baseline
  business-baseline-20261011; свежесть 20 код-файлов sha256 против живого дерева
  (расхождение → STALE). Не печатает содержимое .env (только имена переменных).
- `update --archive P` — формализация §14.4: сборка в /tmp (SQLite Backup API для
  БД, источник mode=ro) → полная валидация → backup прежнего архива (копия + сверка
  sha) → staging на целевой ФС + сверка sha → `os.replace` (rename в пределах тома)
  → контрольное чтение → MANIFEST рядом с архивом (`<archive>.MANIFEST.json`).
  ЛЮБОЙ отказ до/после замены оставляет прежний архив на месте (он всегда
  сохранён как `repo.tar.backup-<utc>.tar`). Активный архив НЕ пересоздавался —
  он уже VALID (см. §15.3); update готов к будущим циклам.
- `scan-secrets --archive P | --tree` — гигиена секретов БЕЗ вывода значений:
  кандидаты по именам (.env/*.pem/*.key/*secret*/…), имена переменных окружения
  с состоянием (empty/placeholder/local-path-no-creds/value-present-hidden),
  контент-сигналы (PEM/AWS/Slack/GitHub/пароли/строки подключения) — только
  путь+тип+счётчик, инвентаризация credential-колонок БД (имена+счётчики строк).
- Исключения при сборке (зеркало §14.4 + осознанные дополнения): сверху
  node_modules/.next/.git/skills/tool-results/upload/offsite-backups/dev.log/
  tsconfig.tsbuildinfo; плюс `data/worker.lock`, `data/reports/`,
  `data/backups/**` КРОМЕ business-baseline.json, `db/custom.db` (пересоздаётся
  db:push), `__pycache__`/`*.pyc`/`*.log`/`*.pid`. Дельта к составу 095245:
  −3 runtime-артефакта (worker.lock, orphan-отчёт, db/custom.db), +1 сам валидатор.

### 15.3 Проверки активного архива и секретов (13.10, без рестартов)

- `validate /home/sync/repo.tar` → **VALID**: 1047 членов (707 файлов), 0 пропусков
  обязательного состава, БД integrity ok / 128 таблиц / BACKUP_OK / канон D-10
  match, baseline `business-baseline-20261011`, свежесть 20/20 ALL-MATCH.
  sha256 архива не изменился с контрольной точки: `10d68fac…` (совпадает с
  MANIFEST 095245).
- Секреты (все проверки БЕЗ вывода значений):
  - `.env` (живое дерево, repo.tar, prestop-срез, снапшот 095245): единственная
    переменная `DATABASE_URL=file:…` (локальный путь) — реальных секретов НЕТ;
  - Git history: `.env` никогда не коммитился; в индексе нет pem/key/secret-имён;
    высокосигнальные паттерны (PEM/AWS/Slack/GitHub) — 0 во всех коммитах;
  - старый `.git` внутри prestop-среза (1102 объекта, линия `1ba5e457`, вне
    текущей истории) — сигналов нет;
  - offsite `storage.tar.gz` — только бизнес-документы (232 файла);
  - БД (живая и в архивах): `users.password_hash` ×16 (хэши), `users.mfa_secret`
    ×1 (Fernet-шифроблоб), `webhook_endpoints.secret_*` 0 строк;
    `ai_runs.*_tokens` — ложное срабатывание (счётчики токенов LLM);
  - сигналы в коде (`connectors.py`, `admin.tsx`, `auth-view.tsx`, `runner.py`,
    worklog) — разобраны вручную: ложные срабатывания (сигнатуры функций,
    TypeScript-типы, документационный текст, `sk-done-without-exception`).
- Остаточные секрето-риски (ротация ЗАПРЕЩЕНА в этом цикле — решение владельца):
  (а) `app/core/config.py` содержит публичный дефолт `jwt_secret`
  (`change-me-in-production-modulcontrol`); рабочая БД НЕ задаёт MC_JWT_SECRET →
  работающий backend подписывает JWT и выводит Fernet-ключ (шифрование
  mfa_secret/секретов интеграций) из ЭТОГО публичного дефолта. Для production
  существует fail-fast P1-7; для песочницы — осознанный остаточный риск.
  (б) платформенный `/etc/.z-ai-config` содержит `apiKey: "Z.ai"` — публичный
  placeholder, пишется start.sh; (в) `/app` закрыт root — инвентаризация
  платформенных секретов недоступна.

### 15.4 Изолированные проверки (/tmp, живые пути не тронуты)

| Проверка | Результат |
|---|---|
| STALE-архив (код-файл модифицирован) | `STALE`, exit 1, точное имя файла в mismatch |
| Архив без business-baseline.json | `INVALID`, exit 2, 2 проблемы |
| Архив с затёртой серединой БД | `INVALID`, exit 2, BACKUP_INVALID |
| update с невалидным новым архивом | exit 2; цель НЕ заменена (байт-в-байт), backup/staging не созданы |
| update happy-path (реальная сборка в /tmp) | exit 0; VALID; канон match; MANIFEST рядом с целью |
| Полная тест-распаковка repo.tar в /tmp | 704/704 файлов sha256 = живому дереву; БД integrity ok; канон 753340/763340/Δ10000 |

### 15.5 Процедура для будущих циклов

1. После ЛЮБОГО бута/остановки платформы: `python3 scripts/recovery/repo_tar_tool.py
   validate` → если STALE/INVALID — не полагаться на архив; восстановить состав из
   контрольной точки 095245 (bundle + snapshot + БД) и собрать update.
2. Перед обновлением кода: validate; после значимых изменений кода: update.
3. Эталон свежести — контрольная точка 095245 на /home/sync (не зависит от prestop).
4. Секреты: `scan-secrets --tree` / `--archive` перед формированием любых новых
   артефактов; значения секретов никогда не попадают в логи/manifest/отчёты.

### 15.6 Остаточные риски и NOT VERIFIED (честно)

- При штатной остановке prestop ПЕРЕЗАПИШЕТ repo.tar своим срезом: сырая БД
  (консистентность в момент записи не гарантирована), состав без data/backups
  (базлайн выпадет). Обнаружение — только через `validate` после следующего бута
  (средствами проекта, БЕЗ вмешательства в платформу). Атомарность/retention
  prestop — неизвестны (root-only).
- Реальный lifecycle-тест «остановка → prestop → бут → validate → при
  необходимости update» НЕ ВЫПОЛНЕН — требует разрешения владельца (риск простоя).
- Документация, дописанная после сборки tar'ов (этот §15, worklog), войдёт в
  следующий платформенный авто-коммит и следующий repo.tar (ограничение §14.5).
- Восстановление платформы из repo.tar «в полном цикле» по-прежнему доказывается
  только реальным рестартом (см. §14.5).

## 16. RECOVERY SELF-HOSTING & JWT KEY SAFETY AUDIT (13.10.2026, вечер)

Задача: закрыть два риска — (1) валидатор и runbook §15 отсутствовали в активном
repo.tar (архив собран 10:23, инструмент готов 11:02, §15 — 11:08, авто-коммит
`0da5fa77` в 11:10 — в архив НЕ попали); (2) определить фактический риск публичного
fallback `jwt_secret`. Режим: безопасный аудит, минимальные аддитивные изменения.

### 16.1 Самоисследование Phase 1 (факты, не отчёты)

- Активный архив на момент начала цикла: sha256 `10d68fac…` = MANIFEST контрольной
  точки 095245 (227 041 280 B, 1047 членов) — дрейфа с контрольной точки не было.
- `scripts/recovery/repo_tar_tool.py` в архиве ОТСУТСТВУЕТ (`./scripts/` в архиве
  нет вовсе); runbook в архиве — версия без §15 (sha `99c2b849…` vs живой
  `e5313042…`; diff = ровно §15, 128 строк). Риск №1 подтверждён.
- Найдены и исправлены два дефекта самого валидатора:
  1. валидатор не требовал сам себя в составе архива → добавлен
     `scripts/recovery/repo_tar_tool.py` в MANDATORY_MEMBERS (self-hosting);
  2. проверка БД загружала код `backup_verifier.py` ИЗ ПРОВЕРЯЕМОГО ДЕРЕВА
     (циклическая зависимость: диагностика повреждённого архива доверяла коду
     этого же архива) → заменена полностью автономной stdlib-ре-имплементацией
     (`_stdlib_verify_sqlite_copy`): те же статусы BACKUP_OK/BACKUP_INVALID,
     те же проверки (integrity, обязательные таблицы, непустое ядро, точное
     сравнение счётчиков с базлайном). Эквивалентность штатному verifier
     подтверждена на живой БД (совпадение статуса/counts/baseline_id/canon).
- Попутно вскрыт и исправлен ЛАТЕНТНЫЙ краш: файл есть в живом дереве, но
  отсутствует в архиве → KeyError в цикле свежести. Теперь «нет в архиве»
  фиксируется в unverifiable, диагностика доходит до конца отчёта.

### 16.2 Обновление активного архива (безопасный механизм §15.2/§14.4)

- Сухой прогон update на /tmp-цель: exit 0, VALID, 705 членов, свежесть 21/21.
- Состав: 705 файлов = 707 (прошлый архив) − 3 (намеренно: `db/custom.db`,
  orphan-отчёт, `worker.lock` — дельта задокументирована в §15.2) + 1 (сам
  валидатор). Явные dir-записи (340 шт.) больше не пишутся — распаковке и буту
  не требуются (tar создаёт родителей автоматически). Все 232 бизнес-документа
  `data/storage/` на месте.
- Реальный update: build-in-tmp → validate-new VALID → backup прежнего
  `/home/sync/repo.tar.backup-20261013-112855.tar` (sha-сверка) → staging на
  ossfs + сверка sha256 → atomic replace → контрольное чтение VALID → MANIFEST
  `/home/sync/repo.tar.MANIFEST.json` (в нём точный sha256/bytes/members/
  git_head/база-канон; предыдущий MANIFEST контрольной точки не тронут).
- Проверка распаковкой: полный экстракт в /tmp/audit-restore → 704/704 файлов
  sha256 = живому дереву (БД — согласованный снимок, проверена по содержимому);
  валидатор ИЗ РАСПАКОВАННОЙ копии: validate → VALID (21/21, BACKUP_OK, канон).
- Независимость от кода дерева доказана в лоб: с испорченными
  `backup_verifier.py` + `config.py` в распакованной копии — validate всё равно
  BACKUP_OK (код дерева не исполняется), а проверка свежести САМА обнаружила
  порчу `config.py` (STALE). Первичная диагностика повреждённого архива не
  требует доверять этому же архиву.

### 16.3 Изолированные проверки (харнесс v2, /home/z/.rt-tests, артефакты /tmp)

8/8 PASS: ① STALE-архив → STALE exit 1; ② срез без baseline (prestop-модель)
→ INVALID exit 2 с точной причиной; ③ БД с затёртой серединой → INVALID,
BACKUP_INVALID; ④ update с невалидным новым архивом → exit 2, цель байт-в-байт
не тронута, backup/staging не созданы; ⑤ архив без валидатора → INVALID
(самотребование); ⑥ валидатор из распакованной копии обнаруживает дефектный
архив; ⑦ prestop-обновление «активного» архива безbaseline-срезом ОТКЛОНЕНО
(цель байт-в-байт неизменна); ⑧ восстановление baseline в срезе → повторная
проверка VALID/BACKUP_OK. scan-secrets активного архива: RC=1
(findings-present-review-needed) — все находки перепроверены и являются ложными
срабатываниями (сигнатуры функций, TS-типы, имена переменных, `sk-done-without-exception`
в тексте §15.3); значений секретов в выводе нет (проверено grep'ом по кандидатам).

### 16.4 Аудит `jwt_secret` (read-only, значения не выводились)

Классификация: **POTENTIALLY EXPOSED**. Свидетельства:
- `app/core/config.py:25` — публичный дефолт `jwt_secret`; `fernet_key: str = ""`
  → «пусто → совместимый derive от jwt_secret» (sha256(key_source) → Fernet);
- живой процесс backend (PID 25856): `MC_JWT_SECRET` UNSET, `MC_FERNET_KEY` UNSET
  (признаки наличия из /proc/PID/environ, значения не читались);
- `backend/.env` ОТСУТСТВУЕТ (env_file pydantic некуда читать); корневой `.env`
  — только `DATABASE_URL` (локальный путь);
- `MODULCONTROL_ENVIRONMENT` в процессе = development (установлено булевым
  сравнением; P1-7 fail-fast при production вернул бы RuntimeError на старте —
  процесс жив, `app/main.py:30` вызывает проверку);
- использование дефолта фактически: подпись access (12ч)/refresh (30д)/MFA (5мин)
  JWT (`security.py`, `mfa.py`), HMAC подписи download-URL (`storage.py`,
  `documents.py`), Fernet-шифрование MFA TOTP-секретов и credentials интеграций
  (`connectors.py`, `mfa.py` переиспользует Fernet коннекторов).
- Объём защищённых данных в БД: `users.mfa_secret` — 1 блоб из 16 пользователей;
  интеграционных credentials/webhook-секретов — 0 (таблицы пусты). Хэши
  паролей — scrypt, от этого ключа не зависят.
- Отдельные ключи для авторизации и шифрования: структурно предусмотрены
  (`MC_FERNET_KEY`), но НЕ заданы → фактически одна ключевая зависимость.

План безопасной миграции (НЕ выполнять без решения владельца):
1. Два независимых сильных секрета (`MC_JWT_SECRET`, `MC_FERNET_KEY`) — env
   процесса/платформы, НЕ файлы проекта (`.env` попадает в repo.tar и prestop-срезы).
2. Сначала `MC_FERNET_KEY` + миграция блобов: разово расшифровать старым ключом
   → зашифровать новым → проверить расшифрование ДО удаления старой возможности.
   Альтернатива для демо: пере-регистрация MFA единственным пользователем
   (внимание: `decrypt_secret` при неудаче молча возвращает "" — потеря тихая).
3. Затем `MC_JWT_SECRET` (все токены инвалидируются, повторный логин).
4. Откат: до перезатирания блобов — просто снять env; после — только обратная
   миграция (старые значения ключей сохранять до подтверждения).
5. Финал: `MODULCONTROL_ENVIRONMENT=production` — P1-7 станет сторожем от
   возврата к дефолтам.

### 16.5 Ограничения и остаточные риски (честно)

- Реальный lifecycle-тест платформы (остановка → prestop → бут → validate) НЕ
  выполнялся — запрещён задачей; поведение prestop при штатной остановке
  остаётся главным остаточным риском (§15.6).
- ROTATION ключей НЕ выполнялась — требуется отдельное решение владельца (§16.4).
- Документация (этот §16) и worklog дописаны после первой сборки архива; выполнен
  ФИНАЛЬНЫЙ update (второй за цикл) — их sha/состав в
  `/home/sync/repo.tar.MANIFEST.json`; validate после финальной сборки — VALID.
- `/etc/.z-ai-config` (apiKey «Z.ai» — публичный placeholder платформы) вне
  проекта, /app root-only — вне досягаемости аудита (§15.6).

## 17. JWT/FERNET MIGRATION READINESS & AUTHENTICATION SAFETY (13.10.2026, ночь)

Цикл: подготовка БЕЗ выполнения. Ротация не проводилась, рабочая БД не мигрировалась,
backend/frontend не перезапускались, production не включался. Только аудит,
проектирование, изолированные тесты (порт 3011, /tmp), документация.

### 17.1 Фактическая конфигурация (Phase 1, read-only; значения секретов нигде не выводились)

- Git HEAD `7602255`; живой backend PID 25856 непрерывен (запуск 08:18), /health HEALTHY 7/7.
- Эффективные источники конфигурации: env-переменные `MC_*`/`MODULCONTROL_*` (приоритет,
  config.py:130-131) → `backend/.env` (ОТСУТСТВУЕТ) → дефолты кода. В живом процессе
  (40 имён env прочитано, значения не читались): `MC_JWT_SECRET` UNSET,
  `MC_FERNET_KEY` UNSET, `MODULCONTROL_ENVIRONMENT=development`, `backend/.env` отсутствует
  → эффективный `jwt_secret` = публичный дефолт `config.py:25`, `fernet_key` = "".
  Доказательство: изолированное воспроизведение разрешения Settings при том же наборе
  источников (env без секретов, .env нет) → jwt_secret == дефолт True, fernet_key пуст True.
- Пути использования JWT (`settings.jwt_secret`, HS256):
  access 12ч (`core/security.py:32-39`), refresh 30д (`:42-43`), mfa 5мин
  (`services/mfa.py:99-104`), HMAC download-URL TTL 600с (`services/storage.py:56`,
  `api/v1/documents.py:107`). Проверка: `decode_token` (context/middleware/idempotency/auth).
- Пути использования Fernet: `_fernet()` = `sha256(fernet_key or jwt_secret)` → Fernet
  (`services/connectors.py:39-46`); шифруются: `users.mfa_secret` (dict-схема JSON
  {"secret": base32}, `services/mfa.py:29-38`), `integrations.credentials_encrypted`
  (dict-схема), `webhook_endpoints.secret_encrypted` (raw-схема, `api/v1/integrations.py:309`).
  Пароли — scrypt с индивидуальной солью, от ключей НЕ зависят (`core/security.py:16-28`).
- P1-7: `config.py:100-125 validate_production_security()` — fail-fast ТОЛЬКО при
  `environment == "production"` (early return). Дублирующий bash-гейт —
  `scripts/start_pilot.sh gate` (environment=production + MC_JWT_SECRET ≠ дефолт +
  MC_FERNET_KEY + SEED=false + CORS allowlist + debug/reload запрещены).
  Смена jwt_secret инвалидирует ВСЕ access/refresh/mfa-токены и открытые download-URL
  (≤10 мин), НЕ трогает пароли; смена fernet-источника делает нечитаемыми все старые блобы.

### 17.2 Инвентаризация зашифрованных данных (Phase 2; read-only, plaintext не выводился)

- 128 таблиц; зашифрованные поля ровно 3: `users.mfa_secret`, `integrations.credentials_encrypted`,
  `webhook_endpoints.secret_encrypted`.
- `users.mfa_secret`: непустых 1/16 — ADMIN, `mfa_enabled=0`, `mfa_enrolled_at=NULL`
  (enroll без verify — неактивная MFA). Блоб валиден (первый байт 0x80), расшифровывается
  ТЕКУЩИМ эффективным ключом (публичный дефолт), JSON {"secret": base32}, plaintext 46 байт.
- `integrations.credentials_encrypted`: 0/3; `webhook_endpoints.secret_encrypted`: 0/0.
- `users.password_hash` 16/16 scrypt$… (независимы); `mfa_backup_codes` 0 непустых (sha256-хеши).
- Семантика отказа (важно для миграции): `decrypt_secret` → "" при неудаче (силент),
  `decrypt_credentials` → {} (силент), `mfa.decrypt_secret` → None (силент) — при неверном
  ключе login отвечает «Неверный код двухфакторной аутентификации», а mfa/verify —
  «MFA не инициализирована — сначала enroll» (повторный enroll ПЕРЕЗАПИСАЛ бы старый секрет).
  Повреждённый блоб → InvalidToken на уровне Fernet, но обёртки его глотают.
- Round-trip сохранность подтверждена в памяти: decrypt(old) → re-encrypt(тестовый новый) →
  decrypt(new) → sha256 совпал (plaintext нигде не выводился).
- Инструмент должен различать 5 состояний: намеренно пустое / расшифровано /
  ключ отсутствует / неверный ключ / повреждённый ciphertext — реализовано (17.4).
- Попутно исправлен дефект СОБСТВЕННОГО аудита (не продукта): первый классификатор дал
  ложный NOT_A_FERNET_TOKEN (конструктор `Fernet(token=…)` = TypeError); после структурной
  проверки (0x80 + urlsafe-b64) блоб корректно признан валидным токеном.

### 17.3 Механизм передачи ключей платформой (Phase 3; без генерации/установки секретов)

- Цепочка запуска: PID1 → `bun run dev` → next dev → next-server (instrumentation,
  `src/lib/backend-supervisor.ts`: `spawn(bootstrap.sh, env={...process.env, DATABASE_URL})`)
  → bootstrap.sh → uvicorn. => Любая переменная, экспортированная ДО `bun run dev`,
  доходит до backend целиком (проверено по коду супервизора и дереву процессов).
- `.zscripts/dev.sh` выполняется при буте (dev.log от 12.10 17:11 — времени бута);
  он входит в repo.tar → ЗНАЧЕНИЯ секретов в нём (и в package.json/.env) ЗАПРЕЩЕНЫ
  (утечка в архив/срезы/Git), но `source /home/sync/…` (путь без значений) безопасен.
  Механика `set -a; . file; set +a` проверена изолированно — переменная доходит до потомков.
- `/home/sync` = ossfs mount (внешнее хранилище, отдельная ФС от rootfs): персистентность
  ПОДТВЕРЖДЕНА через рестарт песочницы (артефакты 11→12→13.10); через ПОЛНОЕ пересоздание
  контейнера — NOT VERIFIED (не наблюдалось), но внешняя ФС — сильный признак сохранности.
- Рекомендуемая схема (ПРИМЕНЯТЬ ТОЛЬКО при одобренной ротации): файл
  `/home/sync/modulcontrol-secrets.env` (chmod 600) с `MC_JWT_SECRET=…`, `MC_FERNET_KEY=…`;
  в `.zscripts/dev.sh` — одна строка source по пути. Значения: вне проекта, вне repo.tar,
  вне Git/bundle, вне логов (source не эхоит); замена/отзыв = правка файла + рестарт backend.
- Ограничение честно: platform secret manager ОТСУТСТВУЕТ (доказательств нет); права
  /home/sync — drwxrwxrwx (enforcement FUSE не верифицируем); любой процесс от z и root
  может читать файл 0600. secret manager'а нет и не предполагаем.

### 17.4 Проект двухключевой миграции (Phase 4; НЕ выполнялся)

Инструмент: `scripts/security/key_migration_tool.py` (автономный: stdlib+cryptography,
не импортирует app.*, точная реплика derive `_fernet()`; inventory read-only; migrate
[по умолчанию dry-run, `--apply` в ОДНОЙ транзакции + manifest]; reverse по manifest;
значения/ключи никогда не печатает; exit 0/2/3/64).
Новый key-source `MC_FERNET_KEY` — произвольная строка (хешируется sha256 внутри `_fernet()`),
рекомендация: `openssl rand -base64 48`. Порядок миграции (одна остановка backend):

1. Pre: владелец генерирует MC_FERNET_KEY и MC_JWT_SECRET (вне проекта), план одобрен,
   есть валидный repo.tar и verified DB backup.
2. Остановка backend (короткое окно обслуживания; SQLite single-writer → атомарность данных).
3. Verified backup БД (backup_verifier / repo_tar_tool update).
4. `key_migration_tool.py inventory` — STOP-критерий: любой UNREADABLE/NOT_TOKEN без
   явного `--skip-unreadable` (нечитаемые записи НЕ перезаписываются никогда).
5. `migrate --apply`: decrypt(old) → re-encrypt(new_fernet) → round-trip sha256 по каждой
   записи → UPDATE в одной транзакции → manifest (отпечатки sha256, не значения) →
   пост-проверка (все NEW_KEY_OK, старый ключ — 0 кандидатов).
6. Env cutover ОДНОВРЕМЕННО: MC_JWT_SECRET + MC_FERNET_KEY (файл на /home/sync + строка
   source в .zscripts/dev.sh; подготовить ЗАРАНЕЕ, применить в окне).
7. Старт backend → health → smoke: login, refresh, MFA-login (TOTP), API, download-URL.
8. Post: `repo_tar_tool.py update` (архив = уже мигрированная БД + новые версии кода/docs).

Гарантии по пунктам задания: (1) сохранность расшифровки — round-trip проверка каждой
записи + manifest + verified backup до начала; (2) совместимость нового Fernet-ключа —
inventory + тест-стенд; (3) доказательство сохранности — sha256 round-trip + выборочная
проверка структуры (base32 секрета) без раскрытия; (4) атомарность/идемпотентность — одна
транзакция (сбой = откат, БД байт-в-байт), повторный запуск = no-op (NEW_KEY_OK → skip);
(5) построчная проверка — статусы в отчёте инструмента; (6) ошибка расшифрования НЕ
заменяет ciphertext пустой строкой — UNREADABLE/NOT_TOKEN остаются нетронутыми; (7)
инвалидирование токенов — все JWT до cutover невалидны после (пользователи re-login,
MFA-TOTP не страдает после миграции данных); (8) подтверждение работоспособности —
смок-тест п.7; (9) откат: до данных = abort; после данных до запуска = restore DB backup
или `reverse --apply` по manifest; после запуска = restore backup + откат env + рестарт;
(10) «старый код + новый Fernet-ключ» — исключается атомарным cutover (env меняется
одновременно с уже мигрированными данными; переходный двухключевой режим в коде НЕ
предлагается — это продуктовое изменение) + тест D1 подтверждает отказ-безопасность
при ошибке конфигурации. Стоп-критерии: отказ backup; UNREADABLE в инвентаризации;
round-trip mismatch; несходимость пост-проверки; неудача smoke после старта → rollback.

### 17.5 Изолированные тесты (Phase 5; харнесс /home/z/.rt-tests/jwt-fernet-migration-tests,
артефакты /tmp/mc-kmt-tests; рабочая БД/порт 3010 не затронуты)

- DB-уровень 12/12 PASS: инвентаризация 5 состояний; migrate с сохранностью контента
  (mfa/unicode/integrations/webhook); старый ключ на новом ct = InvalidToken (явный отказ);
  чужой ключ = UNREADABLE (отличим от пустого); повреждённые/мусорные записи байт-в-байт
  нетронуты; идемпотентность (повтор = no-op, sha256 БД не меняется); kill -9 в середине
  транзакции → откат, integrity ok, 20000 записей OLD_KEY_OK, sha совпал → повторный запуск
  докатывает до конца; reverse по manifest; reverse с чужими отпечатками = отказ; JWT
  старым ключом не принимается новым.
- E2E-стенд 16/16 PASS (uvicorn :3011, изолированная БД, синтетические ключи):
  A: register→login→MFA enroll/verify→MFA-login→refresh на старых ключах; B: migrate
  mfa-блоба; C: после cutover старые access/refresh = 401, MFA-login на МИГРИРОВАННОМ
  блобе работает (TOTP), API/refresh с новыми токенами работают; D: опасная
  миссконфигурация (MC_JWT_SECRET=new БЕЗ MC_FERNET_KEY) → MFA-отказ (сценарий п.10
  воспроизведён); E: ни один из 5 секретов не встречается в логах стенда.
- Попутная находка (продуктовый код, НЕ менялся в этом цикле): на ПУСТОЙ БД старт падает —
  `sync_rbac` вставляет permissions, затем `seed_if_empty` → `_seed_rbac` пытается вставить
  их же повторно (UNIQUE permissions.code). Продакшн не встречает (users>0). Обход в тестах:
  MODULCONTROL_SEED_DEMO_ON_START=false. Владельцу: исправить в отдельном цикле.

### 17.6 Production-защита (Phase 6; включение НЕ выполнялось)

- P1-7 срабатывает ТОЛЬКО при environment=production; текущее окружение development
  (задан в package.json mini-service) → публичный дефолт допускается ПО ЗАМЫСЛУ dev-режима.
- Политика против «незаметного» fallback в production: (1) production-старт — ТОЛЬКО через
  `scripts/start_pilot.sh` (bash-гейт до приложения, обхода нет); (2) P1-7 в приложении не
  ослаблять; (3) чек-лист аудита запущенного процесса (read-only, значения не читаются):
  имена env PID из /proc — MC_JWT_SECRET/MC_FERNET_KEY должны быть SET при production;
  (4) ПРЕДЛОЖЕНИЕ владельцу (аддитивно, отдельным циклом): dev-лог WARNING при
  jwt_secret == публичному дефолту (не fatal, backend не останавливает).
- Критерии запуска production-проверки (значения-плейсхолдеры, НЕ подставлять реальные):
  MODULCONTROL_ENVIRONMENT=production; MC_JWT_SECRET=<fresh ≥32B, ≠ дефолт>;
  MC_FERNET_KEY=<fresh, отдельный от JWT>; MODULCONTROL_SEED_DEMO_ON_START=false;
  MODULCONTROL_CORS_ORIGINS=<явный allowlist>; MC_DEBUG/MC_ALLOW_RELOAD — не true;
  DATABASE_URL=<боевая БД>. Предварительные условия: миграция Fernet-блобов выполнена
  (17.4), repo.tar обновлён после миграции, backup верифицирован.

### 17.7 Ограничения и остаточные риски (честно)

- Ротация НЕ выполнялась; план требует отдельного одобрения владельца (17.4).
- Персистентность /home/sync при ПОЛНОМ пересоздании контейнера — NOT VERIFIED.
- Enforcement прав на ossfs (drwxrwxrwx на mount-точке) — NOT VERIFIED; файл секретов
  защищён chmod 600, но от root защиты нет (как и везде в этой среде).
- Латентный баг `_seed_rbac` на пустой БД — не исправлен (продуктовый код вне цикла).
- Реальная ротация с остановкой backend и смоук на живой системе — NOT VERIFIED (запрещено
  циклом); проверено только на изолированном стенде.

## 18. CONTROLLED LIVE JWT/FERNET KEY ROTATION (13.10.2026, 13:13–13:28 UTC — ВЫПОЛНЕНА)

Цикл: владелец РАЗРЕШИЛ реальную ротацию на рабочем стенде (контролируемое окно
обслуживания). Все операции выполнены в одном цикле, без фонового завершения.
production НЕ включался; финансовая логика/схема бизнес-процессов не менялись;
MFA-секреты перенесены только проверенной криптографической миграцией.

### 18.1 Предоперационный контроль (факты)

- Git HEAD `7602255`; живой backend PID 25856 (/health HEALTHY 7/7), frontend 200.
- БД: `data/modulcontrol.db` (218 509 312 B). Загрузочная точка backend — ЕДИНСТВЕННАЯ:
  `bootstrap.sh` (все entrypoint'ы: package.json dev, start.sh, backend-supervisor spawn).
- Эффективные старые ключи (живой процесс): MC_JWT_SECRET/MC_FERNET_KEY UNSET →
  jwt_secret = публичный дефолт, fernet-источник = jwt_secret (derive).
- quote_readiness_policy: не задан ни в одной организации → дефолт WARN.
- Финансовый канон: PO-2025-0192 = 753 340 ₽ / позиции Σ(qty×price) = 763 340 ₽ /
  D-10 = 10 000 ₽ / PARTIALLY_RECEIVED; baseline бизнес-счётчиков сходится с живой БД.
- Инструмент миграции: секреты передаются ТОЛЬКО через окружение
  (MC_OLD_KEY_SOURCE/MC_NEW_KEY_SOURCE) — CLI-аргументы не использовались; проверено
  на изолированной БД (apply/идемпотентность/manifest без секретов).

### 18.2 Резервирование и чекпоинт (до остановки)

- SQLite Backup API → /tmp → верификация (integrity ok, 128 таблиц, backup_verifier
  BACKUP_OK с базлайном) → постоянное хранилище
  `data/backups/full/modulcontrol-pre-rotation-20261013-131338/` + offsite-чекпоинт
  `/home/sync/modulcontrol-pre-rotation-20261013-131338/` (БД + manifest + снапшот
  инвариантов + исходники для отката: bootstrap.sh/package.json/backend-supervisor.ts/
  dev.sh/config.py + git-bundle + патч рабочего дерева). Секретных значений нигде нет.

### 18.3 Новые секреты и fail-closed загрузка

- `MC_JWT_SECRET` и `MC_FERNET_KEY` — независимые 384-битные CSPRNG (secrets.token_urlsafe(48),
  различны, ≠ дефолту и ≠ друг другу); записаны напрямую (без вывода/argv/логов) в
  `/home/sync/modulcontrol-secrets.env` (вне проекта/Git/repo.tar; owner z:z; chmod 600
  назначен, но ossfs права НЕ соблюдает — ограничение задокументировано; множество
  читателей внутри контейнера {z, root} от режима прав не зависит).
- bootstrap.sh дополнен шагом 1.0.5 «секреты fail-closed»: отсутствие/нечитаемость файла,
  пустые MC_JWT_SECRET/MC_FERNET_KEY, совпадение с публичным дефолтом или друг с другом →
  FATAL (exit 10) с диагностикой БЕЗ значений. Изолированные тесты T1–T6: PASS
  (good→OK+DRY-RUN; missing/empty/default/equal → FATAL; боевой путь с реальным файлом → OK).
- Рантайм-доказательство: Settings(env) → settings.jwt_secret == $MC_JWT_SECRET,
  settings.fernet_key == $MC_FERNET_KEY (True/True); environment=development сохранён.
- Откат защитного изменения: `sources/bootstrap.sh.pre-rotation` в чекпоинте + git.

### 18.4 Окно миграции (хронология UTC)

- 13:13 backup/чекпоинт; 13:12–13:14 инвентаризация живой БД: 1 непустая
  users.mfa_secret (OLD_KEY_OK), 0 UNREADABLE/NOT_TOKEN — совпало с аудитом §17.2 → STOP не сработал.
- 13:22:56 плановая остановка PID 25856 (SIGTERM graceful). Автоперезапуск супервизором
  (PID 4715, уже с НОВЫМИ ключами через новый bootstrap.sh) → повторная остановка.
- 13:23:52–13:23:57 `migrate --apply`: migrated=1, пропусков 0, round-trip подтверждён,
  пост-проверка: NEW_KEY_OK×1, старым ключом кандидатов 0. Manifest: только операционные
  метаданные (отпечатки 5559ad57b357 → dd9342e4e8cf, blob sha256, rowid).
- В окне супервизор сам поднял PID 4833 (13:23) — кратковременное состояние «новый ключ +
  старый blob» самоустранилось применением; перезаписи blob не было (отпечаток совпадает
  с manifest). Урок: при будущих окнах отключать входящие запросы или останавливать
  раньше браузерный трафик.
- 13:25:11 подтверждён health HEALTHY 7/7 на новых ключах.

### 18.5 Верификация после запуска

- PID 4833: MC_JWT_SECRET=SET (≠ дефолту), MC_FERNET_KEY=SET (≠ JWT) — значения не выводились.
- Токен, подписанный ПУБЛИЧНЫМ дефолтом → HTTP 401 (fallback НЕ используется); токен,
  подписанный новым MC_JWT_SECRET → HTTP 200 /auth/me (новый ключ принимается).
  Полный E2E login/MFA на рабочем стенде НЕ проверялся (нет утверждённого тестового
  аккаунта; изолированный E2E 16/16 — §17.5).
- Старые JWT инвалиды (ожидаемо): лог 13:26:43 GET /notifications → 401. Пользователям — re-login.
- Инвентаризация после запуска: NEW_KEY_OK×1, MFA-блоб не пустеет, integrity ok,
  PO-2025-0192/D-10/status НЕИЗМЕНЕНЫ, quote_readiness_policy — дефолт WARN, frontend 200,
  /api/openapi.json 200. Ошибок decrypt/sign в логах после 13:23 нет.
- Post-rotation backup: `data/backups/full/modulcontrol-post-rotation-20261013-132743/`
  + offsite `/home/sync/modulcontrol-post-rotation-20261013-132743/`; BACKUP_OK; MFA-блоб
  в копии расшифровывается НОВЫМ ключом; recovery archive обновлён штатным repo_tar_tool
  update (секретный файл в архив НЕ входит — проверено сканом).

### 18.6 План отката (сохранён)

- До commit миграции: транзакция откатывается сама (BEGIN IMMEDIATE), БД байт-в-байт.
- После apply, до/после запуска: (1) restore pre-rotation БД из
  `modulcontrol-pre-rotation-20261013-131338` + (2) вернуть bootstrap.sh из
  `sources/bootstrap.sh.pre-rotation` + (3) старт → старая система на старых ключах
  (публичный дефолт — документируется как временное снижение безопасности); либо точечно
  `reverse --apply` по manifest (данные → старый ключ) с сохранением новых ключей.
- Не оставлять систему в состоянии «данные новым ключом, код старым» — cutover атомарен.

### 18.7 Ограничения и остаточные риски (честно)

- ossfs (/home/sync) не соблюдает chmod — файл секретов читаем любым процессом контейнера
  (uid z) и платформой (root); защита от РАСПРОСТРАНЕНИЯ (Git/tar/логи/документы) — обеспечена и проверена.
- Персистентность /home/sync при полном пересоздании контейнера — NOT VERIFIED; при потере
  файла секретов backend НЕ стартует (fail-closed, явная диагностика) — восстановление по §18.3.
- Ротация НЕ пережила тест полного пересоздания контейнера (lifecycle-тест не проводился).
- Смена MC_JWT_SECRET инвалидирует все старые access/refresh/mfa-токены и открытые
  download-URL (TTL ≤ 10 мин) — осознанное последствие, принято владельцем.

## 19. POST-ROTATION SECRET STORAGE HARDENING (13.10.2026, 17:13–17:5x UTC — ВЫПОЛНЕНО)

Цикл: закрепление результата ротации §18 БЕЗ повторной генерации ключей и БЕЗ изменения
бизнес-данных. Цель — устранить/локализовать риск хранения единственной рабочей копии
секретов на ossfs (`/home/sync/modulcontrol-secrets.env`), где права доступа НЕ соблюдаются.
production НЕ включался; ключи не менялись (значения подтверждены дайджест-сравнением
внутри защищённых процессов); ротация Fernet не повторялась.

### 19.1 Аудит состояния (PHASE 1, только чтение)

- Контейнер перезапущен платформой (boot 17:11): supervisor сам поднял backend (PID 1169 →
  после планового рестарта цикла — PID 3185), fail-closed 1.0.5 прошёл при буте.
- Живой процесс: MC_JWT_SECRET=SET, MC_FERNET_KEY=SET; дайджесты значений процесса
  ПОБАЙТОВО совпадают с файлом секретов (сравнение в защищённом процессе, значения не
  выводились); оба ≠ публичному дефолту, FERNET ≠ JWT, длина по 64 байта.
- users.mfa_secret: 1/16 непустых; расшифровка НОВЫМ ключом: OK 1 / FAIL 0.
  integrations.credentials_encrypted: 0 (не менялась с ротации).
- Файл `/home/sync/modulcontrol-secrets.env`: 311 B, owner z:z, mode 777 (ossfs НЕ соблюдает
  chmod — подтверждено эмпирически: chmod 600 на тестовом файле ossfs не прилипает).
  ФС: fuse.ossfs (allow_other), смонтирована ПОВЕРХ tmpfs на /home/sync; mount выполняет
  ХОСТ (ossfs-процесса в контейнере нет, AK вне досягаемости контейнера).
- Единственная копия файла: /home/sync (сканирование имён по /home/z + /home/sync; в
  repo.tar/архивах/Git/логах копий и значений нет). Post-rotation backup на месте
  (local + offsite, manifest integrity ok).
- Мигрированный Fernet-блок читается новым ключом (см. выше) — результат ротации сохранён.

### 19.2 Исследование хранилищ (PHASE 2)

Фактическая матрица вариантов (проверено, не предположено):

| Вариант | Персистентность | Права доступа | Вердикт |
|---|---|---|---|
| Platform secret env | — | — | ОТСУТСТВУЕТ: /run/secrets нет, vault/consul/aws/aliyun нет, metadata-svc недоступен, env контейнера задаётся платформой на бут |
| tmpfs (под ossfs) | волатильна | n/a | Непригодно |
| ossfs /home/sync (бывш. primary) | рестарты ✅ (11→13.10, бут 17:11); пересоздание NOT VERIFIED | НЕ соблюдаются: 777, allow_other → читают ВСЕ пользователи контейнера (z, bun(1000), nobody(65534), root) | Небезопасно как primary |
| overlayfs /home/z | рестарты ✅ (проект жив с 8.10); пересоздание NOT VERIFIED | ядро соблюдает (600/700 прилипают) | Внутри my-project — риск repo.tar; вне — персистентность наименее подтверждена |
| **fuse.pfs /home/user_skills (PolarFS)** | **рестарты ✅ (артефакты с 5.09 живы через десятки бутов); по платформенной документации песочницы (RESTORE.md предыдущего проекта) переживает ПОЛНЫЙ сброс** | **ядро соблюдает: корень уже 700 z:z, файлы 600 прилипают; читают только z+root** | **ПРИНЯТО как protected primary** |

Граница доступа к прежнему ossfs-файлу (подтверждено): любые процессы контейнера от имени
z/bun/nobody/root; снаружи контейнера — уровень ACL бакета OSS (изнутри НЕ проверяемо,
но это не «публичный интернет»: mount делает хост с своими AK).

### 19.3 Параллельная настройка защищённого источника (PHASE 3a)

- Создан каталог `/home/user_skills/modulcontrol-secrets/` (700, z:z) c копией
  `modulcontrol-secrets.env` (600). Передача — в защищённом python-процессе (значения не в
  argv/терминале/логах); байтовое равенство подтверждено (COPY_OK), дайджесты значений
  нигде не публикуются. Manifest каталога: путь/размер/режимы/время, БЕЗ значений и без
  отпечатков значений.
- Исходный ossfs-файл НЕ удалялся до полного подтверждения альтернативы.

### 19.4 Изолированный стенд (PHASE 4): 36/36 PASS

Стенд: /tmp/mc-hardening/bench (копия app/bootstrap, синтетические ключи, isolated DB,
порт 3999, DRY_RUN). Значения синтетических ключей не покидали память стенда; все выводы
проверены grep'ом на утечки (0 находок).

Bootstrap v1 (текущая логика) — fail-closed подтверждён: good → OK; JWT отсутствует/пуст →
exit 10 без fallback; FERNET отсутствует → exit 10; JWT==дефолт → exit 10; JWT==FERNET →
exit 10; файл отсутствует/нечитаем → exit 10 с путём и инструкцией, без значений.

Bootstrap v2 (кандидат): резолюция MC_SECRETS_FILE(тест) → protected pfs → ossfs fallback
(переходный) → fail-closed (exit 10, перечислены оба пути) — все ветки PASS; загрузка с
защищённой pfs-копии → OK.

Maintenance-lock (новый шаг 1.0.6 + scripts/security/maintenance_lock.sh): свежий lock
живого держателя → bootstrap ЧЕСТНО откладывает старт (exit 11, без манипуляций venv/БД);
протухший (истёк TTL) / осиротевший (инициатор умер) → автоснятие и нормальный старт;
release только держателем или --force; noclobber против параллельных acquire; ttl целое.
15/15 PASS. Закрывает инцидент ротации §18.4 (supervisor поднимал второй backend в окне).

Settings-уровень (остаточный риск задокументирован): при ОБХОДЕ bootstrap в development
пустой MC_FERNET_KEY молча выводится из jwt_secret (легаси-совместимость); в production
P1-7 validator отвергает (RuntimeError упоминает FERNET). Защита development — гейт
bootstrap 1.0.5 (единственная загрузочная точка backend, §18.1).

### 19.5 Плановый cutover и верификация (PHASE 3c)

- Откаты подготовлены ДО: bootstrap.sh.pre-hardening в
  `/home/sync/modulcontrol-hardening-20261013/rollback/` и
  `/home/user_skills/modulcontrol-secrets/rollback/` (600), идентичность подтверждена.
- Задеплоены ТОЛЬКО стенда-проверенные файлы: bootstrap.sh (v2) +
  scripts/security/maintenance_lock.sh (байт-в-байт с кандидатом стенда).
- 17:35:17 UTC плановая остановка SIGTERM PID 1169 → supervisor self-heal поднял PID 3185
  через новый bootstrap (лог: «секреты загружены (fail-closed OK) из: protected pfs
  (PolarFS, mode-enforced)»). /health HEALTHY 7/7 (после прогрева планировщика).
- Дайджест-проверка: env PID 3185 == pfs-копия (JWT True, FERNET True).
- JWT-функционально: access-токен, подписанный ключом pfs-копии (минтован в защищённом
  процессе для ADMIN) → GET /api/v1/auth/me = 200 (subject совпал); контроль: токен с
  публичным дефолтом → 401. Fallback НЕ используется.
- Финальный deep-scan (защищённый процесс, вывод только счётчики): рабочее дерево 0, Git
  HEAD 0, логи/worklog 0, 17 tar-архивов /home/sync 0 (git-bundle проверены ранее §18,
  значения в Git отсутствуют по scans 1–2) → после этого ЕДИНСТВЕННАЯ рабочая копия
  перенесена: `/home/sync/modulcontrol-secrets.env` УДАЛЁН. Копия секретов осталась ТОЛЬКО
  в `/home/user_skills/modulcontrol-secrets/modulcontrol-secrets.env` (700/600, PolarFS).
- Ветка «оба пути отсутствуют» проверена на стенде: exit 10, диагностика перечисляет оба
  пути + ссылку на §18/§19, значений нет.

### 19.6 Восстановление конфигурации (инструкция БЕЗ публикации ключей)

Полный сброс песочницы / потеря контейнера:
1. Платформа восстанавливает /home/user_skills (PolarFS) и /home/sync (OSS) — защищённая
   копия секретов возвращается автоматически; repo.tar разворачивает проект; backend при
   буте сам находит protected pfs (шаг 1.0.5) и стартует. ДИАГНОСТИКА: если секретов нет,
   бут падает с exit 10 и ЯВНО называет оба пути + этот раздел (молчаливого fallback на
   публичный ключ нет).
2. Если pfs-копия ПОТЕРЯНА (нестандартный случай): владелец восстанавливает файл из своей
   внешней (вне песочницы) копии: каталог 700 owner z, файл 600 owner z, формат
   `MC_JWT_SECRET=...` / `MC_FERNET_KEY=...` (значения НЕ публиковать в чатах/логах), путь
   `/home/user_skills/modulcontrol-secrets/modulcontrol-secrets.env`. Затем обычный старт —
   fail-closed гейт сам проверит не-пустость/не-дефолтность/различие ключей.
3. РЕКОМЕНДАЦИЯ ВЛАДЕЛЬЦУ: держать внешнюю копию двух значений вне песочницы (менеджер
   паролей/печатный конверт). Потеря обеих копий = пере-enroll MFA (1 пользователь) и
   перелогин всех сессий; бизнес-данные НЕ страдают (Fernet защищает только mfa_secret;
   integrations/webhooks пусты).
4. Ротация в будущем: шаг 1.0.6 maintenance-lock — acquire перед остановкой backend,
   release после apply (см. scripts/security/maintenance_lock.sh --help).

### 19.7 Остаточные риски / NOT VERIFIED / требования к платформе

- Персистентность pfs при ПОЛНОМ пересоздании контейнера — NOT VERIFIED (lifecycle-тест
  запрещён задачей; подтверждено только: рестарты, месячная история артефактов, платформенная
  документация RESTORE.md). Требование платформе: гарантия сохранности /home/user_skills
  (PolarFS) и /home/sync (OSS) при пересоздании; в идеале — platform secret manager.
- Читатели секретов: z (все процессы приложения) + root (платформа) — неустранимо внутри
  контейнера; УСТРАНЕНО: bun/nobody/прочие непривилегированные пользователи больше НЕ имеют
  доступа (700/600 на PolarFS соблюдаются ядром).
- Остаточный риск bypass-bootstrap в development (молчаливый derive fernet от jwt) — принят,
  задокументирован в §19.4; единственная загрузочная точка — bootstrap.sh.
- lifecycle-тест полного пересоздания контейнера — NOT VERIFIED (отдельное решение владельца).

> Актуализация резолюции источника секретов (убран ossfs-fallback, MC_SECRETS_FILE
> игнорируется в обычном запуске) — см. §20; описание §19.2–§19.5 сохранено как история.

## 20. SINGLE-SOURCE SECRET BOOT HARDENING (13.10.2026, 19:0x–19:4x UTC — ВЫПОЛНЕНО)

Закрепление §19: ЕДИНСТВЕННЫМ разрешённым источником боевых секретов стала защищённая копия
на PolarFS `/home/user_skills/modulcontrol-secrets/modulcontrol-secrets.env` (700/600).
Ключи не генерировались заново, Fernet-пересencryption не выполнялся, `production` не
включался, живой backend НЕ останавливался и НЕ перезапускался (PID 3185 непрерывен),
бизнес-данные не менялись. Значения секретов нигде не выведены (только SET/UNSET,
счётчики и булевы дайджест-сравнения).

### 20.1 Аудит загрузочной цепочки (факты)

- Фактический порядок выбора источника в bootstrap v2 (шаг 1.0.5): (1) `MC_SECRETS_FILE`
  — ЛЮБОЕ значение переопределяло источник, включая боевой запуск; (2) protected pfs;
  (3) легаси-ossfs `/home/sync/modulcontrol-secrets.env` fallback; (4) fail-closed.
  Пункты (1) и (3) не соответствовали требованию single-source → кандидат v3.
- Единая точка запуска подтверждена: обычный старт — instrumentation.ts →
  backend-supervisor.ts (spawn `bash bootstrap.sh`); self-heal — тот же supervisor через
  прокси `/api/mc/**`; `.zscripts/dev.sh` → start_mini_services → `bun run dev`
  (package.json) → `bash bootstrap.sh`; восстановление repo.tar → bootstrap.sh.
  supervisor/instrumentation/dev.sh секретных переменных НЕ задают (grep 0).
- Исключение (вне области цикла, документировано): `scripts/start_pilot.sh` —
  production-only entrypoint (fail-fast гейт `MODULCONTROL_ENVIRONMENT=production` +
  явные env оператора; файлы секретов не читает). Не менялся: STOP-лист запрещает
  трогать production-инструментарий в этом цикле.
- Проверки ключей v2 (сохранены в v3 без ослабления): JWT/FERNET непусты;
  JWT ≠ `change-me-in-production-modulcontrol`; JWT ≠ FERNET (отсекает legacy-derive).

### 20.2 Bootstrap v3 — единственный источник (шаг 1.0.5)

- Обычный запуск (старт/self-heal/восстановление): ключи ТОЛЬКО из
  `$SECRETS_PFS` = `/home/user_skills/modulcontrol-secrets/modulcontrol-secrets.env`.
  Файл не найден/нечитаем → exit 10 с явной диагностикой «ЕДИНСТВЕННЫЙ разрешённый
  источник» (ossfs НЕ предлагается, путь на OSS в резолюции отсутствует).
- Легаси-ossfs путь (`SECRETS_LEGACY_OSS`) в резолюции НЕ участвует: наличие файла там
  даёт только WARNING «ИГНОРИРУЕТСЯ и НЕ является источником» (содержимое не читается
  никогда) — помогает заметить и удалить опасный остаток.
- `MC_SECRETS_FILE` в обычном запуске ИГНОРИРУЕТСЯ с громким WARNING; переопределение
  источника разрешено ТОЛЬКО при ЯВНОМ режиме `MC_BOOT_ISOLATED_TEST=1` И заданном
  `MC_SECRETS_FILE` (само наличие переменной тестовый режим НЕ включает;
  `MC_BOOT_ISOLATED_TEST` вне {0,1} → exit 10; тест-режим без `MC_SECRETS_FILE` → exit 10).
- НОВАЯ проверка: `MC_FERNET_KEY ≠ публичный дефолт` (раньше проверялся только JWT).
- Шаг 1.0.6 maintenance-lock и шаги 1–6 НЕ менялись (дифф v2→v3: только шапка,
  доки переменных и блок 1.0.5).

### 20.3 Изолированный стенд (74/74 PASS)

Стенд: `/home/z/.rt-tests/single-source/` (bench-копия bootstrap с единственной sed-заменой
пути PFS на bench-путь; синтетические ключи; DRY_RUN; SKIP_DB_CHECK; порт 3999; symlink
app/; maintenance_lock.sh байт-идентичен живому). Значения синтетических ключей не покидали
стенд; все логи просканированы на утечки (0 находок).

- Регрессии загрузочной цепочки 37/37 (§4 задачи): R1 PFS валиден → OK (источник
  «protected pfs», полный гейт до DRY-RUN); R2 PFS нечитаем → exit 10; R3 PFS отсутствует +
  легаси-OSS присутствует → exit 10, OSS игнорируется (окно теста защищено: синтетический
  файл содержал публичные дефолты, health живого backend 200 до/после); R4 PFS отсутствует +
  `MC_SECRETS_FILE` задан → exit 10 (override объявлен игнорируемым); R5 явный тест-режим
  с тестовым файлом → OK (+5b без файла → exit 10, +5c невалидный флаг → exit 10);
  R6 один ключ отсутствует/пуст → exit 10 (×3 варианта); R7 публичный дефолт → exit 10
  (JWT и FERNET отдельно); R8 JWT==FERNET → exit 10; R9 значения секретов отсутствуют во
  всех 13 логах; R10 supervisor/self-heal следуют тем же правилам (spawn-spec через bun =
  `bash bootstrap.sh :3010` без --reload; секретных переменных вне bootstrap нет;
  dev.sh → bun run dev → bootstrap.sh).
- Maintenance-lock 37/37 (§3 задачи): L1 штатные acquire/release/status (fresh→exit 2,
  free→exit 0); L2 живой lock → bootstrap exit 11 ДО любых манипуляций venv/БД (строки
  «backend dir:»/DRY-RUN отсутствуют), lock не снят, после release старт проходит;
  L3 восстановление после гибели владельца: orphan → status «orphan», acquire заменяет
  (NOTE), bootstrap авто-снимает и стартует; stale (истёк TTL) → аналогично; L4 release
  чужого lock без --force → REFUSED exit 2, lock сохранён; --force → снят; L5 malformed
  lock → status «malformed», bootstrap снимает с WARNING и проходит; параллельные acquire
  (истинный ранс, оба держателя живы) → ровно один ACQUIRED(0), один REFUSED(2) — noclobber
  работает; нецелочисленный ttl → exit 3; неизвестная команда → exit 3; диагностика всех
  сценариев без значений секретов.

### 20.4 Внедрение без рестарта (cutover)

- Откаты созданы ДО деплоя: `bootstrap.sh.pre-singlesource-20261013-1930` в
  `/home/sync/modulcontrol-hardening-20261013/rollback/` (ossfs) и
  `/home/user_skills/modulcontrol-secrets/rollback/` (PFS, 600) — оба байт-идентичны
  живому v2 (sha256 1d013d41…).
- Деплой: кандидат v3 (sha256 7746af46…) скопирован в живой путь ПОСЛЕ стенд-валидации;
  задеплоенный файл байт-идентичен кандидату; `bash -n` OK;
  maintenance_lock.sh не менялся (байт-идентичен стенду).
- DRY-RUN живого гейта v3 на РЕАЛЬНОМ PFS: exit 0 — «секреты загружены (fail-closed OK)
  из: protected pfs (PolarFS, mode-enforced)», БД цела (237 MB), app.main импортируется;
  значений секретов в логе нет; PID 3185 и /health 200 до/после.
- Вступает в силу при СЛЕДУЮЩЕМ старте backend (бут контейнера или self-heal после
  гибели процесса): single-source резолюция v3. Текущий процесс (запущен v2 в 17:35)
  работает с уже загруженным env; ключи те же (PFS == env процесса, см. §20.6), поэтому
  поведение идентично. Рестарт не требовался и не выполнялся.

### 20.5 Восстановление и архив

- `repo.tar` обновлён ПОСЛЕ стенд-валидации v3 (repo_tar_tool.py update): validate =
  VALID, freshness 21/21, БД BACKUP_OK/ok/128 таблиц; scan-secrets — только эвристики по
  ИМЕНАМ переменных (`.env` с единственным DATABASE_URL, упоминания имён в коде/worklog);
  байтовый скан ЗНАЧЕНИЙ обоих ключей по архиву (защищённый процесс): 0 вхождений.
- Распаковка во временный каталог: bootstrap v3 sha == живому; имён с «secret» в архиве
  0; файл секретов и его содержимое в архив ОТСУТСТВУЮТ. Поведение распакованной копии:
  PFS отсутствует → exit 10 «ЕДИНСТВЕННЫЙ разрешённый источник» (ossfs не предлагается);
  тест-режим с несуществующим файлом → exit 10; PFS присутствует → полный гейт до
  DRY-RUN с источником «protected pfs».
- Инструкция восстановления §19.6 ОСТАЁТСЯ в силе без изменений (та же единственная
  pfs-копия; формат файла и права не менялись). Полный lifecycle-тест пересоздания
  контейнера не выполнялся — см. §20.6.

### 20.6 Остаточные риски / NOT VERIFIED (честно)

- Персистентность PFS при ПОЛНОМ пересоздании контейнера — NOT VERIFIED (наследуется
  из §19.7; lifecycle-тест запрещён). При потере pfs-копии восстановление — §19.6 п.2.
- Полный lifecycle-тест восстановления контейнера (архив → новый контейнер → бут) —
  NOT VERIFIED; проверена только распаковка и поведение загрузочной цепочки на стенде.
- `scripts/start_pilot.sh` не проходит через bootstrap (production-only, операторские
  env) — принято и задокументировано в §20.1; в этом цикле production не активировался.
- Финальные инварианты цикла (ключи/MFA/канон/бэкапы) — см. отчёт цикла в worklog.

## 21. BOOTSTRAP V3 ACTIVATION & TEST-OVERRIDE ISOLATION (14.10.2026, 04:16–05:0x UTC)

Завершение §20: bootstrap v3 прошёл проверку ОБЫЧНЫМ запуском (контролируемый перезапуск
backend через штатный supervisor), а тестовый override вынесен из боевого bootstrap в
отдельный `bootstrap_test.sh`. Ключи не менялись, Fernet-данные не мигрировали,
контейнер не пересоздавался, `production` не включался. Значения секретов нигде не
выведены (только SET/UNSET, MATCH/MISMATCH, булевы дайджест-сравнения).

### 21.1 Аудит тестового обхода (факты)

- `MC_BOOT_ISOLATED_TEST` / `MC_SECRETS_FILE` в коде читал ТОЛЬКО `bootstrap.sh`; ни
  supervisor, ни instrumentation, ни `.zscripts/dev.sh`/`start.sh`, ни backend
  `start.sh`/`package.json` их не задают (grep 0). НО: `backend-supervisor.ts`
  наследует окружение Next.js (`...process.env`), поэтому флаг мог бы попасть в
  боевой запуск из ambient-env; единственное подтверждение тестового режима — значение
  переменной → изоляция НЕДОСТАТОЧНА. Подтверждение реальности наследования: в ambient
  присутствует неожиданный `DATABASE_URL=file:...` (санитизируется шагом 1.0).
- `scripts/start_pilot.sh` — production-only entrypoint (fail-fast гейты, файлы
  секретов не читает, тест-переменные не принимает) — противоречивого пути не создаёт.
- Правила обычного запуска и self-heal идентичны: обе ветки идут через один
  `spawnBackend()` (instrumentation при старте сервера + `/api/mc/**` прокси при 502).

### 21.2 Боевой bootstrap v3.1 (шаг 1.0.5)

- Тестовая ветка УДАЛЕНА: `MC_BOOT_ISOLATED_TEST` с любым непустым значением кроме "0"
  → fail-closed отказ (exit 10) с указанием на `bootstrap_test.sh`.
- `MC_SECRETS_FILE` в бою игнорируется с громким WARNING, файл НЕ читается никогда.
- НОВОЕ: ambient `MC_JWT_SECRET`/`MC_FERNET_KEY` сбрасываются перед загрузкой файла
  (ключи приходят ТОЛЬКО из защищённого PFS; смешивание исключено).
- Всё остальное (единственный источник PolarFS, проверки ключей, maintenance-lock,
  шаги 1–6) — без изменений относительно §20.

### 21.3 bootstrap_test.sh — единственная точка тест-override (TEST-ONLY)

Независимые условия изоляции (каждое проверяется отдельно): IA явный флаг ровно "1";
IB явный `MC_SECRETS_FILE`; IC файл ≠ боевой PFS / каталог PFS / легаси-ossfs
(realpath); ID явный sqlite `DATABASE_URL` ≠ рабочая БД и ≠ рабочий `data/` каталог;
IE боевой порт 3010 запрещён в аргументах; IF проверки ключей идентичны боевым
(не ослаблены); IG ambient-ключи сбрасываются; IH maintenance-lock сохранён.
Файл НИ ОДНОЙ production-точкой запуска не вызывается (wiring-тест §21.5).

### 21.4 Контролируемая активация (окно обслуживания 59 с)

- Предоперационно: git HEAD `89324bcd` (dirty — runtime-DB/worklog, ожидаемо);
  backend HEALTHY, frontend 200; свежая копия БД через SQLite Backup API
  (`/home/sync/modulcontrol-pre-activation-20261014-0455/`, integrity ok, 128 таблиц);
  PFS 700/600, JWT/FERNET в файле, дайджест-сравнение env(PID 3185) == PFS →
  MATCH/MATCH; rollback-копии v3 в оба rollback-каталога
  (`bootstrap.sh.pre-activation-20261014-0456`); деплой v3.1 + `bootstrap_test.sh`
  (cmp/bash -n); DRY-RUN живого гейта v3.1 на реальном PFS → exit 0.
- Окно (единая shell-сессия): lock acquire (fresh) → отказ bootstrap exit 11 при
  живом lock (эквивалент попытки self-heal; DRY_RUN — без ручного uvicorn) → ожидание
  границы scheduler-тика (05:00:00) → SIGTERM 3185 → 0 процессов uvicorn/workers/
  держателей БД → повторный отказ exit 11 → lock release (free) → триггер штатного
  self-heal через `/api/mc/**` → backend HEALTHY. Новый PID **9914** (≠ 3185);
  supervisor.log:2330 «из: protected pfs (PolarFS, mode-enforced)»; env(9914):
  JWT/FERNET SET и digest-MATCH с PFS, `MC_SECRETS_FILE`/`MC_BOOT_ISOLATED_TEST`
  UNSET. TS 04:59:23Z → 05:00:22Z.

### 21.5 Проверки после запуска (все без вывода значений)

- Стенд-регрессии ДО активации: 54/54 PASS (`/home/z/.rt-tests/bootv3-activation/`):
  боевой гейт B1–B7e; гарды тест-копии T1–T8; maintenance-lock L1–L5b; wiring W1–W4;
  утечки S1–S3 (значения синтетики в 0 логах; боевые пути в 0 логах).
- Живой гейт после активации: MC_SECRETS_FILE с публичными дефолтами → WARNING +
  источник protected pfs + DRY-RUN OK (файл не прочитан — иначе был бы отказ на
  дефолте); легаси-OSS файл `/home/sync/modulcontrol-secrets.env` отсутствует.
- Токены в памяти: HS256 {sub,org,typ=access,iat,exp,iss=modulcontrol}; токен,
  подписанный действующим ключом → `/api/v1/auth/me` 200 (user.id==sub); токен с
  публичным дефолтом → 401. Реальные пароли/MFA-коды не использовались.
- MFA: 1 непустой `users.mfa_secret`, расшифрование текущим ключом (derive
  sha256→urlsafe_b64, как `app/services/connectors.py::_fernet`) → OK=1 FAIL=0,
  БД открыта только в mode=ro (записей нет).
- Состояние: health HEALTHY 7/7 (DATABASE/WORKER/SCHEDULER/OUTBOX/STORAGE/BACKUP/
  AI_PROVIDER = OK), frontend 200, `/api/openapi.json` 200, новых ошибок загрузки/
  расшифрования в supervisor.log нет.

### 21.6 Бизнес-данные и восстановление

- Инварианты (read-only): integrity ok, 128 таблиц; users 16, organizations 8,
  projects 1397, quotes 658, contracts 80, purchase_orders 1105, po_items 1109,
  clients 153, rfqs 133, documents 227, costs 450, revenues 6, acts 1 — без
  изменений относительно business-baseline и §20; PO-2025-0192: заголовок 753 340 ₽,
  сумма позиций 763 340 ₽, расхождение D-10 = 10 000 ₽, статус PARTIALLY_RECEIVED —
  НЕИЗМЕНЕНЫ; `quote_readiness_policy`: 0 явных переопределений → дефолт WARN.
- repo.tar обновлён валидатором (repo_tar_tool.py update) ПОСЛЕ всех проверок: архив
  содержит bootstrap v3.1 + bootstrap_test.sh + §21; файла секретов и значений ключей
  в архиве нет (scan-secrets + байтовый скан значений). Полный lifecycle-тест с
  пересозданием контейнера НЕ выполнялся (см. §20.6, §21.7).

### 21.7 Остаточные риски / NOT VERIFIED (честно)

- Полный lifecycle-тест восстановления контейнера — NOT VERIFIED (запрещён; наследуется
  из §19.7/§20.6). Персистентность PFS при полном пересоздании контейнера — NOT VERIFIED.
- `scripts/start_pilot.sh` остаётся вне единого гейта (production-only; не активировался).
- Offsite-копия full-бэкапа 20261013-173613 в `/home/sync/modulcontrol-guard/`
  отсутствует (локальная копия валидна; компенсировано свежей
  pre-activation-копией в /home/sync) — рекомендация: возобновить регулярный offsite.
- Отсутствие внешней копии двух значений секретов вне песочницы — риск, принятый
  владельцем (см. §19/§20); при потере обеих копий — MFA re-enroll + перелогины.
  [ИСПРАВЛЕНО В §22.6: подтверждение владельца в переписке отсутствует — статус
  изменён на OWNER ACTION REQUIRED]

## 22. RECOVERY READINESS GATE & CLOSEOUT (14.10.2026, 06:26–08:1x UTC)

### 22.1 Проверка состояния (gate-цикл)

- Git: HEAD `0b2f15e` на старте gate-цикла (рабочее дерево — только runtime-артефакты);
  07:19 платформенный коммит `6e99e3e` (ротация бэкапов 050027, worklog §21-записи,
  tool-results).
- repo.tar: 433 418 240 B, sha256 `b857b197…` == манифесту; validate → **VALID**, 0
  problems; freshness 21/21; members 739; встроенная БД BACKUP_OK/integrity ok/128
  таблиц; canon PO-2025-0192 match.
- bootstrap v3.1 (`99c366c6…`), bootstrap_test.sh (`62a82da7…`), §21 — идентичны
  архивным копиям (sha-сверка). Runbook live == archive.
- PFS `/home/user_skills/modulcontrol-secrets/`: 700/600; значения не читались.
  Legacy `/home/sync/modulcontrol-secrets.env` отсутствует. Процесс backend 9914:
  JWT **MATCH** / FERNET **MATCH** с PFS; MC_SECRETS_FILE/MC_BOOT_ISOLATED_TEST
  UNSET; supervisor.log: «из: protected pfs (PolarFS, mode-enforced)».
- Backend HEALTHY 7/7; frontend 200; OpenAPI 200. Offsite 20261014-050027 свежий
  (health: BACKUP latest_age_h 1.4).
- Прежние валидные архивы сохранены: 11 × repo.tar.backup-*.tar — не удалялись.

### 22.2 Изолированная проверка восстановления (вне рабочего проекта)

- Распаковка repo.tar во временный каталог (`/home/z/.rt-tests/recovery-gate-…`):
  tar чистый, 739 файлов/341 каталог; sha 6/6 критичных членов (bootstrap.sh,
  bootstrap_test.sh, runbook, repo_tar_tool.py, supervisor.ts, app/main.py) ==
  живым; `bash -n` обоих bootstrap-скриптов OK.
- Секреты: файлов секретов в архиве НЕТ (поиск по именам пуст; единственный `.env`
  — только DATABASE_URL локального пути). Байтовый скан РЕАЛЬНЫХ значений обоих
  ключей по всем 739 файлам → **0 вхождений (CLEAN)**; значения в память процессов
  попадали, не выводились и на диск в тестовый каталог не копировались.
- Fail-closed матрица на bench-копии bootstrap (пути подменены, синтетические
  ключи, MC_BOOTSTRAP_DRY_RUN=1) — **11/11 PASS**: R1 PFS отсутствует → exit 10;
  R2 легаси-OSS присутствует → WARNING, не источник, exit 10; R3 MC_SECRETS_FILE
  (с ловушкой невалидного bash) → WARNING «ИГНОРИРУЕТСЯ», файл не прочитан, exit 10;
  R4 MC_BOOT_ISOLATED_TEST=1 → exit 10; R5 публичные дефолты → exit 10; R6
  JWT==FERNET → exit 10; R7 валидные синтетические → exit 0, «protected pfs»,
  полный гейт до DRY-RUN; R8 пустые → exit 10; R9 частичный файл + ambient FERNET →
  exit 10 без смешивания; R10 ambient-мусор + валидный файл → exit 0, ambient
  сброшен, утечек нет; R11 БД отсутствует → exit 10.
- Встроенная БД архива: integrity ok, 128 таблиц; **21/21 инвариантов** — счётчики
  == business-baseline (organizations 8, users 16, projects 1397, quotes 658,
  contracts 80, purchase_orders 1105, po_items 1109, clients 153, rfqs 133,
  documents 227, costs 450, revenues 6, acts 1); PO-2025-0192: 753 340 ₽ /
  763 340 ₽ / D-10 10 000 ₽ / PARTIALLY_RECEIVED; `quote_readiness_policy`: 0
  явных → WARN; mfa_secret расшифровывается текущим FERNET: OK=1 FAIL=0 (ro, без
  записей). INFO: суммы costs/revenues отличаются от базлайна 11.10 — легитимный
  дрейф пилотной активности при неизменных счётчиках строк.

### 22.3 Бэкапы и восстановительный сценарий

- **Последняя валидная post-rotation копия: `20261014-050027`** — local full
  (манифест: db sha OK/integrity ok, storage sha OK) + offsite
  `offsite-backups/modulcontrol-20261014-050027.db`, sha идентичны (`1f707d1f…`).
- 7 копий проверены (mode=ro): integrity ok, 128 таблиц, canon 753340 — offsite
  173613/050027; local full 131338/132743/173613/050027 (манифесты всех 4 сходятся
  с файлами); post-rotation 132743 (/home/sync); pre-activation 0455 (/home/sync);
  встроенная БД архива (ae78541c…, Backup API-копия на сборку 05:07).
- Причины отсутствия «прежней» offsite-копии: ретенция **KEEP_OFFSITE=2**
  (maintenance_service.py) — копия 171304 штатно вытеснена 173613; каталог
  `/home/sync/modulcontrol-guard` вообще не является offsite-целью
  (OFFSITE_DIR=/home/z/my-project/offsite-backups); пауза ритуала 17:36→05:00
  закрыта штатным daily-воркером. Уточнение к §21.7: offsite-копия 173613
  существует с 17:36:21 13.10.
- Ключи, необходимые после восстановления: действующая пара
  **MC_JWT_SECRET + MC_FERNET_KEY** (доказано mfa-расшифровкой встроенной БД
  текущим FERNET). Восстановление совместимой конфигурации без хранения секретов
  в архиве — возможно: bootstrap v3.1 в архиве читает единственный источник PFS.
- Restore-скрипты restore_db.sh/restore_full.sh — в репо и в архиве; rollback-копии
  bootstrap (`7746af46…`, v3 pre-activation) — в двух защищённых каталогах
  (/home/sync/modulcontrol-hardening-20261013/rollback/ и
  /home/user_skills/modulcontrol-secrets/rollback/, cmp-идентичны).

### 22.4 Reconcile 54 тестов bootstrap v3.1

- Фактическая разбивка раннера `/home/z/.rt-tests/bootv3-activation/run_bench.sh`
  (54 `ok()`-проверки, exit 0 требует FAIL=0): **B=16, T=14, L=17, W=4, S=3 → 54**.
  Уникальных ID-префиксов 52: L2 и L4 несут по ДВА различных утверждения («отказ
  до манипуляций с venv/БД»; «lock сохранён после REFUSED») — двойного учёта нет,
  T8 учтён один раз (в группе T). Пересечений групп нет.
- Заявленная разбивка «17+14+17+4+3 (=55)» содержала арифметическую ошибку в
  группе B: фактических боевых проверок **16** (B1, B2, B3, B3b, B3c, B4, B4b, B5,
  B5c, B5d, B6, B7-equal, B7-empty, B7-miss, B7-defj, B7-deff). Итог «54/54 PASS»
  верен; код раннера НЕ менялся.
- Контрольные повторы (изолированный стенд: синтетические ключи, bench-БД 8 KB,
  DRY_RUN во всех боевых случаях, сервер/SMOKE-организации не создаются):
  1) `rerun-20261014.log` — полный прогон, завершён во время инфраструктурного
     сбоя инструментов: **PASS=54 FAIL=0**;
  2) `rerun-closeout2-074307.log` (+ `.exitcode`) — контролируемый прогон с
     фиксацией: **exit=0, PASS=54 FAIL=0**; в логе 0 вхождений рабочих путей и
     значений ключей; разбивка B16/T14/L17/W4/S3 подтверждена из лога.
- Уточнение §21.7: «риск отсутствия внешней копии ключей принят владельцем» —
  подтверждение владельца в фактической переписке ОТСУТСТВУЕТ; статус изменён на
  **OWNER ACTION REQUIRED** (см. §22.6).

### 22.5 Инфраструктурный сбой инструментов (честно)

- ≈06:45–07:34 UTC транспорт инструментов песочницы был недоступен (все вызовы
  падали на transport-уровне). Проверки §22.1–§22.3 выполнены до сбоя; запуск
  контрольного повтора раннера пережил сбой и завершился полностью (лог полный,
  PASS=54 FAIL=0), но exit code не был захвачен — поэтому выполнен повторный
  контролируемый прогон (§22.4, closeout2). Документирование gate-цикла (worklog,
  §22, обновление архива) выполнено в цикле CLOSEOUT после восстановления
  инфраструктуры. Фоновые процессы песочница убивает при завершении tool-вызова —
  длинные прогоны выполнять только в foreground.

### 22.6 Статусы предусловий lifecycle-теста

| Предусловие | Статус |
|---|---|
| Независимая вне-контейнерная копия действующей пары ключей (MC_JWT_SECRET + MC_FERNET_KEY) | **OWNER ACTION REQUIRED** — подтверждения владельца нет |
| Персистентность PolarFS `/home/user_skills` при полном пересоздании контейнера | **NOT VERIFIED** — уточнить у платформы |
| Lifecycle-тест пересоздания контейнера | **BLOCKED UNTIL OWNER AUTHORIZATION** |
| Контрольный повтор 54 тестов | **PASS** (closeout2-074307: exit=0, 54/54; + независимый rerun-20261014) |

Ручные действия владельца перед lifecycle-тестом:
1. Сохранить действующую пару ключей в независимое защищённое хранилище ВНЕ
   контейнера и явно подтвердить в чате (значения агенту не передавать; источник —
   защищённый PFS-файл; выполняет владелец лично).
2. Уточнить у платформы персистентность `/home/user_skills` при пересоздании
   контейнера; если не гарантирована — владельческая копия из п.1 единственный
   источник восстановления.
3. Дать отдельное явное разрешение на пересоздание контейнера (после п.1–2), с
   окном обслуживания.
4. (Рекомендация) Решить судьбу `scripts/start_pilot.sh` (production-only, вне
   единого гейта): удалить или включить в гейт.
5. После lifecycle-теста — подтвердить результат в чате (фиксация в runbook +
   обновление архива валидатором).

**Полный lifecycle-тест пересоздания контейнера НЕ ПРОВОДИЛСЯ** (запрещён без
отдельного разрешения владельца; план теста — §22.6/шаги в отчёте gate-цикла:
владельческая копия ключей → свежий бэкап → фиксация инвариантов → validate
архива → разрешение владельца → пересоздание → post-проверки PFS/bootstrap/health/
MFA/инвариантов → откат без опоры на непроверенную persistence).

### 22.7 Итог gate + closeout

- **PASS**: состояние (HEAD/архив/bootstrap/health/PFS MATCH); изолированное
  восстановление (739 members, checksums, CLEAN-скан секретов, fail-closed 11/11,
  инварианты встроенной БД 21/21); бэкапы (7 копий целы, последняя валидная
  050027 local+offsite, причины offsite-ротации установлены); reconcile 54
  (B16/T14/L17/W4/S3); контрольные прогоны 54/54 ×2 (exit=0).
- **FAIL**: нет.
- **NOT VERIFIED**: полный lifecycle-тест пересоздания контейнера (запрещён);
  персистентность PFS при пересоздании.
- Блокирующие условия lifecycle-теста: отсутствует владельческая копия ключей;
  отсутствует отдельное разрешение владельца; (рекомендация до теста) подтверждение
  персистентности PFS платформой.
