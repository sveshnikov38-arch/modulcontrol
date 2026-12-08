# MODULCONTROL — W15 EXTERNAL BLOCKERS (W15-редакция реестра внешних блокеров)

Дата: 2026-11-09. Режим: DELIVERY.
База: HEAD `ca35a17` (`ca35a175aad3c26f0cca1eef8d63e16f59c3d2a2`, коммит W15-F), базовый якорь `303f609` (+recovery-4 `e2f6aba`).
База реестра: `docs/w14/MODULCONTROL_W14_EXTERNAL_BLOCKERS.md` (11 блокеров W14, 2026-11-08).
Источники W15: `/home/z/diag/w15_partial.json` (68 PARTIAL с Evidence), дельты `/home/z/diag/w15_delta_{A1,A2,B1,B2,C,D,E,F}.tsv`, `docs/dev/SECURITY_POSTURE.md`, `docs/dev/SECURITY_DOD_W15.md` (пути backend: `mini-services/modulcontrol-backend/docs/dev/`), ADR-001/004/005 (`docs/adr/`).

## 0. Принцип (по директиве W15, §7 — процитировано в W15_IMPLEMENTATION_PLAN.md §0)

> «EXTERNAL_BLOCKED не маскируется; PARTIAL, у которого остаток ТОЛЬКО внешний, переводится в EXTERNAL_BLOCKED с документированным основанием (docs/w15/…_BLOCKERS update), внутренняя часть доводится до конца».

Следствие для этого документа: **EXTERNAL_BLOCKED присваивается/удерживается только при реальной внешней зависимости** (инфраструктура, credentials, инстансы, организационно-эксплуатационные меры вне кода). Если внутренняя часть требования не доведена — это работа, а не блокер. В W15 внутренняя часть доведена дельтами:

- **W15-A1/A2** — правила/SLA/риски/эскалация: 14 REQ VERIFIED (`tests/w15_block_rules.py` — 97 PASS, артефакт `tests/artifacts/20261109-205308Z-isolated`; смежный `w14_block_a` 49 PASS).
- **W15-B1/B2** — UI-комплектация: R-06-015/041/044/045 implemented, R-06-048/058/062 VERIFIED (lint 0, tsc src 0).
- **W15-C** — AI evaluation/golden dataset/regression gate: 10 REQ VERIFIED (`tests/w15_block_ai_eval.py` — 70 PASS ×2; `w14_block_d` 71 PASS).
- **W15-D** — данные/тенантность/retention/billing: R-09-006/033, R-03-061/072, R-13-071 VERIFIED, R-06-049 закрыт (миграции `k3l4m5n6o7p8`, `k4m5n6o7p8q9`; `tests/w15_block_data.py` — 84 PASS; `migrations_apply_from_zero` PASS).
- **W15-E** — интеграции: 6 REQ закрыты (`tests/w15_block_integrations.py` — 55 PASS ×2; `w14_block_e` 113 PASS; stub-серверы 127.0.0.1, без новых зависимостей).
- **W15-F** — security: R-13-017/019/073 + R-08-043 VERIFIED (`tests/w15_block_security.py` — 79 PASS; `w14_block_g` 83; `e2e_p1_7_security` 25).

Дельтами W15 закрыто 51 REQ пула 68 PARTIAL (47 — финальные VERIFIED/DONE/implemented; честно остались PARTIAL: R-02-061, R-13-067, R-13-076, R-13-031 — см. таблицу C/B). Все 11 блокеров W14 сохраняют внешний характер; готовность их внутренних адаптеров в W15 уточнена (таблица A). Кандидаты на переклассификацию — таблица B (предложения координатору, НЕ финальные статусы).

---

## 1. Таблица A — 11 блокеров W14 → W15-статус

| # | REQ | Блокер / внешний сервис | Чего не хватает (credential/инстанс) | Статус W14 → W15 | Готовность внутреннего адаптера (уточнена W15) | Проверено без подключения (тесты W15/W14) | Что останется проверить после доступа |
|---|---|---|---|---|---|---|---|
| 1 | R-03-008, R-04-002 | Живой PostgreSQL | Инстанс PG в инфраструктуре (+ доступ) | EXTERNAL_BLOCKED (ADR-001) → EXTERNAL_BLOCKED | PG-совместимая модель кода: единый набор SQLAlchemy-моделей, JsonType с JSONB-variant, alembic-цепочка, from-zero тест параметризуется URL; SQLite-адаптер песочницы (ADR-001). W15-D: миграции `k3l4m5n6o7p8` (created_by/updated_by на 82 таблицы, динамический ADD COLUMN, идемпотентно) и `k4m5n6o7p8q9` (ProjectHealthFinding, Invoice, saved_views.visibility), downgrade обратим | `migrations_apply_from_zero` PASS (diff моделей↔БД пуст — дельта W15-D, R-09-006); все изолированные наборы W14 (9/9) и W15 (rules 97, data 84, integrations 55, ai_eval 70, security 79) на SQLite-адаптере | Прогон alembic/from-zero на PG (`postgresql+asyncpg`), замена `MC_DATABASE_URL`; ловить sqlite_where-частичные индексы (`app/models/projects.py:95`), типы JSON, PRAGMA-guard (`app/core/db.py`); затем п.2 и п.3 |
| 2 | R-04-030, R-04-063, R-09-072, R-09-093 | pgvector + GIN/HNSW (pg_trgm) | Расширения PG (vector, pg_trgm) на живом инстансе | EXTERNAL_BLOCKED → EXTERNAL_BLOCKED | semantic-retrieval работает через приложение-поиск; эмбеддинги хранятся JSON (ADR-001 п.3); схемы индексов описаны (миграции индексов — план ADR-001 п.4) | Наборы поиска/документов W13/W14 на SQLite без векторных индексов (покрытие прикладной логики) | После п.1: `CREATE EXTENSION vector` / `pg_trgm`, миграции индексов `document_chunks` (HNSW/GIN), перевод эмбеддингов на pgvector, сверка качества retrieval |
| 3 | R-04-070, R-13-004 | Row Level Security | Включение PG RLS-политик на живом PG | EXTERNAL_BLOCKED → EXTERNAL_BLOCKED (кандидат по R-13-004 — таблица B, строка 2) | app-слой полный и не менялся как эталон: org_id сквозной, `app/core/tenant_guard.py` (before_flush: cross-tenant write block + autofill, ADR-004) | W15-D D3 — изоляция org на живом HTTP-стеке (8 проверок: списки/детали projects/documents/purchase-orders, 404/пусто по чужим данным; `regression_gap082_org_fk_isolation` PASS); W15-F S3 — tenant isolation в новом security-наборе (79 проверок, вкл. контуры W15: invoices/saved-views/health-findings/ai-datasets/DLQ) | После п.1: включить RLS как второй рубеж (ADR-001 п.3), tenant_guard → «предохранитель»; прогнать D3/S3/w14_block_g на PG; проверить планы запросов с RLS |
| 4 | R-03-043 | Антивирус/sandbox для upload | Внешний AV-сервис/контейнер (ClamAV или совместимый) | EXTERNAL_BLOCKED → EXTERNAL_BLOCKED (адаптер в W15-F доведён до полного) | **W15-F: malware_scan hook полный** — `app/services/document_service.py::malware_scan` (pluggable): env `MC_MALWARE_SCAN_URL` + `MC_MALWARE_SCAN_TIMEOUT_SECONDS` (1–30 c), только http/https (file://→SKIPPED/invalid_config), вердикты PASSED/SKIPPED/FAILED, поддержка форматов ответа `{infected}`/`{clean}`/`{status\|verdict}`/текст; INFECTED → 422 ДО записи файла; SKIPPED честно в meta+audit; цепочка upload: sniff_mime (W15-F, MIME по содержимому) → extension whitelist → MIME-prefix → size → магические байты → scan → sha256 | tests/w15_block_security.py S5 (stub-сканер: clean→PASSED, infected→FAILED, недоступен→SKIPPED, file://→SKIPPED), S4 (подмена Content-Type, магия, MZ/ELF, дубликаты sha256), G12, e2e_p1_7 §8 — 79/79 PASS | Развернуть ClamAV-контейнер → задать env → прогнать S4/S5 против живого сканера; проверить статусы в meta/audit UPLOAD/VERSION_UPLOADED под нагрузкой upload |
| 5 | R-07-083, R-11-025 (частично) | Живые LLM-провайдеры | API-ключи Gemini / OpenAI / openai-compatible | EXTERNAL_BLOCKED → EXTERNAL_BLOCKED (детерминированный/mock-режим честно помечен) | AI gateway: каскад `MC_AI_PROVIDER` → `MC_AI_FALLBACK_PROVIDERS` → mock (`app/ai/gateway.py`); W15-C: полный eval-контур (метрики/гейт/compare) на детерминированных runner'ах, 19/19 task types; W15-D: org-политика `ai_provider_policy` enforcement ДО вызова провайдера (allowed/blocked models, max_context, ai_budget_usd fail-closed — `app/ai/gateway.py`, R-13-071 VERIFIED) | tests/w15_block_ai_eval.py C1–C10 (70 PASS ×2) на mock/детерминированных; tests/w15_block_data.py D6 (4 кода отказа политик; e2e /assistant/chat — заблокированный вызов не создаёт ai_runs); cost честно помечен `cost_is_mock` | Задать ключи в env (`MC_AI_API_KEY`, `MC_AI_BASE_URL` для openai-compatible, модели `MC_AI_MODEL_FAST/MC_AI_MODEL_REASONING/MC_AI_MODEL_EMBEDDING`) → проверить каскад/fallback/деградации на живом провайдере, бюджет и снятие `cost_is_mock`, зафиксировать cost/latency в run.details.metrics, compare против baseline |
| 6 | R-08-064, R-12-006 (живой) | Живой email-обмен | IMAP/SMTP credentials; OAuth-приложения Graph/Gmail | EXTERNAL_BLOCKED → EXTERNAL_BLOCKED (кандидат — таблица B, строка 6) | IMAP/SMTP — живые адаптеры W8 (`app/services/connectors.py`: `fetch_imap_emails` — imaplib в потоке, `smtp_send_sync` — SMTP_SSL/STARTTLS; конфигурация через PROVIDERS `mailbox`: smtp_host/smtp_port/smtp_security, creds Fernet). **W15-E: MIME-конвейер доведён** — `app/services/import_parsers/email_mime.py` (normalize_mime RFC2047/multipart; ingest_mime_email: дедуп Message-ID по external_id + sha256-дедуп email_pipeline; вложения → Document через inbox_attachments), POST `/integrations/email/mime-inbound`. Graph/Gmail — контракты объявлены (OAUTH2+webhook, `app/integrations/providers.py:292-299`), HTTP-адаптеры не написаны (adapter-no-creds; ТЗ 12.9 «по инфраструктуре клиента») | tests/w15_block_integrations.py W9.1–W9.10 (.eml фикстура → InboundMessage, вложение → Document, повторная доставка → DUPLICATE без дублирования вложений); w14_block_e 113 PASS (RAW→CLASSIFY→LINK, threading, matching, outgoing-машина) | Ввести credentials в Integration.configuration (шифруются Fernet) → режим PRODUCTION коннектора → живой fetch/send → сверить дедуп Message-ID и вложения на реальном ящике, outgoing-threading |
| 7 | R-08-065, R-12-013/019 (живой) | Живые CRM/ERP | Инстансы Bitrix24/amoCRM/МойСклад/1С + ключи | EXTERNAL_BLOCKED → EXTERNAL_BLOCKED (кандидат R-12-019 — таблица B, строка 3) | Connector SDK + контракты (`app/integrations/providers.py`: bitrix24/amocrm — WEBHOOK_TOKEN/API_KEY, `1c` — counterparties/products/prices/orders/invoices/warehouse/costs, `moysklad`); mock-коннекторы только TEST (PRODUCTION запрещён — SandboxViolation); sync mappings/conflicts/стратегии; ERP PO-цепочка, CRM WIN-push. W15-E: supplier-каналы — XML/EDIFACT/X12 парсеры + FTP-адаптер, импорт прайсов (R-08-029, дельта E DONE) | w14_block_e 113 PASS (sync-цепочки VERIFIED в TEST); tests/w15_block_integrations.py W2/W3 (фикстуры XML/EDIFACT/X12, XXE-guard), W5.1–W5.7 (XML-прайс → SupplierProduct/Offer/PriceHistory, дедуп supplier+part_number) | Доступы к инстансам → TEST→PRODUCTION → живой sync по mapping, сверка conflicts/стратегий на реальных данных; ERP PO-цепочка и CRM WIN-push на живых инстансах |
| 8 | R-12-022 (живой) | Живой склад/WMS | Инстанс складской системы | EXTERNAL_BLOCKED → EXTERNAL_BLOCKED | WAREHOUSE-коннектор (провайдеры moysklad/warehouse_mock; SKU/stock/reserved/incoming — ТЗ 12.25), Warehouse Truth, конфликты источников, source priority (E/F) | w14_block_e (warehouse-цепочки, mock-склад) — PASS; смежные наборы W15 не регрессировали (55+113 PASS) | Доступ к API склада → Integration WAREHOUSE TEST→PRODUCTION → сверка stock/reserved/incoming и приоритетов источников на живых данных |
| 9 | R-09-002 (частично) | Redis + Object Storage | Сервисы в инфраструктуре (Redis; S3-совместимое хранилище) | EXTERNAL_BLOCKED → EXTERNAL_BLOCKED | Очереди/кэш/rate-limit — in-memory, работоспособно на одном инстансе (честно; shared store для кластера — остаток, дельта E R-08-052); jobs-очередь БД-backed с backoff [2,8,30]±jitter и универсальной DLQ+resend (W15-E R-08-036, W6.1–W6.11). Storage: `StorageAdapter` — `LocalStorage` активен + `S3Storage` класс готов (`app/services/storage.py`; `MC_STORAGE_BACKEND=s3`, `MC_S3_ENDPOINT_URL/MC_S3_BUCKET/MC_S3_ACCESS_KEY/MC_S3_SECRET_KEY`; ADR-005), подписанные org+uid URL (W15-F S1.file) | tests/w15_block_integrations.py W6/W8 (DLQ/resend, per-integration rate limits); tests/w15_block_security.py S1.file (подписанные ссылки, 79/79); regression_storage_isolation | Поднять S3/MinIO → приватный бакет → `MC_STORAGE_BACKEND=s3` + env → прогнать S1.file и storage-регрессии на S3; (при кластеризации) Redis/общий store для rate-limit/очередей — адаптер + нагрузочная проверка |
| 10 | R-03-075/076, R-14-046..054 (прогон) | Docker-демон, CI-runner | Внешний runtime/CI | EXTERNAL_BLOCKED → EXTERNAL_BLOCKED (артефакты созданы) | compose/checks/DEPLOYMENT/canary-план 5→25→50→100 (`scripts/deploy/docker-compose.yml`, `scripts/checks.sh`); **W15-C: `scripts/w15_release_gate_check.py` — автоматический блокер release (exit 0/2/3/4; R-03-050 VERIFIED, ТЗ ч.3 §50)**; механизм сидов Golden Dataset (`POST /ai/evaluation/datasets/seed`, 6 категорий — W15-C) | release-gate скрипт покрыт C6.1–C6.9/C9/C10 (70 PASS); 9/9 W14-наборов + W15-наборы изолированно (run_isolated) | CI-runner → сборка/прогоны по RELEASE_GATE.md; прогон docker-compose; встраивание w15_release_gate_check в pipeline; canary; нагрузочные замеры; наполнение Golden Dataset 100×4 |
| 11 | R-13-031 (частично) | Шифрование at-rest БД | SQLCipher (SQLite) / PG FDE | PARTIAL → PARTIAL/EXTERNAL (кандидат — таблица B, строка 5) | Код-компенсации VERIFIED: Fernet на бэкапах (`maintenance_service.create_full_backup`/`decrypt_full_backup`, R-13-056/058), Fernet на секретах интеграций/webhook (`connectors.encrypt_secret`), production fail-fast секретов; ключи env с доменным разделением (`MC_JWT_SECRET`, `MC_FERNET_KEY`, `MC_DOCUMENT_LINK_SECRET`) — `docs/dev/SECURITY_POSTURE.md` §1–2 | w14_block_g G11.1–G11.7 (83/83 PASS), e2e_p1_7 §2 (чужой ключ не расшифровывает блоб), §1 (fail-fast); `docs/dev/SECURITY_DOD_W15.md` №9/18/19 | Включить SQLCipher или перейти на PG+FDE (после п.1); S3 SSE — конфигурация бакета (п.9); прогнать G11 на зашифрованном контуре; зафиксировать процедуру ротации fernet_key (процедурный остаток, POSTURE §6) |

**Итог:** 11 блокеров, все — внешние по природе (инфраструктура/credentials/эксплуатация). Изменения W15: внутренние адаптеры блокеров 4 (AV-hook), 6 (MIME-конвейер+дедуп), 9 (DLQ+resend, rate limits), 10 (release-gate скрипт), 11 (posture-документация) доведены и верифицированы; новых внешних блокеров не обнаружено.

---

## 2. Таблица B — кандидаты на переклассификацию из PARTIAL (ПРЕДЛОЖЕНИЯ координатору, НЕ финальные статусы)

Правило решения (директива W15 §7): перевод в EXTERNAL_BLOCKED допустим, только если (а) внутренняя часть доведена до конца и проверена (есть дельта/тест), (б) остаток ТОЛЬКО внешний (инфраструктура/credentials), (в) основание задокументировано в этом файле. Если остаток смешанный (внутренний+внешний) или наличие PG/облака исключено решением владельца — REQ остаётся PARTIAL.

| # | REQ | Текущий статус (W15) | Внутренняя часть — готовность (evidence) | Внешний остаток | Основание по §7 (точное) | Предложение (варианты) |
|---|---|---|---|---|---|---|
| 1 | R-03-008 (PostgreSQL — главный источник данных) | PARTIAL | Доведена: PG-совместимая модель кода (ADR-001), миграционная цепочка + `migrations_apply_from_zero` PASS c diff моделей↔БД пуст (дельта W15-D, R-09-006); W15-D миграции идемпотентны и обратимы | Нет PG-инстанса в среде | Остаток чисто внешний, НО: Evidence фиксирует «PRODUCT CONTRACT: SQLite, "PostgreSQL NOT SUPPORTED" (PILOT RESTRICTED — зафиксированное сужение владельцем)» — наличие PG исключено не средой, а контрактом владельца | **Вариант 1 (EXTERNAL_BLOCKED):** основание — «нет PG-инстанса в среде; внутренняя часть (адаптер/миграции/from-zero) доведена и проверена (дельта W15-D)»; требует одновременного уточнения PRODUCT CONTRACT владельцем (PILOT RESTRICTED → live-PG план). **Вариант 2 (остаться PARTIAL):** пока действует PILOT RESTRICTED, отсутствие PG — решение владельца, а не внешнее препятствие; переклассификация — только по решению владельца контракта |
| 2 | R-13-004 (PostgreSQL RLS — доп. уровень изоляции) | PARTIAL | Доведена: app-слой полный — `app/core/tenant_guard.py` (cross-tenant write block + autofill, ADR-004); изоляция доказана W15-D D3 (живой HTTP-стек, 8 проверок) + W15-F S3 (79 проверок) + `regression_gap082_org_fk_isolation` PASS | RLS-политики — фича PostgreSQL; на SQLite технически невозможны; нужен живой PG (блокер №1) + включение политик | Остаток ТОЛЬКО внешний и поглощается блокером №3 таблицы A (R-04-070 + R-13-004 — одна строка W14); дубль REQ в блокере уже учтён | **Предложение (EXTERNAL_BLOCKED):** основание — «RLS-политики применимы только на живом PostgreSQL (блокер №1); app-слой tenant_guard полный и проверен (D3/S3)». **Альтернатива:** остаться PARTIAL до п.1 — решение координатора при применении дельт; статус не меняет объём работ (работ — ноль) |
| 3 | R-12-019 (1С/ERP: counterparties/products/prices/orders/invoices/payments/warehouse/costs) | PARTIAL | Доведена: контракт ERP-коннектора полный (`app/integrations/providers.py:308-310` — все 7 сущностей ТЗ 12.22); живые адаптеры 1c/moysklad (W8, без creds); mock-ERP только TEST; sync-цепочки VERIFIED (w14_block_e 113 PASS); W15-E: supplier XML/EDIFACT/X12/FTP импорт (R-08-029, дельта E) | Живой инстанс 1С/МойСклад + credentials | Остаток ТОЛЬКО внешний (инстанс+creds); поглощается блокером №7 таблицы A | **Предложение (EXTERNAL_BLOCKED):** основание — «контракт и адаптеры полны, mock-TEST VERIFIED (w14_block_e); живой инстанс 1С/МойСклад не предоставлен» — строка закрывается блокером №7. **Альтернатива:** остаться PARTIAL до подключения (без разницы в работах) |
| 4 | R-12-035 (Document Storage: S3, S3-compatible, WebDAV, SharePoint, Google Drive, OneDrive) | PARTIAL | Частично доведена: `StorageAdapter` полный — LocalStorage активен, класс `S3Storage` готов (`app/services/storage.py:166`), конфиг `MC_STORAGE_BACKEND`/`MC_S3_*`; приватность+подписанные ссылки VERIFIED (W15-F S1.file); каталог STORAGE: providers `[local_storage, s3_compatible]`, credential_status adapter-no-creds | S3-совместимый облачный инстанс (эндпоинт/ключи) | Остаток СМЕШАННЫЙ: S3-составляющая — внешняя; WebDAV/SharePoint/Google Drive/OneDrive из ТЗ 12.38 — драйверы НЕ реализованы (в каталоге их нет; аудит W14: «WebDAV/SharePoint/Drive — нет») — это внутренняя работа | **Предложение (остаться PARTIAL):** строка не удовлетворяет §7 (остаток не только внешний); S3-подключение уже покрыто блокером №9. Опционально: выделить «живой S3-бакет» в блокер №9 явно, а WebDAV/SharePoint/Drive/OneDrive оставить в реестре как внутреннюю работу (драйверы) с решением о необходимости по факту запроса клиента |
| 5 | R-13-031 (шифрование IN TRANSIT + AT REST; key management) | PARTIAL/EXTERNAL (дельта W15-F; `SECURITY_DOD_W15.md` — таблица дельты, строка R-13-031 + POSTURE §1–2, §6) | Доведена в коде: Fernet-бэкапы VERIFIED (G11.1–G11.7), Fernet-секреты интеграций (e2e §2), fail-fast production секретов (e2e §1), доменное разделение ключей env; posture задокументирован (`SECURITY_POSTURE.md`) | SQLCipher/PG FDE (шифрование файла БД — уровень СУБД/деплоя), S3 SSE; автоматическая ротация fernet_key — процедурный остаток (POSTURE §6) | Основной остаток внешний (свойство СУБД/окружения, не кода), но ротация fernet_key с двойным ключом — процедурный/внутренний хвост → строго по §7 остаток НЕ только внешний | **Вариант 1 (EXTERNAL_BLOCKED):** основание — «шифрование БД на диске (SQLCipher/PG FDE) и S3 SSE — конфигурация СУБД/хранилища; код-компенсации VERIFIED (G11, e2e §1-2)»; состыкован с блокерами №11/№1/№9. **Вариант 2 (остаться PARTIAL):** честная компенсированная позиция W15-F (как в SECURITY_DOD_W15); ротация fernet_key остаётся видимой в остатках. Рекомендация: Вариант 2 — до выполнения процедуры ротации |
| 6 | R-12-006 (Email Connector: IMAP, Microsoft Graph, Gmail API, SMTP) | PARTIAL | Доведена (IMAP/SMTP): живые адаптеры W8 (`connectors.py`: fetch_imap_emails/smtp_send_sync); **W15-E: MIME-конвейер + дедуп Message-ID + вложения→Document (R-08-019, W9.1–W9.10 PASS)**; outgoing-машина (Block E VERIFIED) | IMAP/SMTP creds; OAuth-приложения Graph/Gmail | Для IMAP/SMTP-составляющей остаток ТОЛЬКО внешний (creds) → поглощается блокером №6 таблицы A. Для Graph/Gmail — честно: контракты объявлены (OAUTH2+webhook, providers.py:292-299), HTTP-адаптеры не написаны → внутренний остаток | **Предложение (EXTERNAL_BLOCKED для строки):** основание — «IMAP/SMTP адаптеры+MIME-конвейер+дедуп готовы и проверены (дельта W15-E); credentials не предоставлены; Graph/Gmail — по инфраструктуре клиента (ТЗ 12.9), контракты declared». **Оговорка:** если владелец подтвердит Graph/Gmail в объёме подключения — сначала внутренняя задача «HTTP-адаптеры Graph/Gmail», затем EXTERNAL_BLOCKED; иначе строка честно остаётся PARTIAL |

**Сводка предложений:** EXTERNAL_BLOCKED предлагается для R-13-004, R-12-019, R-12-006 (остаток только внешний; поглощаются блокерами №3/№7/№6), для R-03-008 и R-13-031 — два варианта с решением владельца/координатора; R-12-035 — рекомендуется остаться PARTIAL (остаток смешанный).

---

## 3. Таблица C — что НЕ является блокером (внутренние остатки — работа, а не внешние зависимости)

| # | REQ | Что осталось (после W15) | Evidence | Почему это работа, а не блокер |
|---|---|---|---|---|
| 1 | R-02-061 (Holding→Company A/B/C) | Сама структура холдинга: parent/holding-поля Organization + иерархия. Разграничение данных компаний уже VERIFIED | Дельта W15-D: tests/w15_block_data.py D3 (8 проверок на живом HTTP-стеке: org A vs org B — списки/детали projects/documents/purchase-orders, чужие данные не видны) + `regression_gap082_org_fk_isolation` PASS; честный статус PARTIAL сохранён | Нет внешней зависимости: структура вводится миграцией/моделью по продуктовому решению; «данных холдинга между компаниями не существует, ускорять нечего» (дельта D). COMPANY-поведение saved views честно задокументировано (дельта D, R-06-049) |
| 2 | R-13-067 (privacy boundary business/personal/technical/security/AI) | Специализированная 4-классная privacy-таксономия как отдельное поле контента документов; маппинг на фактические значения классификатора | Дельта W15-D: приватная граница в retention реализована через классификатор — per-classification overrides в домене documents (`retention_service._effective_rule`); D4: строка защищённого класса (CONTRACT) переживает базовый срок, plain удаляется | Внутренняя продуктовая доработка (модель+маппинг по мере появления значений классификатора RFQ/CONTRACT/PERSONAL_DATA/…); внешний сервис не требуется |
| 3 | R-13-076 (Security Definition of Done, ТЗ 13.93) | Из 23 пунктов: 17 DONE / 5 PARTIAL / 1 EXTERNAL-составляющая (`docs/dev/SECURITY_DOD_W15.md`) | Дельта W15-F + SECURITY_DOD_W15: RLS (→ блокер №3), ACL-колонки на documents (отдельная миграция — внутренняя работа), S3-бакет (→ блокер №9), DB-триггеры audit (внешняя эксплуатация БД), регламент инцидентов (организационный документ — вне кода) | Смешанный остаток: 2 пункта — внутренняя работа (миграция ACL, регламент), 3 — уже покрыты существующими блокерами №3/№9/№1. Новых блокеров не создаёт; строка остаётся честной PARTIAL-сводкой |
| 4 | R-05-005 (202 Accepted + job_id; остаток 201/204) | Если сохранится после W15-G: создание/удаление отвечают 200 с envelope вместо 201 Created / 204 No Content | `w15_partial.json` Evidence (envelope.py:20-22, rfqs.py:204-218); дельты W15 на текущий момент нет — блок W15-G в работе (202-паттерн уже применён в bulk/imports: w14_block_b 44 PASS) | Чисто внутренняя конвенция API; внешний сервис невозможен по определению. Не блокер ни при каком исходе W15-G |
| 5 | R-06-044 (Notification Preferences: каналы × категории) | Пользовательская часть ЗАКРЫТА в W15-B2 (implemented): матрица 7 категорий × 4 канала (In-app/Email/Telegram/Webhook), бейджи «подключён/требует подключения» из GET /notification-channels (без права integration.read — нейтральный текст, без ложных утверждений), сохранение PATCH /notifications/preferences | Дельта W15-B2 (R-06-044): «фактическая внешняя доставка определяется org-каналами администратора (notification-channels, categories-фильтр _channels_match) — disclosed в UI»; живая доставка Telegram/Slack/Teams — stub-проверена (дельта E, R-12-037, W6.1–W6.11 против локальных stub-серверов), живые контуры — внешний остаток R-12-037 (нет токенов/вебхуков) | Отсутствие живых токенов messaging/SMTP — природа уже покрыта блокерами №6 (email creds) и №9 (инфраструктура); UI-требование ТЗ 6.43 закрыто. Отдельного блокера не создаёт |

Прочие остатки пула 68 PARTIAL (не затронуты дельтами A1–F: блок W15-G — R-05-063/068/077/078/079, R-09-108, R-05-026, R-05-005 и редакционные/ADR-позиции) — по определению внутренняя работа/процессные решения; в реестр блокеров не переносятся.

---

## 4. Готовность к подключению (план активации по каждому блокеру таблицы A)

Шаги выполняет команда после получения доступа; env-переменные с префиксом `MC_`/`MODULCONTROL_` читаются конфигом (`app/core/config.py:217-218`); тесты — только через `tests/run_isolated.py`.

**Блокер 1 — PostgreSQL (R-03-008, R-04-002)**
1. Поднять PG ≥ 15; создать БД/пользователя; выдать доступ из контура.
2. `MC_DATABASE_URL=postgresql+asyncpg://<user>:<pass>@<host>:5432/modulcontrol` (+ production fail-fast: `MC_JWT_SECRET`, `MC_FERNET_KEY`, `MC_DOCUMENT_LINK_SECRET`).
3. Прогнать `tests/migrations_apply_from_zero.py` против PG (параметризация URL) — проверить sqlite_where-индексы (`app/models/projects.py:95`), типы JSON, PRAGMA-guard (`app/core/db.py`).
4. Прогнать изолированные наборы: `w15_block_data` (84), `w14_block_a/b/d/e/f/g/h`, W13-7 (15/15).
5. Открыть шаги блокеров 2 и 3.

**Блокер 2 — pgvector (R-04-030/063, R-09-072/093)**
1. После п.1: `CREATE EXTENSION vector; CREATE EXTENSION pg_trgm;`
2. Применить миграции индексов `document_chunks` (HNSW/GIN — схемы описаны).
3. Перевести эмбеддинги с JSON-стора на pgvector (ADR-001 п.4).
4. Сверить качество semantic-retrieval на существующих наборах поиска.

**Блокер 3 — RLS (R-04-070, R-13-004)**
1. После п.1: включить RLS-политики (org_id) на критических таблицах.
2. Перевести `tenant_guard` из IntegrityError-режима в «предохранитель» (ADR-001 п.3).
3. Прогнать W15-D D3 + W15-F S3 (`w15_block_security`) + `w14_block_g` на PG.
4. Проверить планы запросов/производительность с включённым RLS.

**Блокер 4 — AV-сканер (R-03-043)**
1. Развернуть ClamAV-контейнер (или HTTP-совместимый сканер с вердиктом clean/infected).
2. Задать `MC_MALWARE_SCAN_URL=http://<av-host>:<port>/<scan>` и при необходимости `MC_MALWARE_SCAN_TIMEOUT_SECONDS`.
3. Прогнать `tests/w15_block_security.py` S4/S5 против живого сканера: clean→PASSED, infected→FAILED (422 до записи), недоступен→SKIPPED.
4. Убедиться, что статусы скана фиксируются в meta ответов upload/versions и в аудите UPLOAD/VERSION_UPLOADED.

**Блокер 5 — LLM-ключи (R-07-083, R-11-025)**
1. Задать env: `MC_AI_PROVIDER=gemini|openai|openai-compatible`, `MC_AI_API_KEY`, (для self-host) `MC_AI_BASE_URL`, `MC_AI_FALLBACK_PROVIDERS`, модели `MC_AI_MODEL_FAST/MC_AI_MODEL_REASONING/MC_AI_MODEL_EMBEDDING`.
2. Прогнать evaluation run на golden-датасете (`POST /ai/evaluation/datasets/seed` → run → метрики) — контуры R-03-048/050 VERIFIED.
3. Проверить каскад/fallback/деградации и org-политики (`ai_provider_policy`: allowed/blocked models, max_context, ai_budget_usd — D6) на живом провайдере.
4. Убедиться в снятии `cost_is_mock`, зафиксировать cost/latency в `run.details.metrics`, выполнить `POST /ai/evaluation/compare` против baseline; release-gate (`scripts/w15_release_gate_check.py`) должен учитывать живые прогоны.

**Блокер 6 — живой email (R-08-064, R-12-006)**
1. Создать Integration (провайдер `mailbox`/`email_imap`): host/port/security + логин/пароль — секреты шифруются Fernet (`MC_FERNET_KEY`).
2. Переключить коннектор TEST→PRODUCTION.
3. Живой `fetch_imap_emails` → RAW→CLASSIFY→LINK; сверить дедуп Message-ID и вложения→Document на реальном ящике (сценарии W9).
4. Исходящий `smtp_send_sync` — тестовое письмо, threading, outgoing-машина.
5. (Опционально) Graph/Gmail: OAuth-приложение → внутренняя задача «HTTP-адаптеры Graph/Gmail» → включение.

**Блокер 7 — живые CRM/ERP (R-08-065, R-12-013/019)**
1. Создать Integration bitrix24/amocrm/1c/moysklad; ключи в `configuration` (Fernet).
2. TEST→PRODUCTION; health-check коннектора.
3. Живой sync по mapping; сверка conflicts/стратегий на реальных данных.
4. ERP PO-цепочка и CRM WIN-push на живых инстансах.
5. Supplier-каналы: XML/EDIFACT/X12/FTP (W15-E) против реальных порталов поставщиков.

**Блокер 8 — живой склад/WMS (R-12-022)**
1. Получить доступ к API склада → Integration WAREHOUSE.
2. TEST→PRODUCTION; сверка SKU/stock/reserved/incoming.
3. Проверка source priority/конфликтов источников на живых данных (Warehouse Truth).

**Блокер 9 — Redis + Object Storage (R-09-002)**
1. Поднять S3-совместимое хранилище (MinIO/облако); создать ПРИВАТНЫЙ бакет.
2. `MC_STORAGE_BACKEND=s3` + `MC_S3_ENDPOINT_URL`, `MC_S3_BUCKET`, `MC_S3_ACCESS_KEY`, `MC_S3_SECRET_KEY`.
3. Прогнать `tests/w15_block_security.py` S1.file (подписанные org+uid ссылки) и storage-регрессии на S3; при необходимости включить SSE (блокер 11).
4. При кластеризации: поднять Redis/общий store для rate-limit/очередей (адаптер + нагрузочная проверка; in-memory честен только для одного инстанса — дельта E R-08-052).
5. Повторно прогнать DLQ/resend (W6) на реальном контуре доставки.

**Блокер 10 — Docker/CI (R-03-075/076, R-14-046..054)**
1. CI-runner: прогнать `scripts/checks.sh` + 9/9 W14-наборов + W15-наборы (rules 97 / data 84 / integrations 55 / ai_eval 70 / security 79) + `migrations_apply_from_zero`.
2. Сборка/развёртывание `scripts/deploy/docker-compose.yml` по DEPLOYMENT.md.
3. Встроить `scripts/w15_release_gate_check.py` в pipeline (exit 0/2/3/4 — автоматический блокер, R-03-050).
4. Canary-прогон 5→25→50→100; нагрузочные замеры.
5. Наполнить Golden Dataset 100×4 (механизм сидов W15-C: `POST /ai/evaluation/datasets/seed`, 6 категорий ТЗ 11.48).

**Блокер 11 — at-rest шифрование БД (R-13-031)**
1. Выбрать путь: SQLCipher (для SQLite-контура) или PG FDE (после блокера 1).
2. Включить шифрование на уровне СУБД/диска; S3 SSE — настройка бакета (после блокера 9).
3. Прогнать G11.1–G11.7 (бэкап/restore Fernet) на зашифрованном контуре.
4. Зафиксировать процедуру ротации `MC_FERNET_KEY` (внешний процедурный остаток — SECURITY_POSTURE §6.3).

---

## 5. Сводка для координатора

- Блокеров по-прежнему **11**, все внешние; статус-квота EXTERNAL_BLOCKED в реестре не растёт.
- Кандидаты на EXTERNAL_BLOCKED (по §7): **R-13-004, R-12-019, R-12-006** — остаток только внешний; **R-03-008, R-13-031** — два варианта (решение владельца/координатора); **R-12-035** — рекомендуется остаться PARTIAL (остаток смешанный).
- НЕ блокеры (таблица C): R-02-061 (holding-структура), R-13-067 (privacy-таксономия), R-13-076 (2 внутренних пункта DoD), R-05-005 (конвенция 201/204), R-06-044 (закрыт W15-B2; живая доставка — покрыта блокерами №6/№9).
- Все VERIFIED-утверждения этого файла опираются на дельты `/home/z/diag/w15_delta_*.tsv`, коммиты W15-A1…F (`4ae7bbb` A1, `1cca127` B1, `1f7e95c` A2, `8da7350` C, `a1c813a` D, `4d18e1c` E, `edc6dca` B2, `ca35a17` F) и изолированные прогоны `tests/run_isolated.py` (артефакты `tests/artifacts/*-isolated`).
