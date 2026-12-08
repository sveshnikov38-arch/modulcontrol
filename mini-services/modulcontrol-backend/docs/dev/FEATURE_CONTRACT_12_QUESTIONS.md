# Feature Contract — 12 вопросов (ТЗ 5.78 / R-05-077) — W15

> ТЗ 5.78: каждый новый backend feature обязан пройти 12 вопросов; без ответов
> feature не считается архитектурно завершённым. Ниже — контракт по КАЖДОМУ
> НОВОМУ семейству эндпоинтов W15 (сгруппировано; данные — из
> /home/z/diag/w15_A1..F_progress.md и фактического кода).

## 1. Invoices (W15-D, R-03-072) — `/invoices*`

| # | Вопрос | Ответ |
|---|---|---|
| 1 | Бизнес-сущность | Счёт организации за подписку/услуги (биллинг-контур, вне финансового канона) |
| 2 | Source of truth | таблица `invoices` (`app/models/invoicing.py`) |
| 3 | Endpoint | GET/POST `/invoices`; GET/PATCH/DELETE `/invoices/{id}`; POST `/invoices/{id}/transition` |
| 4 | Service/логика | эндпоинт `app/api/v1/invoices.py`; машина статусов DRAFT→ISSUED→PAID\|VOID (`INVOICE_TRANSITIONS`); W15-G: доступ — `InvoiceRepository` |
| 5 | Permissions | finance.read (чтение), finance.create/update (записи); VIEWER → 403 |
| 6 | Event | событие не создаётся (биллинг-контур вне project-truth событий); фиксация — аудит |
| 7 | Audit log | да: CREATE/UPDATE/DELETE/TRANSITION (`audit_logs.entity_type=invoice`) |
| 8 | Evidence | нет (не документный контур) |
| 9 | AI | нет |
| 10 | Human approval | нет (переходы — по правам) |
| 11 | Project Truth | не затрагивает (вне канона costs/revenues/acts) |
| 12 | Тесты | `tests/w15_block_data.py` D5 (84 проверки набора, ALL PASS; прогон W15-G после рефактора на репозиторий — artifacts/20261109-220550Z-isolated) |

## 2. Retention (W15-D, R-03-061 + R-13-067) — `/admin/retention-policy`, `/admin/retention/apply`

| # | Вопрос | Ответ |
|---|---|---|
| 1 | Бизнес-сущность | Доменная retention-политика организации (documents/logs/emails/notifications/audit) |
| 2 | Source of truth | `organizations.settings["retention"]` (миграции блока запрещены; JSON-конфиг org) |
| 3 | Endpoint | GET/PUT `/admin/retention-policy`; POST `/admin/retention/apply?dry_run=` |
| 4 | Service | `app/services/retention_service.py` (нормализация, валидация доменов, overrides по классификации, apply) |
| 5 | Permissions | admin.settings (apply — admin.settings) |
| 6 | Event | нет; применение фиксируется аудитом |
| 7 | Audit log | да: RETENTION_DOMAIN_APPLY по доменам |
| 8 | Evidence | нет (retention — журнальная гигиена; сами журналы — evidence) |
| 9 | AI | нет (детерминированные правила) |
| 10 | Human approval | да, явно: apply — ручная операция админа (dry_run → apply), автоматического уничтожения нет |
| 11 | Project Truth | не меняет; documents → soft-delete (deleted_at), CONTRACT защищён override |
| 12 | Тесты | `tests/w15_block_data.py` D4 |

## 3. ACL/Documents (W15-F, R-13-017 + R-08-043) — `/documents*`

| # | Вопрос | Ответ |
|---|---|---|
| 1 | Бизнес-сущность | ACL документов/проектов + гигиена загрузки (sniff/malware) |
| 2 | Source of truth | `organizations.settings["document_acl"]` (JSON; миграции запрещены), файлы — storage |
| 3 | Endpoint | GET/PUT `/documents/{id}/acl`; GET/PUT `/documents/acl/project/{project_id}`; GET `/documents` (ACL-фильтр); enforcement на download/pages/evidence/extracted-rows/processing-status/reprocess |
| 4 | Service | `app/services/document_service.py` (load/build/pass ACL, sniff_mime, malware hook) |
| 5 | Permissions | document.read + ACL-ворота (владелец/ACL-субъект/проектный ACL); document.upload для записи |
| 6 | Event | malware-scan verdict — в meta загрузки и аудите (событий канала нет) |
| 7 | Audit log | да: upload (scan verdict), ACL-изменения |
| 8 | Evidence | да: download/pages/evidence — сквозной assert_readable; evidence-навигация сохранена |
| 9 | AI | нет (детерминированный sniff) |
| 10 | Human approval | ACL назначается человеком (admin/владелец) |
| 11 | Project Truth | не меняет (доступ к документам сужается, содержание не меняется) |
| 12 | Тесты | `tests/w15_block_security.py` (79), `tests/e2e_p1_7_security.py` (25) |

## 4. Integrations-новые (W15-E) — `/integrations/transports`, `/supplier/import`, `/email/mime-inbound`, `/integrations/dlq*`, `/{id}/rate-limit`

| # | Вопрос | Ответ |
|---|---|---|
| 1 | Бизнес-сущность | Матрица транспортов; импорт прайсов поставщика (XML/EDI); приём письма MIME; единая DLQ; rate-limit override |
| 2 | Source of truth | `Supplier/SupplierOffer/SupplierPriceHistory`, `EmailMessage`, `WebhookDelivery/NotificationDelivery`, `Integration.settings` (rate-limit); парсеры — `app/services/import_parsers/*` |
| 3 | Endpoint | GET `/integrations/transports`; POST `/integrations/supplier/import`; POST `/integrations/email/mime-inbound`; GET `/integrations/dlq`; POST `/integrations/dlq/{id}/resend`; POST `/integrations/{id}/rate-limit` |
| 4 | Service | connectors (транспорты), import_parsers (XML XXE-guard/EDIFACT/X12/MIME/supplier_import), webhooks (DLQ), ratelimit (resolver) |
| 5 | Permissions | integration.read (transports/dlq/mime-inbound), integration.manage (supplier import/dlq resend/rate-limit) |
| 6 | Event | DLQ resend → job в единой очереди (факт доставки — воркер); mime → document pipeline события |
| 7 | Audit log | да: IMPORT (supplier), RESEND (dlq) |
| 8 | Evidence | supplier import — SupplierPriceHistory append-only (ТЗ 12.30) |
| 9 | AI | mappings/suggest вне блока; здесь детерминировано |
| 10 | Human approval | dlq resend — ручной админ; rate-limit override — admin |
| 11 | Project Truth | каталог оборудования/прайсы пополняются (данные поставщиков) |
| 12 | Тесты | `tests/w15_block_integrations.py` (55/55 PASS) |
| + | W15-G (202, R-05-005) | POST `/imports/{id}/confirm` dry_run=false → 202+job IMPORT_CONFIRM ( воркер), результат GET /jobs/{id} + GET /imports/{id} |

## 5. Workflows-versioning (W15-A2, R-10-088) — `/workflows/versions`, `/workflows/activate`

| # | Вопрос | Ответ |
|---|---|---|
| 1 | Бизнес-сущность | Версии статусных машин организации + активная версия (политика NEW_ONLY) |
| 2 | Source of truth | `workflow_definitions` (версии) + `organizations.settings["workflow_versions"]` (указатель active/previous) |
| 3 | Endpoint | GET `/workflows/versions`; POST `/workflows/activate` |
| 4 | Service | `app/services/workflow_versioning_service.py` (activate_version, versioning_config); пиннинг — WorkflowInstance при создании |
| 5 | Permissions | rules.read (чтение), admin.settings (активация) |
| 6 | Event | событие активации — через аудит (событийного шина не задействована) |
| 7 | Audit log | да: ACTIVATE (actor_user_id) |
| 8 | Evidence | нет |
| 9 | AI | нет |
| 10 | Human approval | да: активацию выполняет админ (admin.settings), mode=NEW_ONLY единственный |
| 11 | Project Truth | не меняет задним числом: существующие сущности остаются на previous-версии (пиннинг) |
| 12 | Тесты | `tests/w15_block_rules.py` W11 (97 проверок набора, PASS) |

## 6. AI evaluation (W15-C) — `/ai/evaluation/datasets*`, `/run`, `/runs*`, `/compare`, `/gate-status`, `/ai/human-review`

| # | Вопрос | Ответ |
|---|---|---|
| 1 | Бизнес-сущность | Golden-датасеты и прогоны оценки AI (Regression Gate v2), human-review агрегаты |
| 2 | Source of truth | `golden_cases` (кейсы; версия — тег input_context.dataset), `ai_evaluation_runs` (метрики/гейт/binding — details JSON), `ai_tasks/ai_runs` (human-факты) |
| 3 | Endpoint | POST/GET `/ai/evaluation/datasets`; POST `/datasets/seed`; GET/DELETE `/datasets/{name}/{version}`; POST `/run`; GET `/runs`, GET `/runs/{id}`; POST `/compare`; GET `/gate-status`; GET `/ai/human-review` |
| 4 | Service | `app/ai/evaluation_metrics.py` (confusion/калибровка/гейт), `app/ai/evaluation_datasets.py` (golden-шаблоны, content_hash), эндпоинт `app/api/v1/evaluation.py` |
| 5 | Permissions | ai.run (все evaluation-эндпоинты) |
| 6 | Event | release-gate вердикт — через gate-status/скрипт; событийной записи нет |
| 7 | Audit log | прогоны фиксируются строками ai_evaluation_runs (created_by/trigger) |
| 8 | Evidence | per_case ответы + evidence-поля кейсов (structural); cost — помечен cost_is_mock (live-ключей нет) |
| 9 | AI | да: это контур оценки AI (19 task types; детерминированные раннеры) |
| 10 | Human approval | gate blocking_policy; recommendative-режим (blocking_policy=false) не блокирует выпуск — вердикт честен |
| 11 | Project Truth | не меняет (метрики качества AI) |
| 12 | Тесты | `tests/w15_block_ai_eval.py` (70), `scripts/w15_release_gate_check.py` |

## Сводка незакрытых пунктов (честно)

- Invoices: событие/event bus не создаётся (сознательно — биллинг вне Project Truth событий; фиксация аудитом).
- Retention: холдинговая иерархия и 4-классная privacy-таксономия — остаток (R-13-067 PARTIAL).
- Integrations: SFTP-адаптер честно NOT_INSTALLED (paramiko вне requirements); XML/EDI — свои парсеры.
- AI evaluation: live-LLM cost/калибровка — EXTERNAL (нет ключей); verdict-колонки — JSON (миграции запрещены).
- Documents: `/documents/{id}/process` (§5.26) — семантически покрыт reprocess (202-семантика job_id), но HTTP-код 200 и alias-пути upload-url/confirm-upload отсутствуют — documents.py заморожен (F завершён), план — см. w15_delta_G.tsv R-05-026.
