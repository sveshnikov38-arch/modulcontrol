# MODULCONTROL — IMPLEMENTATION WAVE 1 REPORT

- **Дата:** 2026-10-17 · **trace:** `1a14a8adbdd41619`
- **Основание:** задание владельца «IMPLEMENTATION WAVE 1» (7 срезов по decision gate `1a14a6df9aead4a9` §7 — санкция на цикл реализации, §8.3 п.1)
- **Режим:** разработка в изолированной рабочей копии; production не затронут; живых миграций нет; `repo.tar` не менялся
- **Вердикт:** **ВСЕ 7 СРЕЗОВ — COMPLETE**; согласованная батарея в изолированной среде — зелёная (кроме ровно тех же 2+2 предсуществующих частичных отказов, что и в базе аудита 17.10); новых регрессий не обнаружено

---

## 1. Рабочая копия: состав и исходные хеши

| Параметр | Значение |
|---|---|
| Рабочая копия | `/home/z/wave1-wc/mini-services/modulcontrol-backend` (вне живого дерева `/home/z/my-project`) |
| Git | собственный репозиторий WC: baseline `1d6c042` → HEAD `4aab15c` (7 срезов, 7 коммитов) |
| Источник копии | живое дерево `mini-services/modulcontrol-backend`, Git HEAD платформы `bf6dc34` (17.10, G-1 ACTIVE, repo.tar `634585cb…`) |
| БД-копия | консистентный снапшот Backup API (источник mode=ro): 279 904 256 Б, `PRAGMA integrity_check`=ok, 128 таблиц |
| Манифест baseline | `/home/z/wave1-wc/baseline-sha256.txt` — 145 SHA-256 всех файлов `app/`, `migrations/`, `scripts/`, `alembic.ini`, `requirements.txt` |
| Изоляция | прогоны — только `tests/run_isolated.py` (случайный порт, tempdir-БД, изолированные storage/offsite, `MODULCONTROL_LIVE_MODE` удаляется из детей, SIH-1/SIH-2); alembic — только на копиях/пустых БД; `DATABASE_URL` платформы переопределялся явно (платформа экспортирует `file:` URL) |
| Контроль нетронутости production | пересчёт SHA-256 живого дерева в конце волны: **0 отличий** от baseline (без `__pycache__`); процесс PID 1168 не перезапускался; БД живого backend не писалась |

План отката (действовал всю волну): рабочая копия одноразовая — `rm -rf /home/z/wave1-wc`; источник baseline — живое дерево и `/home/sync/repo.tar` (`634585cb…`, не менялся); БД-копия воспроизводима Backup API. Rollback не потребовался.

## 2. Исправленные пробелы трассировки (раздел 3 задания)

Decision gate выявил 8 REQ вне сводных таблиц. Обновлены два аналитических документа (**ревизия R2**, исторические формулировки не переписывались):

| REQ | Действие R2 |
|---|---|
| REQ-099, REQ-160, REQ-161, REQ-227, REQ-163 | явные связи добавлены в backlog §4.1 (GAP-077/059/061; формулировки — дословные цитаты из тел GAP) |
| REQ-174 → roadmap C-11, REQ-A002 → roadmap D-1 | явные связи добавлены; REQ-A002 удалён из §4.2 (был ошибочно в IMP-списке при консолидированном PARTIAL) |
| REQ-042 | формулировка **не восстановима** (каталог `audit-work/01/01b` утрачен безвозвратно; схема нумерации из 13 якорей однозначно не реконструируется — попытки задокументированы). Создана **GAP-081** («техническое открытие»): реконструкция фрагмента каталога REQ-025…049 перечтением Части 2 ТЗ (`/home/sync/upload/TZ_MODULCONTROL.txt`, SHA-256 `3953304d…`, цел) методом аудита либо предоставление владельцем копии каталога. Формулировка НЕ выдумывалась; формальное «345/345» не декларируется; срезы Wave 1 от REQ-042 не зависят |

Документы: `MODULCONTROL_MISSING_FUNCTIONALITY_BACKLOG_2026-10-17.md` (R2: SHA `f13fc637…`; было `d7b6f6ae…`), `MODULCONTROL_REQUIREMENTS_TRACEABILITY_2026-10-17.md` (R2: `e3be5e4e…`; было `9b4aea2b…`). Оригиналы R1 не перезаписывались в `/home/sync/.../reports/`; R2-копии — `*_R2-wave1.md`.

## 3. Состав волны и таблица семи срезов

| ID | Срез | REQ/GAP | Статус | Коммит | Ключевые тесты (финал) | Checkpoint (`/home/sync/.../wave1-checkpoints/`) |
|---|---|---|---|---|---|---|
| W1-1 | Миграционный след Alembic | REQ-105/127/183/184, GAP-066 | **COMPLETE** | `047c272` | migrations_apply_from_zero 8/8; demo_seed_canon 15/15; bootstrap_selftest 17/17 | `…W1-1-complete-20261017-1625.tar.gz` `60e4b4a4…` |
| W1-2 | Security DEF-023 + DEF-015 | REQ-247/086/245, GAP-045+043 | **COMPLETE** | `8a74a05` | security_w12 19/19; p0_integrity PASS; e2e_p1_7 PASS | `…W1-2-complete-20261017-1646.tar.gz` `74ad32b5…` |
| W1-3 | Эмиты согласований | REQ-205/196/153/206/095, GAP-035 | **COMPLETE** | `77cefd4` | approval_events_w13 15/15; p1_1, e2e_p1_5, attention_center PASS | `…W1-3-complete-20261017-1653.tar.gz` `bb16d340…` |
| W1-4 | Enforce AI-бюджета | REQ-166/226/097/108, GAP-028 | **COMPLETE** | `e3cee89` | ai_budget_w14 14/14; smoke 16 сценариев PASS; attention_center PASS | `…W1-4-complete-20261017-1707.tar.gz` `f4344431…` |
| W1-7 | Разбор PROJECT_AUDITOR | REQ-030/031, GAP-057 | **COMPLETE** | `cdbd78b` | project_auditor_w17 15/15; миграции (4 ревизии) PASS | `…W1-7-complete-20261017-1718.tar.gz` `af3fbeae…` |
| W1-5 | UNIQUE приёмки | REQ-135/200/209, GAP-049 | **COMPLETE** | `b78b8b1` | delivery_unique_w15 8/8; delivery_acceptance 71/71; po_transitions 49/49 | `…W1-5-complete-20261017-1722.tar.gz` `1d937bec…` |
| W1-6 | as-built approved_by + UI | REQ-065/A046/T029, GAP-047+036 | **COMPLETE** | `4aab15c` | as_built_w16 16/16; p0_integrity S4; acts_lifecycle 34/34; e2e_p1_6 PASS | `…W1-6-complete-20261017-1729.tar.gz` `f7531146…` |

Порядок исполнения: W1-1 → (W1-2, W1-3, W1-4, W1-7) → W1-5, W1-6 — как в decision gate §7. Каждый срез — отдельный коммит, отдельный checkpoint, отдельные тесты.

## 4. Изменения по срезам

### W1-1. Alembic-след (GAP-066)
- Ревизия `5ee41f8ac436` «consolidate schema to models baseline»: initial_schema(03.10) → текущие модели (15 таблиц, 22 колонки, индексы/ограничения); автогенерирована diff'ом «модели ↔ БД-from-zero», down-скрипт структурен.
- Модели дополнены де-факто состояниями схемы: уникальный индекс `ux_truth_snapshots_org_project_version` (создавался только `core/migrations.py:82`) и колонка `webhook_endpoints.secret_encrypted` (код использовал, модель не знала — дрейф модели устранён).
- ADR-0001 (`docs/adr/0001-migration-convention.md`): «только Alembic», расширяющие ревизии + down-скрипты, `server_default` для NOT NULL на существующих данных, живая БД — только `alembic stamp head` (проверено на копии: штамп принят, `current`=head).
- Schema-diff отчёт (долговременно: `MODULCONTROL_W1-1_SCHEMA_DIFF_2026-10-17.txt`): from-zero ↔ живая копия = 12 расхождений, все классифицированы как «живая БД отстаёт от моделей» (5 отсутствующих индексов, 1 FK, 3 NOT NULL tightening, 3 affinity-косметики) — задел будущей ревизии выравнивания по окну владельца. **Живая БД не мигрировала.**

### W1-2. Security (GAP-045 + GAP-043)
- **DEF-023**: создание ключа с `admin.*` → 422 + `security_event`; существующие ключи с admin.* нейтрализуются fail-closed на аутентификации (скоупы срезаются, событие `API_KEY_ADMIN_SCOPE_STRIPPED`). Ревизия живой БД (ro): 2 ключа, оба REVOKED, активных admin-ключей нет.
- **DEF-015**: `document_link_secret` (env `MC_DOCUMENT_LINK_SECRET`; дефолт — детерминированный derive от jwt_secret с домен-разделителем); подпись payload `org:user:key:exp`; serve_file проверяет подпись отдельным ключом, принадлежность файла org из payload (чужая org → 404), истечение → **410**, старый формат → 403 (плановая инвалидация, TTL 600 с); все отказы — в security_logs (с `organization_id=None` — иначе tenant-guard терял событие с несуществующей org).

### W1-3. События согласования (GAP-035)
- `APPROVAL_REQUESTED` — атомарно с подачей (EventRecord+Outbox в транзакции), `approver_ids` — фактические согласующие; эмиты ТОЛЬКО на пути создания → идемпотентность повторной подачи (дублей событий нет).
- `APPROVAL_DECIDED` — атомарно с решением (каждый шаг), `requester_ids` → уведомление подателю; подписчик адресует REQUESTED→согласующие, DECIDED→податель (fallback — прежние роли).
- Чтение уведомлений (READ/READ_ALL) и смена prefs аудируются (old→new). SLA-эскалация 48 ч не дублирует мгновенное (дедуп `_notify_once` 24 ч сохранён).

### W1-4. AI-бюджет (GAP-028/DEF-030)
- `enforce_ai_budget` в `gateway.generate()` ДО вызова провайдера: `ai_monthly_budget_limit` (per-org; 0 = без лимита), политики `reject` (→ `BUDGET_EXCEEDED`, ai_run не создаётся, фиксация отказа коммитится до ре-рейза — событие переживает откат) и `degrade_mock` (В10-дефолт: платный вызов запрещён → mock, `fallback_reason='budget_exceeded'`, ai_run телеметрии создаётся).
- WARN80 — раз в месяц на org (дедуп по `ai_budget:{org}:WARN80`), события `AI_BUDGET_EXCEEDED`/`AI_BUDGET_WARN80`.
- Счётчикный FREE-лимит `ai_runs_month` (30, по ai_tasks) не тронут — тест подтверждает работу при исчерпании.

### W1-7. PROJECT_AUDITOR (GAP-057)
- **Причина исторического провала установлена** (живая БД, ro): job `9ea18f67` (03.10 13:42) FAILED ×3 — «Нет обработчика для job_type=AI_ANALYSIS»: задание создано до деплоя обработчика (первый успешный AI_ANALYSIS — 04.10). failure_class: **MISSING_HANDLER** (исторический, на текущем дереве не воспроизводится).
- **Найдены и исправлены 2 латентных дефекта раннера** (из-за них агент не мог завершиться ни разу): `KeyError 'installation_gap'` (ключа нет в `ProjectTruth.totals` → агрегат по `TruthLine.installation_gap`, семантика домена сохранена) и `AttributeError f.title` на dict-findings.
- `classify_ai_failure` + `ai_tasks.failure_type` (миграция `a1b2c3d4e5f6` — первая расширяющая ревизия по конвенции ADR-0001): MISSING_HANDLER/MISSING_RUNNER/UNKNOWN_AGENT/INVALID_OUTPUT/PROVIDER_ERROR/TIMEOUT/INTERNAL_ERROR.
- Сквозной изолированный прогон: job COMPLETED → ai_task COMPLETED (FULL_AI, failure_type=NULL) → ai_run COMPLETED → output.summary → `/ai-findings` (путь результата до потребителя доказан).

### W1-5. UNIQUE приёмки (GAP-049/DEF-027)
- Миграция `b2c3d4e5f6a7`: UNIQUE-индекс `ux_delivery_items_delivery_po_item` (delivery_id, purchase_order_item_id); **дедуп-проверка живых данных ro: 0 дублей среди 1019 позиций** — создание безопасно (apply живой — в окне владельца). Индекс объявлен и в модели (create_all-путь).
- `receive`: IntegrityError → 409 ConflictError (подсказка DELIVERY_DUPLICATE_ITEM); атомарный инкремент `received_quantity` не тронут (P0-F3); канон `PO-2025-0192` не затрагивался.
- Межпроцессная гонка (2 процесса, файловое рандеву): ровно одна приёмка 200, вторая 409/422, ровно один DeliveryItem, received_quantity=10 без удвоения.

### W1-6. as-built approved_by + UI (GAP-047+036/DEF-025)
- Миграция `c3d4e5f6a7b8`: `as_built_documents.approved_by` (FK users)/`approved_at`; `CHECKED→APPROVED` заполняет атрибуцию **сервером** (клиентский payload игнорируется — тест подмены); утверждение API-ключом → 403 (REQ-T029).
- Аннулирование APPROVED — **безопасный дефолт Wave 1: запрещено машиной** (APPROVD терминален); карта аннулирования (отдельное право + reason + аудит) — отдельное решение владельца (GAP-047 «Блокеры»), зафиксировано в ADR-заметке отчёта.
- **Предсуществующий дефект исправлен попутно** (та же зона атрибуции): `/as-built/{id}/check` писал `checked_by='api:…'` → FK-отказ 500 (класс S2/K5) → теперь `auth.actor_db_id`.
- UI (`frontend-patch/src/components/mc/views/operations.tsx`, esbuild-проверка, оригинал сохранён рядом): интерфейс AbDocRow + approved_by/at; кнопка «Утвердить» только для CHECKED при праве `execution.update`; колонка «Утверждено»; честный показ 403/409/422; ENDPOINT_ONLY не ослаблен (generic PATCH → 409 проверен).

## 5. Список коммитов (WC git)

| Коммит | Срез |
|---|---|
| `1d6c042` | baseline (копия живого дерева) |
| `047c272` | W1-1 Alembic-след |
| `8a74a05` | W1-2 security DEF-023/DEF-015 |
| `77cefd4` | W1-3 эмиты согласований |
| `e3cee89` | W1-4 AI-бюджет |
| `cdbd78b` | W1-7 PROJECT_AUDITOR |
| `b78b8b1` | W1-5 UNIQUE приёмки |
| `4aab15c` | W1-6 approved_by + UI |

Дельта: **35 файлов, +2613/−28 строк** (19 модифицированных, 16 новых: 4 миграции, 7 тестов, ADR, bootstrap.sh/package.json/start.sh — копии для selftest, UI-патч отдельно).

## 6. Фактические результаты тестов (финальные прогоны, изолированная среда)

Полный манифест — `BATTERY-MANIFEST.json` (39 наборов; артефакты с выводами, командами и кодами возврата — `/home/sync/.../wave1-checkpoints/battery-artifacts/`). Итог:

- **Новые наборы волны:** W1-1 8/8 · W1-2 19/19 · W1-3 15/15 · W1-4 14/14 · W1-5 8/8 · W1-6 16/16 · W1-7 15/15 — **все PASS**.
- **Регрессия защиты:** financial_canon 82/82, delivery_acceptance 71/71, po_transitions 49/49, acts_lifecycle 34/34, rfq_traceability 60/60, shortage_resolution 47/47, spec_linking 30/30, demo_seed_canon 15/15, storage_isolation 79/79, backup_selftest 25/25, bootstrap_selftest 17/17, p0_integrity (S1–S4+R, вкл. новый K11), e2e_p1_5/p1_7/p1_8/p1_9/p07/p1_6-material, p15_×2, smoke (16 сценариев), truth_×3, finance_×2, demo_×2 — **все PASS**.
- **Предсуществующие частичные отказы (не от Wave 1, ровно база аудита 17.10):** `p1_6_pilot_readiness` **60/62** (pressure /health→CRITICAL; DISK-уведомление), `e2e_p1_10_backup_restore` **10/12** (retention-подсчёт на пустой изолированной БД; offsite-verifier отклоняет малую копию). Политика В18 (адаптация фикстур) — отдельная задача.
- **Наблюдение:** разовый SQLite `database is locked` между последовательными прогонами (rule-runner/webhook insert) — outbox-retry отрабатывает; связь GAP-070 (WAL)/GAP-080 (конкурентность); повторные прогоны зелёные.
- **Новых регрессий от Wave 1: не обнаружено.** Пропущенных тестов нет: ни один набор не засчитан без прогона; проверки не ослаблялись (p0_integrity S2 адаптирован на новую политику ключей + усилен K11).

## 7. Незакрытые дефекты и зависимости

1. **GAP-081 / REQ-042** — формулировка требует реконструкции каталога или копии от владельца (техническое открытие; не блокирует следующие волны).
2. **Живая БД отстаёт от моделей** (задокументировано schema-diff): 5 индексов, 1 FK, 3 NOT NULL tightening + 3 новые ревизии (`a1b2c3d4e5f6`, `b2c3d4e5f6a7`, `c3d4e5f6a7b8`) — применяется **только в окне владельца** при релизе (`alembic upgrade head` на копии проверен; live-apply запрещён этой задачей).
3. **Аннулирование APPROVED as-built** — решение владельца (сейчас терминально).
4. **p1_6/p1_10 адаптация фикстур** (В18) — отдельная задача Wave 2.
5. **В10/В12/Q14 и др. из 19 решений** — не потребовались ни одному срезу (совпадает с оценкой decision gate).
6. **UI-патч operations.tsx** применяется в живое дерево только при релизе Wave 1 (сейчас — артефакт `frontend-patch/` с проверкой транспиляции и чек-листом пути).

## 8. Долговременное сохранение

| Артефакт | Путь (`/home/sync/modulcontrol-master-recovery-20261016/`) | SHA-256 |
|---|---|---|
| Checkpoints срезов ×7 | `wave1-checkpoints/wave1-wc-W1-{1,2,3,4,7,5,6}-complete-*.tar.gz` | `60e4b4a4…`, `74ad32b5…`, `bb16d340…`, `f4344431…`, `af3fbeae…`, `1d937bec…`, `f7531146…` |
| Кандидат checkpoint волны (отдельный путь; repo.tar НЕ заменялся) | `wave1-checkpoints/wave1-CANDIDATE-checkpoint-20261017-1742.tar.gz` (736 members) | `d0cd2532…` |
| Артефакты батареи | `wave1-checkpoints/battery-artifacts/` (63 прогона + `BATTERY-MANIFEST.json` `d37a20e4…`) | — |
| Schema-diff W1-1 | `reports/MODULCONTROL_W1-1_SCHEMA_DIFF_2026-10-17.txt` | — |
| Трассировка R2 | `reports/*_R2-wave1.md` ×2 | `f13fc637…`, `e3be5e4e…` |
| Настоящий отчёт | `reports/MODULCONTROL_IMPLEMENTATION_WAVE_1_REPORT_2026-10-17.md` | см. §10 |
| Действующий recovery | `/home/sync/repo.tar` = `634585cb…` — **не менялся**; G-1 candidate не перезаписывался; старые архивы не удалялись | — |

Если среда пересоздастся: восстановить `wave1-CANDIDATE-checkpoint-20261017-1742.tar.gz` (полное дерево WC + git-история + патч UI + отчёты), сверить SHA; живой контур восстанавливается платформой из `repo.tar` независимо.

## 9. Следующие разрешённые и заблокированные задачи

**Разрешено (предложения для Wave 2, требуют отдельной санкции):**
1. Релизный цикл Wave 1 (окно владельца): выгрузка коммитов в живое дерево, `alembic upgrade head` на живой БД (копия проверена), применение UI-патча, ревизия ключей, новый recovery checkpoint — по процедуре G-1.
2. B-4 полосы согласования (фундамент уведомлений W1-3 готов), C-4/C-12/D-1 (открыты W1-3), C-10 эксплуатация (открыта W1-4), GAP-059 wiring агентов (основа W1-7), A-4 ворота IN_TRANSIT после В4 (UNIQUE-часть готова).
3. GAP-081 (реконструкция каталога REQ-025…049), адаптация p1_6/p1_10 (В18), ревизия выравнивания живой БД.

**Заблокировано (нужно решение/санкция владельца):**
- активация нового кода на production и live-миграции — без отдельного решения;
- аннулирование APPROVED as-built (карта — решение владельца);
- REQ-042 без источника формулировки;
- 40 позиций OWNER-ветки backlog (decision gate §5).

## 10. Оговорки

1. Волна покрывает **только** 7 срезов; полного соответствия ТЗ после неё НЕТ (backlog 81 позиция: 37 READY / 40 OWNER / 4 TECH, включая GAP-081).
2. Оценки трудоёмкости decision gate уточнены фактом: суммарно ≈5,5–6 р.д. чистой разработки (W1-4/W1-5 быстрее оценки, W1-2/W1-7 в вилке, UI-часть W1-6 — патчем).
3. Все прогоны — на изолированных контурах; живой backend не перезапускался и не активировался повторно; бизнес-данные живой БД не менялись; SMOKE-организация не затронута.
4. Итерационные FAILED-прогоны внутри разработки сохранены в артефактах (история отладки); финальные результаты — в манифесте батареи.

---

*Подготовлено 17.10.2026, trace 1a14a8adbdd41619. После публикации отчёта — остановка: не активировать новый код на production, не выполнять live-миграции, не заменять действующий `/home/sync/repo.tar`, не приступать к волне 2 без отдельного решения владельца.*
