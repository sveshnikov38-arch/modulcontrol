# FINAL REVIEW GATE — MODULCONTROL REBUILD W2-12D (RECREATED)

**Аудит:** независимая проверка заново восстановленной реализации W2-12D перед решением о merge/deploy.
**Режим:** READ-ONLY. Изменений кода, миграций, веток, коммитов и контрольных точек не вносилось; merge/push/deployment/restart/reload/activation не выполнялись; reconciliation `--apply` не запускался; live :3010, production-БД и постоянная SMOKE-организация не затрагивались; секреты не выводились.
**Дата аудита:** 2026-10-21, 19:32 UTC. **Каталог аудита:** `audits/AUDIT-REBUILD-W2-12D-FINAL-GATE-20261021T1932Z/` (новый, уникальный; существующие материалы не перезаписывались).
**Метод:** проверены реальные Git-объекты (не текстовые отчёты), MANIFEST всех 5 контрольных точек (SHA-256 + размер каждого файла), клонирование bundle в пустые каталоги, чтение фактического кода этапов A/B/C и тестов; существующие логи использованы без повторных широких прогонов.

---

## §1. Верификация коммитов (реальные Git-объекты)

### Backend — рабочий контур `/home/z/rebuild-w2-12d/mini-services/modulcontrol-backend`, ветка `w2-12d-rebuild`

| Коммит | Роль | Родитель (`%P`) | Дата автора | cat-file |
|---|---|---|---|---|
| `4e5d73832aa8677b0dbb397d6a41e0b9a1e73d5a` | база (W2-12B, ветка `w2-12-c9r1-c10`) | `a6f40d7ddcdf…` | 2026-10-20T11:48:56Z | commit ✓ |
| `e13e6b00c97a626695dcf2fcff5d09496dfe4eb1` | Этап A | `4e5d738…` | 2026-10-21T17:48:55Z | commit ✓ |
| `c139967c578aed9ae020ea4fc9da1cf8bf79645a` | Этап B | `e13e6b00…` | 2026-10-21T17:54:18Z | commit ✓ |
| `2d958afad5f886cb97343579b39f8d8ed3e19020` | Этап C = HEAD | `c139967c…` | 2026-10-21T17:59:31Z | commit ✓ |

- `git fsck --full` — exit 0; `git status --porcelain` — пусто (дерево чистое); reflog чист: 4e5d738 → e13e6b00 → c139967c → 2d958af, без reset/rewrite.
- Dangling-объекты (5 merge-коммитов) — **объяснены**: даты author/committer 2026-10-18T20:01–20:13, родители `ac4514f` (эпоха W2-4) — остатки исходной разработки, унаследованные из checkpoint-архивов; к REBUILD отношения не имеют (первичный осмотр ошибочно показал тему HEAD — причина: commit не был передан в `git log`; перепроверено корректно).
- Remote-ов нет → push технически невозможен.

### Frontend — рабочий контур `/home/z/rebuild-w2-12d/frontend`, ветка `w2-12d-rebuild`

| Коммит | Роль | Родитель | Дата автора | cat-file |
|---|---|---|---|---|
| `6119bbf895d393b6d8bb6d5cb52adb45b87dd3cf` | база (C-9-R1) | `849a0d6a66ce…` | 2026-10-20T11:11:08Z | commit ✓ |
| `4cb56e84aa64fc538b4f16fd20ca27dcc85f7f4b` | Этап A = HEAD | `6119bbf…` | 2026-10-21T17:49:01Z | commit ✓ |

- `git fsck --full` — exit 0; статус чистый. Единственный dangling — `9d6966b8` «WIP on w2-12d-rebuild» (stash 17:48:24, за 37 c до коммита этапа A); `git diff 9d6966b8 4cb56e84` **пуст** — stash-дерево идентично финальному коммиту, потерь нет.
- Tracking: `origin` = локальный bundle `POST-RESTORE-R1-20261020T1856Z/frontend-w2-12-c9r1-c10.bundle`; ветка «ahead 1», tracking ref остался на `6119bbf` → **push не выполнялся**. Файл bundle не изменён (mtime 20.10 19:07; SHA-256 `793c6900…b1673` совпадает с MANIFEST POST-RESTORE-R1).

### Scope коммитов (git diff между этапами)

- Этап A (backend): ровно 8 файлов — `app/api/v1/documents.py`, `app/core/db_errors.py`, `app/core/idempotency.py` (исключение пути), `app/models/documents.py`, `app/services/document_service.py`, `app/services/document_version_idempotency.py` (новый), миграция `migrations/versions/20261021_1700-c9d0e1f2a3b4_…py` (новая), тест `regression_document_version_idempotency_w12d.py` (новый). 1034+/37−.
- Этап B: ровно 4 файла — `documents.py`, `app/services/commit_outcome.py` (новый), `document_version_idempotency.py`, тест `regression_document_version_commit_outcome_w12d.py` (новый). 530+/16−.
- Этап C: ровно 3 файла — `app/services/storage_reconciliation.py` (новый), `scripts/reconcile_storage_orphans.py` (новый), тест `regression_storage_reconciliation_w12d.py` (новый). 623+.
- Frontend этап A: ровно 2 файла — `src/lib/mc-api.ts`, `src/components/mc/document-viewer.tsx`. 95+/26−.
- Файлы финансовой логики, RBAC-матрицы, прав и seed в диффах **отсутствуют**; документный контур использует существующее право `document.upload` (новых прав нет).

**CODE_INTEGRITY: PASS**

---

## §2. F-1 — неопределённый исход COMMIT (Этап B, фактическая реализация)

Проверены `app/services/commit_outcome.py` (118 строк), `app/services/document_version_idempotency.py`, endpoint `POST /documents/{id}/versions` (`app/api/v1/documents.py:95–213`), модель и миграция.

1. **Различение трёх исходов** — `CommitOutcome` = CONFIRMED_COMMIT / CONFIRMED_ROLLBACK / INDETERMINATE.
   - CONFIRMED_COMMIT: `commit()` вернулся успешно **или** проверка в НОВОЙ сессии (`SessionLocal`, отдельное соединение) нашла строки → «коммит применился, подтверждение потеряно» → 200.
   - CONFIRMED_ROLLBACK: только тройное условие — проверка новой сессии показала отсутствие строк (`verified is False`) И локальный `rollback()` завершился успешно И диалект в `_ABSENCE_PROOF_DIALECTS = {"sqlite"}` → компенсация файла + 500 VERSION_UPLOAD_FAILED с `compensation_error` в details.
   - INDETERMINATE — всё прочее.
2. **Когда допустимо удаление файла** — только после достоверного CONFIRMED_ROLLBACK; компенсация `compensate_orphan_storage` перед удалением проверяет живые ссылки в свежей сессии (файл действующей версии не удалит), идемпотентна, ошибки удаления возвращаются текстом в details/лог (не замалчиваются).
3. **Независимая сессия** — `verify_version_committed` открывает собственную `SessionLocal`; проверка выполняется только при исключении из `commit()`.
4. **Проверочная сессия не может прочитать БД** → `verified=None` → ни CONFIRMED_COMMIT, ни CONFIRMED_ROLLBACK → INDETERMINATE (отсутствие строки при недоступной проверке доказательством не считается).
5. **Сохранность файла при INDETERMINATE** — 503 `VERSION_OUTCOME_INDETERMINATE`, файл не удаляется (удаление потенциально действующего файла запрещено), успех не заявляется, в details машинно-читаемые `storage_key`, `content_sha256`, `idempotent`, путь разрешения и `manual_check`.
6. **Дубли при повторе того же ключа исключены** — запись `document_version_idempotency` и версия создаются в ОДНОЙ транзакции (`version_id` проставляется до коммита); повтор после INDETERMINATE либо переигрывает ту же версию, либо атомарно создаёт единственную. Гонка закрывается UNIQUE (organization_id, document_id, key_hash) + перечитыванием победителя; проигравший при незавершённой операции победителя получает retryable 409 `IDEMPOTENCY_REQUEST_IN_PROGRESS`.
7. **Тест этапа B (22/22 PASS, лог в checkpoint)** моделирует сценарии на РЕАЛЬНОМ поведении транзакции: (1) commit применён, затем исключение → CONFIRMED_COMMIT + HTTP-повтор с тем же ключом → 200 той же версии без нового файла; (2) отказ до применения + отсутствие строк → CONFIRMED_ROLLBACK + компенсация; (3) проверка недоступна → INDETERMINATE, файл сохранён; (4) смоделированный PG-диалект: absence → INDETERMINATE; (5) legacy без ключа — файл сохраняется, гарантии не заявляются. Синтетические исключения до COMMIT как доказательства не используются.
8. **SQLite/PostgreSQL** — absence-доказательство обосновано только для SQLite (единый файл, нет реплик); PostgreSQL в `_ABSENCE_PROOF_DIALECTS` не включён, тест 4 фиксирует консервативный INDETERMINATE. Классификатор `db_errors.py` распознаёт pgcode 23505, но готовность PG не заявляется (`verified_dialect: False`).

**SQLITE_COMMIT_AMBIGUITY: PASS** (в границах проверенного диалекта SQLite; PostgreSQL — NOT_VERIFIED, заявлений готовности нет)

---

## §3. F-2 — безопасная reconciliation (Этап C, фактическая реализация)

Проверены `app/services/storage_reconciliation.py` (293 строки) и `scripts/reconcile_storage_orphans.py` (84 строки).

- **Dry-run по умолчанию** — CLI `--apply` = `store_true`, по умолчанию False; `run_reconciliation(apply=…)` явный kwarg; dry-run только чтение ФС/БД.
- **Отказ `--apply` в production/неподтверждённых средах** — `apply_gate` требует: (1) маркер `MODULCONTROL_TEST_STORAGE_ROOT` (в живом контуре отсутствует → отказ exit 2 ДО удаления); (2) каталог storage И файл БД (из `MC_DATABASE_URL`, только SQLite-схемы) строго внутри корня (`Path.resolve()` — симлинки раскрываются, симлинк наружу → отказ); (3) файл БД существует. Подмена корня без фактического размещения → отказ (тест ▶3). **BLOCKER отсутствует**: в live-контуре MC_DATABASE_URL указывает вне любого тестового корня → отказ гарантирован; URL не-SQLite/пустой → fail-closed.
- **Канонизация путей** — `_inside()` через `.resolve()` обоих путей; неоднозначные/несуществующие конфигурации → отказ.
- **Пути внутри тестового корня не выдаются за доказательство отсутствия писателей** — TCP-порты, тихое окно и отсутствие RUNNING jobs **вообще не используются** как условие разрешения; декларативных флагов (`--maintenance`/`--offline`) в коде нет (argparse-тест: неизвестный флаг → exit 2); отчёт содержит честную оговорку: повторная проверка ссылки «НЕ является полной гарантией против всех гонок»; RUNNING jobs при --apply → дополнительный запрет; QUEUED → предупреждение в отчёт.
- **Гонка «скан → появилась ссылка»** — повторная ГЛОБАЛЬНАЯ проверка (ссылка любой организации защищает) в свежей сессии непосредственно перед каждым удалением → `KEEP_REFERENCED`, файл остаётся (тест ▶6).
- **Ошибки** — удаление: action=ERROR, текст в отчёте, exit 1; отказы/сбой сканирования/БД: exit 2 fail-closed ДО удаления (тесты ▶4, ▶7).
- **Чужие файлы** — кандидат = файл без глобальной ссылки; org-скоуп только сужает область по префиксу `org-{id}/`; дефект «scoped delete чужих файлов» найден тестом этапа C и закрыт (тест ▶8).
- **Симлинки** — гейт отказывает на symlink наружу (resolve()); удаление `LocalStorage.delete` → `Path.unlink()` (сам симлинк, цель не затрагивается — безопасное направление).
- Тест этапа C: 29/29 PASS (лог в checkpoint). Проверка ссылок перед удалением обязательна и выполнена, но **не объявляется полной гарантией** — корректная честная формулировка.

**RECONCILIATION_PRODUCTION_GUARD: PASS**

---

## §4. Согласованность и регрессии

- **Контракт ключа** — backend читает заголовок `Idempotency-Key` (`documents.py:151`), frontend `apiUpload` шлёт тот же заголовок; новый ключ `crypto.randomUUID()` один раз на намеренную загрузку (`document-viewer.tsx`); повторы сети — с ТЕМ ЖЕ ключом. Путь `/api/v1/documents/{id}/versions` исключён из generic IdempotencyMiddleware (регулярка `^/api/v1/documents/[^/]+/versions$`), т.к. тот не сверяет содержимое.
- **409/503 согласованы** — коды `IDEMPOTENCY_KEY_CONFLICT` (409), `IDEMPOTENCY_REQUEST_IN_PROGRESS` (409, retryable), `VERSION_OUTCOME_INDETERMINATE` (503) идентичны на обеих сторонах; frontend: авто-ретрай только для 5xx≠503 и IN_PROGRESS (тот же ключ); конфликт и INDETERMINATE — явные тосты вызывающему, без автоматического повтора; polling READY/FAILED/SKIPPED сохранён.
- **Миграция ↔ модель** — `c9d0e1f2a3b4` (down_revision `b8c9d0e1f2a3` — цепочка W2-12A): колонки и UNIQUE-индекс `ux_document_version_idempotency_scope (organization_id, document_id, key_hash)` совпадают с моделью `DocumentVersionIdempotency`; upgrade идемпотентен (проверка существования), downgrade присутствует; `migrations_apply_from_zero` — PASS (включая «stamp head на существующей БД» и down-скрипт).
- **Scope соблюдён** — см. §1; regression-тесты C-9-R1/C-9 самим REBUILD не изменялись (отсутствуют в диффах), ожидания не переписывались; c9r1 44/44 и c9 52/52 PASS в финальной батарее.
- **Tenant isolation / права** — `_document_or_404` org-scoped (чужой документ → 404); запись идемпотентности скоупится (organization_id, document_id, key_hash) с защитой в глубину при переигрывании; reconciliation — глобальные ссылки (чужая ссылка защищает); право `document.upload` существующее, матрица ролей не расширена; VIEWER → 403 (тест ▶11).
- **Финансовая логика** — не затронута (ни один дифф этапов не содержит финансовых файлов); financial_canon 82/82 PASS (82 000 = 52 000 + 30 000; committed 763 340; PO 753 340; revenue 502 250); smoke 235/235, known_conflicts=0; тесты этапов фиксируют нулевые costs/revenues.
- **Логи тестов = MANIFEST** — все 74 файла 5 контрольных точек (включая логи батареи 20261021-180022Z и D-5 ×3) перечитаны: SHA-256 и размеры совпали с MANIFEST (74/74).
- **D-5** — первый прогон честно зафиксировал отказ (ro-копия канонической БД отсутствовала в дереве); восстановлена из offsite-бэкапа 18.10, SHA текущей копии `1e11c754…cbf9` совпадает с манифестом (проверено в рабочем дереве rebuild); повторные прогоны ×3: 235 PASS / 0 FAIL / 1 SKIP, exit 0.
- **PostgreSQL, S3** — NOT_VERIFIED, заявлений нет (задокументировано в отчёте этапа D и коде).

---

## §5. Контрольные точки (`/home/sync/…wave2-checkpoints/`)

| Контрольная точка | MANIFEST | Перечитано | Клон bundle → HEAD |
|---|---|---|---|
| REBUILD-W2-12D-BASELINE-20261021T1733Z | ✓ | 13/13 OK | backend → `4e5d738`, frontend → `6119bbf` |
| REBUILD-W2-12D-STAGE-A-20261021T1749Z | ✓ | 14/14 OK | backend → `e13e6b00`, frontend → `4cb56e84` |
| REBUILD-W2-12D-STAGE-B-20261021T1754Z | ✓ | 11/11 OK | backend → `c139967c` |
| REBUILD-W2-12D-STAGE-C-20261021T1759Z | ✓ | 6/6 OK | backend → `2d958afa` |
| REBUILD-W2-12D-STAGE-D-FINAL-20261021T1806Z | ✓ | 30/30 OK | backend → `2d958afa`, frontend → `4cb56e84` |

- Все клонирования — в ПУСТЫЕ каталоги /tmp; `git fsck --full` в клонах — без ошибок.
- Дополнительная сверка: tar рабочего дерева этапа C распакован и сравнён с `git archive 2d958afa` — **байт-идентично**.
- Ни одна существующая контрольная точка не перезаписывалась и не изменялась (проверка только чтение; запись шла исключительно в новый каталог аудита).

**CHECKPOINT_RECOVERABILITY: PASS**

---

## §6. РЕШЕНИЕ

| Проверка | Вердикт |
|---|---|
| `CODE_INTEGRITY` | **PASS** |
| `SQLITE_COMMIT_AMBIGUITY` | **PASS** (SQLite; PostgreSQL — NOT_VERIFIED) |
| `RECONCILIATION_PRODUCTION_GUARD` | **PASS** |
| `FRONTEND_BACKEND_CONTRACT` | **PASS** |
| `CHECKPOINT_RECOVERABILITY` | **PASS** |
| `READY_FOR_MERGE_SQLITE` | **YES** |
| `READY_FOR_DEPLOY_SQLITE` | **YES** — при обязательных предусловиях деплоя (см. ниже) |
| `POSTGRESQL_VERIFIED` | **NO** |
| `LIVE_SERVICES_TOUCHED` | **NO** |

**Заключение для владельца.** Все пять проверок гейта пройдены; BLOCKER не обнаружен. Реализация W2-12D RECREATED соответствует постановке (идемпотентность с корректным скоупом, три состояния исхода COMMIT с сохранением файла при неопределённости, fail-closed reconciliation без декларативных обходов), подтверждена реальными Git-объектами, MANIFEST-верифицированными контрольными точками и новой тестовой батареей на изолированных контурах (16/17 + D-5 ×3; единичный отказ D-5 задокументирован и устранён восстановлением SHA-верифицированной ro-копии). Решение о merge (`w2-12d-rebuild` backend → базовая линия, frontend → базовая линия) и deployment — за владельцем; автоматически ни merge, ни deploy, ни переключение веток не выполнялись.

**Обязательные предусловия деплоя (SQLite):**
1. Резервная копия production-БД до применения миграции `c9d0e1f2a3b4` (миграция аддитивная: новая таблица + UNIQUE-индекс; применить сначала на копию production-БД и сверить схему).
2. Reconciliation `--apply` в рабочем контуре остаётся ЗАПРЕЩЁННОЙ до отдельного решения владельца и реализуемого fencing/доказуемого offline-механизма.
3. Deploy не включает PostgreSQL/S3 — они остаются NOT_VERIFIED.
4. Учесть, что production-данные восстановлены из offsite-бэкапа 18.10 (состояние данных — отдельная операционная тема, не код).

---

## §7. Наблюдения (не блокирующие, исправление не требуется для гейта)

1. `recheck_reference(storage_key, organization_id=None)` — параметр `organization_id` не используется (проверка всегда глобальная — это корректно по смыслу; мёртвый параметр).
2. `run_reconciliation`: ветка `elif not report.mode:` — недостижима (mode устанавливается всегда). Косметика.
3. 503-details: текст `resolution` упоминает повтор «с тем же Idempotency-Key» и для запросов без ключа; флаг `idempotent: false` присутствует и позволяет клиенту отличить; frontend всегда шлёт ключ для загрузки версий. Риска нет; для legacy-потребителей не через UI ограничение задокументировано в docstring.
4. Frontend `origin` указывает на сохранённый bundle в POST-RESTORE-R1 — **никогда не пушить в него** (изменит артефакт контрольной точки); при необходимости backup после merge — в НОВЫЙ bundle.
5. ro-копия канонической БД для канонического контроля D-5 не предусмотрена прод-политикой архивации (вопрос владельцу, уже зафиксирован в FINAL-REPORT §8).
6. Массовая конкурентная нагрузка (десятки одновременных загрузок) не тестировалась — проверено 4 параллельных запроса; ограничение задокументировано.

## §8. Подтверждение соблюдения ограничений аудита

- Изменений кода/миграций/веток/коммитов/контрольных точек: **нет** (все операции — чтение; клонирование только в /tmp и новый каталог аудита).
- merge/push/deployment/restart/reload/activation: **не выполнялись**.
- reconciliation `--apply`: **не запускался**.
- live :3010, production-БД, постоянная SMOKE: **не затронуты** (live-копии проверены чтением: новых файлов rebuild в live backend нет, ветки/HEAD не переключены).
- Секреты: **не выводились**.
- Широкие тестовые прогоны не повторялись — использованы существующие логи, целостность которых сверена по SHA-256 с MANIFEST.

*Приложение: `evidence/verify_manifests.py` — скрипт независимой MANIFEST-верификации (74/74 OK).*
