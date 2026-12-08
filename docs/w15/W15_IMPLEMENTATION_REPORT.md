# MODULCONTROL — W15 IMPLEMENTATION REPORT

Дата: 2026-11-09 (UTC). Режим: DELIVERY / IMPLEMENT AND VERIFY.
База: git `303f609` + recovery-4 `e2f6aba` (байт-точное восстановление после 4-го сброса песочницы; БД `00fcf760…`, 776 объектов, storage 232).
План: `docs/w15/W15_IMPLEMENTATION_PLAN.md` (блоки A–I). Пул: ровно 68 PARTIAL (`/home/z/diag/w15_partial.json`).
Директива: **PARTIAL closure** — минимальная полная реализация + тесты + evidence; никаких косметических закрытий; EXTERNAL_BLOCKED не маскируется (переводится только при чисто внешнем остатке с документированным основанием); рабочие агенты НЕ коммитят — коммиты покомитно по блокам выполнены координатором.

## Главный результат

Пул 68 PARTIAL разрешён полностью (68/68 получили финальные статусы дельтами `/home/z/diag/w15_delta_*.tsv`, журнал `/home/z/diag/w15_registry_changes.tsv`, backup `/home/z/diag/registry_backup_pre_w15.csv`): **56 VERIFIED + 1 IMPLEMENTED + 8 честных PARTIAL + 3 EXTERNAL_BLOCKED**. Мастер-реестр: **1105 REQ = VERIFIED 737 + IMPLEMENTED 322 + PARTIAL 8 + EXTERNAL_BLOCKED 14 + NOT_APPLICABLE 22 + SUPERSEDED 2**. Регрессия после адаптации w13_7 к гейту 10.41 — **17/17 PASSED** (см. `W15_TEST_REPORT.md`). Вне пула канонизированы 4 аннотированных статуса (R-11-014, R-11-032, R-11-050 → IMPLEMENTED; R-11-059 → SUPERSEDED).

Коммиты W15 (координатор): `3e852c4` план → `4ae7bbb` A1 → `1cca127` B1 → `1f7e95c` A2 → `8da7350` C → `a1c813a` D → `4d18e1c` E → `edc6dca` B2 → `ca35a17` F → `3aa2ca1` G → `aedfcd3` H. В рабочем дереве (НЕ закоммичено, к коммиту координатором): применённый реестр CSV, фикс теста `w13_7_automated_e2e.py` (адаптация к гейту 10.41, по условию без коммита), `comment-thread.tsx` (блок I).

---

## 1. Сводка пула 68

| Итоговый статус | Кол-во | REQ |
|---|---|---|
| VERIFIED | 56 | R-10-005/006/034/038/039/041, R-10-051/071/072/073/075/077/078/088, R-06-015/041/044/045/048/049/058/060/062, R-03-048/049/050, R-07-045, R-11-004/043/044/045, R-14-019/066, R-09-006/033/108, R-03-061/072, R-13-071, R-12-004, R-08-029/036/052/019/043, R-12-037, R-13-017/019/073, R-05-005/063/068/077/078/079, R-07-020, R-03-048, R-03-061, R-03-072, R-03-049, R-03-050, R-14-019/066 (полный перечень — журнал изменений) |
| IMPLEMENTED | 1 | R-01-026 (per-org процессы: правила/версии workflow/SLA/календарь через API+org settings; критерий покрыт, визуального UI-редактора нет) |
| PARTIAL (честный остаток) | 8 | R-01-043, R-02-061, R-05-026, R-12-006, R-12-035, R-13-031, R-13-067, R-13-076 — см. §7 |
| EXTERNAL_BLOCKED (новые) | 3 | R-03-008, R-12-019, R-13-004 — см. §6 |

Честные остатки 8 PARTIAL (в одну строку каждый):

- **R-01-043** — цепочка Industry→Rules→Document Types→Equipment Types→Workflows→Validation Rules не замкнута: нет справочника Industry (Client.industry — свободный текст) и org-справочника Document Types (document_type — свободная строка).
- **R-02-061** — разграничение данных компаний доказано тестами (D3, 8 проверок на живом HTTP-стеке + `regression_gap082_org_fk_isolation`); отсутствует сама холдинговая структура (parent/holding-поля Organization) — данных холдинга не существует.
- **R-05-026** — сверка §5.26: все ПОЛЯ контракта documents присутствуют; недостающие alias-эндпоинты upload-url/confirm-upload/process не добавлены — documents.py заморожен после W15-F (ACL-ворота), план при разморозке.
- **R-12-006** — IMAP/SMTP адаптеры + MIME-конвейер + дедуп Message-ID готовы и проверены; Graph/Gmail HTTP-адаптеры не написаны (контракты declared, ТЗ 12.9 «по инфраструктуре клиента»); creds — внешний остаток.
- **R-12-035** — StorageAdapter полный: LocalStorage активен, класс S3Storage готов, подписанные ссылки VERIFIED (S1.file); WebDAV/SharePoint/Drive/OneDrive драйверы не реализованы (внутренняя работа), живой S3-бакет — внешний.
- **R-13-031** — код-компенсации VERIFIED (Fernet на бэкапах G11, Fernet-секреты, fail-fast, POSTURE §1–2); SQLCipher/PG FDE и S3 SSE — уровень СУБД/деплоя; ротация fernet_key — процедурный остаток (POSTURE §6).
- **R-13-067** — приватная граница в retention реализована через per-classification overrides (защищённый класс переживает базовый срок, D4); 4-классная privacy-таксономия как отдельное поле контента — остаток.
- **R-13-076** — Security DoD 23 критерия ТЗ 13.93: 17 DONE / 5 PARTIAL / 1 EXTERNAL-составляющая (`docs/dev/SECURITY_DOD_W15.md`); PARTIAL: RLS, ACL-колонки, S3-бакет, DB-триггеры audit, регламент инцидентов.

**Итог реестра: 1105 = VERIFIED 737 + IMPLEMENTED 322 + PARTIAL 8 + EXTERNAL_BLOCKED 14 (11 блокеров W14 + 3 новых с основаниями) + NOT_APPLICABLE 22 + SUPERSEDED 2.** Проверено скриптом по CSV (2026-11-09); изменения применены дельтами, единственный писатель CSV — координатор; backup pre-W15 сохранён.

---

## 2. По блокам (REQ → статус → суть → ключевые файлы/тесты)

### W15-A1 — ч.10 Правила исполнения (коммит `4ae7bbb`; 6 REQ → VERIFIED)

| REQ | Статус | Суть | Файлы / тесты |
|---|---|---|---|
| R-10-005 | VERIFIED | Scope-иерархия правил GLOBAL/ORG/PROJECT/ENTITY; PROJECT-scope fail-closed без project_id в фактах; неизвестный scope не сужает (back-compat) | `app/services/rule_engine.py` (rule_scope_applies, _SCOPE_ENTITY_DOMAINS); w15_block_rules W1.1–W1.12 |
| R-10-006 | VERIFIED | Приоритет SYSTEM<ORG<PROJECT<ENTITY; OVERRIDE подавляет tier-1 (suppressed_by_override); conflict_policy JSON→org→ALL_EXECUTE; метаданные в RuleExecution.context_snapshot | rule_engine.py (2-pass run_rules_for_entity); W1.10, W2.1–W2.7 |
| R-10-034 | VERIFIED | Procurement net_need→PR через существующий контур DRAFT/PR-####; org-флаг (дефолт off, W2-2); дедуп повторного PR | `app/services/procurement_rules_service.py` + rule_engine (CREATE_PURCHASE_REQUEST); W3.1–W3.7 |
| R-10-038 | VERIFIED | Приёмка поставки 8 аспектов ТЗ 10.38 в summary.aspects; без данных → NOT_CHECKED; findings SERIAL/CONDITION/DOCUMENTATION_CHECK | `app/services/delivery_audit_service.py`; W4.1–W4.8 |
| R-10-039 | VERIFIED | Машина расхождений INSPECTION→BLOCKED→AWA/REJECTED; AWA требует approved EquipmentAlternative; канон ACTUAL-cost/LATE сохранён | `app/domain/workflows.py` + `app/api/v1/supply.py` + `app/domain/demand.py`; W5.1–W5.9 |
| R-10-041 | VERIFIED | WP readiness gate 5 чеков (equipment/documents≥1 PROJECT/READY/permits/prerequisites): 422 READY=false со списком блокеров → 200 после устранения; ТЗ 10.40/10.41 | `app/services/execution_gate_service.py::evaluate_wp_readiness_gate` + `app/api/v1/execution.py`; W6.1–W6.5 |

### W15-A2 — ч.10 Риски / SLA / Эскалация / Версии процессов (коммит `1f7e95c`; 8 REQ → VERIFIED)

| REQ | Статус | Суть | Файлы / тесты |
|---|---|---|---|
| R-10-051 | VERIFIED | Критический риск поставки (2 required/0 delivered + дедлайн<3д) → риск CRITICAL/SCHEDULE + ESCALATE create_task + notify RISK_ESCALATION; порог из org settings | `app/domain/rules.py` sys-critical-delivery-risk + rule_engine; W7.0–W7.7 |
| R-10-071 | VERIFIED | Margin-forecast риск по каноническим агрегатам; planned_revenue<=0 → факт None (честно); minimum_margin из org settings (дефолт 18) | sys-margin-forecast-risk + _project_facts; W7.2/7.3/7.8 |
| R-10-072 | VERIFIED | Supplier-риск: delay_rate по приёмкам (>порога 0.3 → breach, is_critical); TRIGGER_AI_ANALYSIS → Job реально queued (AI-результат не выдумывается) | rule_engine _supplier_history/_delivery_facts + sys-supplier-risk; W7.9–W7.13 |
| R-10-073 | VERIFIED | Client risk service: платежи (честный прокси — Payment-модели нет)/цикл переговоров/changes/claims; insufficient_data честно; методика в ответе | `app/services/client_risk_service.py` + GET /clients/{id}/risk (`app/api/v1/clients.py:215`); W8.1–W8.7 |
| R-10-075 | VERIFIED | Лестница эскалации T+0/1/3/5 (assignee→MANAGER→PM→DIRECTOR), org-конфиг, битая лестница → безопасный дефолт, дедуп (task,step) 24ч | `app/workers/scheduler.py` (_task_escalation_ladder, ESCALATION_LADDER_T{idx}); W9.1–W9.8 |
| R-10-077 | VERIFIED | SLA-движок: 4 вида (clarification/supplier/issue/approval), рабочие дни + бизнес-календарь org, дефолт OFF, скан-хук в scheduler | `app/services/sla_service.py` + scheduler hook; W10.1–W10.5, W10.11 |
| R-10-078 | VERIFIED | SLA violation → CREATE ISSUE (fingerprint-дедуп) + ESCALATION-задача (по source_id) + NOTIFICATION (дедуп 24ч); идемпотентно при повторном скане | sla_service.fire_violation; W10.6–W10.10 |
| R-10-088 | VERIFIED | Workflow versioning: активация v2 POST-эндпоинтом (mode NEW_ONLY), пин RFQ-эпохи v1 не прыгает на v2, legacy → previous, аудит ACTIVATE; MIGRATE_ALL → 422 | `app/services/workflow_versioning_service.py` + `app/api/v1/admin.py:456/498`; W11.1–W11.9 |

### W15-B1 — ч.6 UI-обвязка таблиц/навигации (коммит `1cca127`)

| REQ | Статус | Суть | Файлы / тесты |
|---|---|---|---|
| R-06-048 | VERIFIED | Таблицы-тулбар: колонки-пикер/выбор строк/bulk/серверный пейджинг/поиск для Documents и PO; bulk reprocess по праву document.upload; тач ≥44px | `src/components/mc/data-table-toolbar.tsx` (new) + documents.tsx + operations.tsx; lint 0, tsc 0 |
| R-06-049 | VERIFIED (D) | Saved Views scope: UI-селектор Мои/Команда/Компания (B1) + backend visibility MY/TEAM/COMPANY с правами (D, миграция) | `saved-views-bar.tsx` + `app/api/v1/saved_views.py` + миграция k3l4m5n6o7p8; D7 18 проверок |
| R-06-058 | VERIFIED | Deep links 6 сущностей (projects/rfqs/quotes/issues/documents/purchase-orders) + CopyLinkButton во всех детальных панелях; 404 → честный тост | `src/lib/mc-hash.ts` + page.tsx + 6 панелей; lint/tsc 0 |
| R-06-062 | VERIFIED | Global Create Menu 11 сущностей §6.61 (Quote/Task диалоги, PR/PO intents), пункты по правам | `src/components/mc/create-menu.tsx` + AppShell + page.tsx; lint/tsc 0 |

### W15-B2 — ч.6 UI-комплектация (коммит `edc6dca`)

| REQ | Статус | Суть | Файлы / тесты |
|---|---|---|---|
| R-06-015 | VERIFIED | Ровно 17 вкладок Project Workspace по ТЗ 6.16 (Contract/Baseline/Tasks/As-Built/Handover/AI выделены; Health+Timeline → Project Truth; legacy-алиасы ?tab=) | `src/components/mc/views/projects.tsx`; tsc 0 |
| R-06-041 | VERIFIED | Win-rate аналитика: current/previous период Δ, sample n, by segment (отрасль клиента); closed_at отсутствует → честный прокси updated_at disclosed в UI | `operations.tsx` WinRateCard; lint/tsc 0 |
| R-06-044 | VERIFIED | Матрица уведомлений 7 категорий × 4 канала; In-app функционален; бейджи подключения из GET /notification-channels (без права — нейтральный текст); сохранение в существующий JSON без миграций | `src/components/mc/notification-prefs-dialog.tsx`; PATCH /notifications/preferences |
| R-06-045 | VERIFIED | Мобильные карточки <640px для Documents и PO (кнопки ≥44px, без h-scroll на 390px) | documents.tsx + operations.tsx; tsc/lint 0, :3000 200 |

### W15-C — AI Evaluation / Golden Dataset / Regression Gate (коммит `8da7350`; 10 REQ → VERIFIED)

| REQ | Статус | Суть | Файлы / тесты |
|---|---|---|---|
| R-03-048 | VERIFIED | Полный metrics-набор evaluation run (accuracy/precision/recall/FPR/FNR/schema validity/калибровка/completion) с персистенцией | `app/api/v1/evaluation.py` + `app/ai/evaluation_metrics.py`; C4.1–C4.11 |
| R-03-049 | VERIFIED | Golden datasets: 6 категорий ТЗ 11.48, версии + seed + content_hash + tenant-isolation сида | `app/ai/evaluation_datasets.py` + POST/GET/DELETE /ai/evaluation/datasets; C3.1–C3.9 |
| R-03-050 | VERIFIED | Compare runA vs runB (verdict PASS/FAIL + причины) + release gate скрипт exit 0/2/3/4 — автоматический блокер релиза | `scripts/w15_release_gate_check.py` + POST /ai/evaluation/compare; C6, C9, C10 |
| R-07-045 | VERIFIED | Extraction accuracy / matching P+R / FP/FN / schema validity из confusion прогона (Evidence accuracy — вне скоупа W15-C, честно) | evaluation_metrics rates_from_confusion; C4.2–C4.6 |
| R-11-004 | VERIFIED | 19/19 task types §11.4: 5 новых детерминированных runner'ов (PROJECT_SUMMARIZER, REQUIREMENT_ANALYST, QUOTE_ASSISTANT, LOSS/WIN_ANALYST) | `app/ai/task_coverage.py` + summary_agents/agents; C1, C2, C4.13–C4.14 |
| R-11-043 | VERIFIED | Полный metrics-набор в run.details.metrics (checks/…/latency/cost/human/calibration) + GET run | существующее JSON-поле (без миграций); C4.11, C7.6–C7.7 |
| R-11-044 | VERIFIED | Datasets API + привязка prompt/model/agent-версий к run (binding: agent_bundle_hash/providers/models/prompt_versions/dataset) | evaluation.py + datasets; C3, C4.12, C8.4 |
| R-11-045 | VERIFIED | Regression gate: пороги explicit → org settings → дефолты; evaluate_gate → PASS/FAIL/blocked; blocking_policy=false → recommendative | `app/ai/evaluation_metrics.py::resolve_thresholds`; C5.1–C5.11, C6.8–C6.9 |
| R-14-019 | VERIFIED | Human feedback: acceptance/correction rate + hallucination flags (REJECTED/NOT_RELEVANT при conf≥0.6) из фактических ai_feedback×ai_findings | human_feedback_metrics + GET /ai/human-review; C7.1–C7.7 |
| R-14-066 | VERIFIED | Cost-per-task и latency regression capture; рост сверх порога → предупреждение, would_block=False (ТЗ 14.80-14.81); cost_is_mock маркер честно | run.details.metrics + compare regressions; C4.9–C4.10, C8.2–C8.3 |

### W15-D — Модель данных / Тенантность / Retention / Invoice / AI-политики (коммит `a1c813a`; единственный писатель миграций)

| REQ | Статус | Суть | Файлы / тесты |
|---|---|---|---|
| R-09-006 | VERIFIED | Базовый mixin created_by/updated_by + before_flush стамповщик (contextvar; API-акторы «api:*», вне-HTTP → NULL); миграция k3l4m5n6o7p8 — ADD COLUMN 82 таблицам идемпотентно; старые строки NULL | `app/core/db.py` + `app/core/migrations.py::_block_d_columns`; D1 (12) |
| R-09-033 | VERIFIED | ProjectHealthFinding (миграция k4m5n6o7p8q9): sync при пересчёте health (реконсиляция по category+reason), lazy-бэкфилл (once-флаг), GET /projects/{id}/health-findings | `app/models/projects.py:183` + governance/projects API; D2 (11) |
| R-02-061 | PARTIAL | Изоляция компаний доказана (D3: org A vs org B, чужие данные не видны, detail→404); holding-иерархия parent/holding — остаток (см. §7) | tests/w15_block_data.py D3 + regression_gap082_org_fk_isolation PASS |
| R-03-061 | VERIFIED | Retention policy per org: 5 доменов (documents/logs/emails/notifications/audit), dry_run/apply, soft-delete документов / hard остальных, идемпотентно, аудит RETENTION_DOMAIN_APPLY; API admin | `app/services/retention_service.py` + GET/PUT /admin/retention-policy + POST /admin/retention/apply; D4 (21) |
| R-13-067 | PARTIAL | Приватная граница в retention: per-classification overrides (защищённый класс CONTRACT переживает базовый срок); 4-классная таксономия — остаток (§7) | retention_service._effective_rule; D4 |
| R-03-072 | VERIFIED | Invoice контур: модель (UNIQUE(org,number), Money, DRAFT/ISSUED/PAID/VOID) + API (машина INVOICE_TRANSITIONS, VOID требует reason, 409 дубликат/иммутабельность), права finance.*, аудит; финансовый канон НЕ тронут | `app/models/invoicing.py` (new) + `app/api/v1/invoices.py` (new); D5 (20) |
| R-13-071 | VERIFIED | AI provider policy enforcement ДО вызова провайдера: allowed/blocked models → POLICY_BLOCKED; max_context → POLICY_CONTEXT_EXCEEDED; ai_budget_usd → POLICY_BUDGET_EXCEEDED (fail-closed) | `app/ai/gateway.py` + org.settings.ai_provider_policy; D6 (9: unit + e2e /assistant/chat — 0 ai_runs) |
| R-06-049 | VERIFIED | saved_views.visibility (DEFAULT 'MY'): POST валидация 422, GET = свои + чужие TEAM/COMPANY в org, права записи (чужой MY → 404, общие — автор/admin) | миграция k3l4m5n6o7p8 + saved_views.py; D7 (18); UI B1 совместим |

### W15-E — Интеграции: внутренняя полнота (коммит `4d18e1c`; 6 REQ → VERIFIED)

| REQ | Статус | Суть | Файлы / тесты |
|---|---|---|---|
| R-12-004 | VERIFIED | Матрица транспортов: +XML/EDIFACT/X12 парсеры (XXE fail-closed: DOCTYPE/ENTITY отклонён), FTP адаптер; SFTP честный NOT_INSTALLED (без новых зависимостей); GET /integrations/transports | `app/services/import_parsers/` (xml/edi/remote_adapters) + connectors.transports_matrix; W1–W4 |
| R-08-029 | VERIFIED | Supplier импорт прайсов: multipart+автодетект формата → SupplierProduct/SupplierOffer (нормализация availability/lead_time)/SupplierPriceHistory (append-only); дедуп supplier+part_number | POST /integrations/supplier/import (integration.manage); W5.1–W5.7 |
| R-12-037 | VERIFIED | Messaging senders Telegram/Slack/Teams против локальных stub-серверов: успех/ошибка формата/недоступен; 4xx не ретраится, 5xx/сеть — retry; регистрация каналов SLACK/TEAMS | `app/api/v1/notification_channels.py` (send_telegram/send_slack/send_teams); W6.1–W6.11 |
| R-08-036 | VERIFIED | Универсальная DLQ: счётчики webhook_dead/retrying/messaging_failed; resend после восстановления → DELIVERED (подписанный X-MC-Signature); повторный resend доставленной → 422; попутный фикс await validate_url | `app/services/webhooks.py` + GET /integrations/dlq + POST /integrations/dlq/{id}/resend; W7.1–W7.10 |
| R-08-052 | VERIFIED | Per-integration rate limits: приоритет integration_id>org>категория(env)>global; 429+Retry-After; окно 60с; синк из ConnectorState | `app/core/ratelimit.py` (IntegrationLimitResolver) + POST /integrations/{id}/rate-limit; W8.1–W8.7 |
| R-08-019 | VERIFIED | Email MIME-конвейер: normalize_mime RFC2047/multipart, ingest с дедупом Message-ID (повтор → DUPLICATE), вложения → Document через inbox_attachments | `app/services/import_parsers/email_mime.py` + POST /integrations/email/mime-inbound; W9.1–W9.10 |

### W15-F — Security ч.13 (коммит `ca35a17`)

| REQ | Статус | Суть | Файлы / тесты |
|---|---|---|---|
| R-13-017 | VERIFIED | Document ACL: наследование от проекта + ужесточение (каждый блок обязан пройден, owner-bypass), org-изоляция, 422-валидация, аудит; ACL-ворота на 10 путях чтения/действий; хранение в org.settings JSON (без миграций, честно; вынос в колонки — §7) | `app/services/document_service.py` (ACL-блок) + `app/api/v1/documents.py` (GET/PUT /documents/{id}/acl, /documents/acl/project/{id}); S6.0–S6.20 |
| R-13-019 | VERIFIED | MIME sniffing по содержимому (pdf/png/jpeg/gif/zip/OOXML/OLE2; MZ/ELF/gzip запрещены) + pluggable malware hook (MC_MALWARE_SCAN_URL; не настроен → SKIPPED честно в meta+audit; INFECTED → 422 до записи) | document_service validate_upload/sniff_mime/malware_scan; S4, S5, w14_block_g G12, e2e_p1_7 §8 |
| R-08-043 | VERIFIED | Upload security chain: MIME+extension whitelist+size+magic bytes+malware scan+sha256+metadata; filename/Content-Type не доверие; дубликаты sha256 | та же цепочка document_service; S4.1–S4.7, S5 |
| R-13-073 | VERIFIED | Security-набор W15: 79 проверок — auth (401 на 10 защищённых, вкл. новые invoices/saved-views/health-findings/ai-datasets/DLQ), authz 403 VIEWER, tenant isolation, upload, scan-hook, ACL, SSRF (5 обходов), XSS, CSRF, rate limit | `tests/w15_block_security.py` (new, S1–S10); + w14_block_g 83 PASS, e2e_p1_7 25 PASS |
| R-13-076 | PARTIAL | Security DoD: 23 критерия ТЗ 13.93 со статусами/evidence по каждому — 17 DONE / 5 PARTIAL / 1 EXTERNAL (RLS, ACL-колонки, S3-бакет, DB-триггеры, регламент инцидентов) | `docs/dev/SECURITY_DOD_W15.md` (new); w15_block_security |
| R-13-031 | PARTIAL | At-rest posture: Fernet на бэкапах VERIFIED (G11.1–G11.7), Fernet-секреты, production fail-fast, доменное разделение ключей; SQLCipher/PG FDE/S3 SSE — деплой-уровень; ротация fernet_key — процедурный остаток | `docs/dev/SECURITY_POSTURE.md` (new, §1–2, §6); w14_block_g G11, e2e_p1_7 §1–2 |

### W15-G — Процесс / архитектура ч.5 (коммит `3aa2ca1`; 9 REQ → 7 VERIFIED + R-05-026 PARTIAL + R-05-005 VERIFIED)

| REQ | Статус | Суть | Файлы / тесты |
|---|---|---|---|
| R-05-063 | VERIFIED | Централизованные response-схемы 17 семейств (extra=allow) + contract-check скрипт: 33 пути/метода + 17 401-проб + 202-декларации → CONTRACT CHECK: PASS | `app/schemas/w15_responses.py` + `scripts/w15_contract_check.py`; P1.1–P1.3 |
| R-05-068 | VERIFIED | Repository layer: BaseRepository — org-scope принудителен (ValueError без organization_id), транзакционная граница — только flush (commit/rollback НЕ в репозитории); REPOSITORY_LAYER.md создан с Adoption Status | `app/repositories/base.py` + `docs/dev/REPOSITORY_LAYER.md`; P0 |
| R-09-108 | VERIFIED | Reference-репозитории InvoiceRepository + SavedViewRepository; invoices/saved_views переведены без изменения поведения (84 PASS дважды); cross-org → None/пусто, rollback, ValueError | `app/repositories/{invoices,saved_views}.py`; P0.3–P0.10 + w15_block_data |
| R-05-077 | VERIFIED | Feature Contract 12 вопросов: раздел W15 — 6 групп (invoices, retention, ACL/documents, integrations-новые, workflows-versioning, ai-evaluation) × 12 вопросов + честная сводка незакрытых | `docs/dev/FEATURE_CONTRACT_12_QUESTIONS.md` |
| R-05-078 | VERIFIED | Запреты разработки §5.79: 10 запретов с честным контролем (тест/скрипт/ревью — где автоконтроля нет, помечено) | `docs/dev/DEV_PROHIBITIONS_W15.md` |
| R-05-079 | VERIFIED | DoD backend-фичи §5.80: чеклист 17+10 AI-пунктов + таблица применения к 11 W15-фичам (✅/➖/⏳ с обоснованиями) | `docs/dev/DOD_CHECKLIST_W15.md` |
| R-05-005 | VERIFIED | 202+job_id: POST /imports/{id}/confirm dry_run=false → 202+job_id (handler IMPORT_CONFIRM идемпотентный); аудит 202-покрытия: rfqs/analyze, run-audit, as-built-analysis, bulk>50 — уже 202 (декларации OpenAPI добавлены); честный остаток: reprocess 200, AI run/supplier import/sync синхронные (§7) | `app/api/v1/integrations.py` + `app/workers/handlers/integrations.py`; P2.1–P2.13; B3-регресс обновлён |
| R-05-026 | PARTIAL | Сверка §5.26 чтением: поля все присутствуют (status/classification/review_required/job); недостающие alias-эндпоинты upload-url/confirm-upload/process — documents.py заморожен после F (§7) | tests P3.1–P3.8 |
| R-07-020 | VERIFIED | Contract Analyst: 9 категорий рисков §7.20, каждая → finding с fingerprint-дедупом; найденная — evidence-цитата (DIRECT/LOW), отсутствующая — MEDIUM/INFERRED; работает без связи с КП | `app/ai/runners.py` (_contract_risk_scan); P4.1–P4.14 |

### W15-H — Внешние блокеры (коммит `aedfcd3`; реестр блокеров, без REQ-дельт)

| Артефакт | Статус | Суть |
|---|---|---|
| `docs/w15/W15_EXTERNAL_BLOCKERS.md` | обновлён | Таблица A: 11 блокеров W14 → W15-статус (все внешние, ни один не снят; адаптер-готовность уточнена: AV-hook, MIME-конвейер, DLQ+resend, release-gate, миграции). Таблица B: 6 предложений переклассификации с основаниями §7. Таблица C: не-блокеры (внутренние остатки). §4: runbooks активации по каждому блокеру. §5: сводка координатора |

### W15-I — ч.1 Процессы/справочники + вложения комментариев (дельта `w15_delta_I.tsv`; frontend, без бэкенд-правок)

| REQ | Статус | Суть | Файлы / тесты |
|---|---|---|---|
| R-06-060 | VERIFIED | Вложения в комментариях: attach (право document.upload) → POST /documents/upload → markdown-ссылка в теле → рендер чипов (имя/размер) → клик → подписанный URL; mentions не задеты; гвард 5000 символов; снятие неотправленного — best-effort DELETE | `src/components/mc/comment-thread.tsx` (используется в projects.tsx:1064, issue-drawer.tsx:230 без правок); tsc 0 в src, lint 0, :3000 200 |
| R-01-026 | IMPLEMENTED | Per-org процессы: org-правила /admin/rules CRUD + rule_engine, версии workflow (org settings + activate/versions API), SLA/эскалации per-org, бизнес-календарь; без визуального UI-редактора — покрыто по критерию | `app/api/v1/admin.py`, workflow_versioning_service, sla_service; блоки A2/G |
| R-01-043 | PARTIAL | Звенья есть: Rules/Equipment Types (org-scoped CRUD)/Workflows/Validation Rules; НЕТ: справочника Industry и org-справочника Document Types (свободные строки) — §7 | resources.py:890/1188, admin.py:36–350; анализ в дельте I |

---

## 3. Новые механизмы W15

1. **Repository layer** — `app/repositories/` (base + invoices + saved_views): org-scope fail-closed (ValueError без organization_id), транзакционная граница — flush, commit/rollback вне репозитория; `docs/dev/REPOSITORY_LAYER.md` с Adoption Status и запретом параллельных реализаций.
2. **Response schemas + contract-check** — `app/schemas/w15_responses.py` (17 семейств success-конвертов, extra=allow) + `scripts/w15_contract_check.py` (OpenAPI изолированного контура: 33 пути/метода + 17 401-проб + 202-декларации → «CONTRACT CHECK: PASS»; отчёт `/home/z/diag/w15_contract_check_report.json`).
3. **SLA engine** — `app/services/sla_service.py`: 4 вида SLA, рабочие дни + org-календарь, дефолт OFF, scan-хук в scheduler; violation chain (issue+task+notify, идемпотентно).
4. **Client risk service** — `app/services/client_risk_service.py` + GET /clients/{id}/risk: методика/пороги в ответе, insufficient_data честно, payment-прокси помечен.
5. **Workflow versioning** — `app/services/workflow_versioning_service.py`: NEW_ONLY, пиннинг RFQ→WorkflowInstance, admin API activate/versions, аудит.
6. **Escalation ladder** — T+0/1/3/5 в scheduler: ESCALATION_LADDER_T0..T3, org-конфиг, дедуп (task,step) 24ч, ступень = максимальная достигнутая.
7. **Retention service** — `app/services/retention_service.py`: 5 доменов, dry_run/apply, soft/hard, per-classification overrides, аудит; API admin (авторасписание воркером — остаток).
8. **Invoice контур** — `app/models/invoicing.py` + `app/api/v1/invoices.py`: полный жизненный цикл с 409-гвардами и правами finance.*; финансовый канон (costs/revenues/acts) не тронут.
9. **AI evaluation full metrics + golden datasets + release gate** — `app/ai/evaluation_metrics.py` (P/R/FPR/FNR/калибровка/human/hallucination/insufficient), `app/ai/evaluation_datasets.py` (6 категорий, версии+seed+content_hash), compare + `scripts/w15_release_gate_check.py` (exit 0/2/3/4).
10. **XML/EDIFACT/X12 парсеры + messaging senders + universal DLQ** — `app/services/import_parsers/` (fail-closed XXE), FTP адаптер, transports matrix; Telegram/Slack/Teams senders; DLQ + resend + per-integration rate limits (`app/core/ratelimit.py`).
11. **Document ACL + MIME sniffing + malware hook** — наследование/ужесточение ACL (org.settings, 10 read gates, аудит), sniff_mime по содержимому, pluggable malware_scan (MC_MALWARE_SCAN_URL, INFECTED → 422 до записи).
12. **Security suite** — `tests/w15_block_security.py`: 79 проверок S1–S10 на новых контурах W15 (auth/authz/tenant/upload/scan/ACL/SSRF/XSS/CSRF/rate-limit).
13. **UI-комплектация** — 17 вкладок workspace; таблицы-тулбар (колонки/выбор/bulk/пейджинг/поиск); deep links 6 сущностей + CopyLink; create menu 11 сущностей; prefs матрица 7×4; комментарии с вложениями; win-rate аналитика; мобильные карточки.
14. **ProjectHealthFinding** — персистентные health findings + реконсиляция + бэкфилл + API.
15. **AI provider policy enforcement** — org-политики (allowed/blocked models, max_context, ai_budget_usd) fail-closed ДО вызова провайдера.
16. **saved_views.visibility** — колонка+API+права MY/TEAM/COMPANY (закрыло UI-деградацию B1).
17. **Base mixin created_by/updated_by + миграции** — before_flush стамповщик; миграции `k3l4m5n6o7p8` (82 таблицы, идемпотентно) и `k4m5n6o7p8q9` (ProjectHealthFinding, Invoice, saved_views.visibility); from-zero diff моделей↔БД пуст.

## 4. Изменённые API-контракты (честно)

**Единственное изменение поведения существующего эндпоинта:**
- `POST /imports/{id}/confirm` при `dry_run=false`: **200 → 202** (accepted + job_id; асинхронный handler IMPORT_CONFIRM). Заявленное изменение (не скрытое): задекларировано в OpenAPI, W15-G регресс `w14_block_b_api` B3 обновлён на 202+поллинг (B3.5/B3.5b/B3.5c — ALL PASS 46).
- 202-декларации OpenAPI добавлены для уже существующего асинхронного поведения: `rfqs/analyze`, `projects/run-audit`, `as-built-analysis`, `bulk-action` (поведение не менялось).

**Новые эндпоинты (семействами, с правами):**
- Invoices: `GET/POST /invoices`, `GET/PATCH/DELETE /invoices/{id}`, `POST /invoices/{id}/transition` — finance.read / finance.create / finance.update.
- Retention: `GET/PUT /admin/retention-policy`, `POST /admin/retention/apply?dry_run=` — admin.settings.
- Saved views (расширение): `POST/GET /saved-views` принимают/возвращают visibility MY/TEAM/COMPANY (422-валидация; запись: MY — автор, TEAM/COMPANY — автор или admin.settings).
- Document ACL: `GET/PUT /documents/{id}/acl`, `GET/PUT /documents/acl/project/{id}` + ACL-ворота на 10 существующих путях чтения/действий (download/versions/pages/evidence/extracted-rows/processing-status/provenance-history/reprocess/review/review-queue).
- Integrations: `GET /integrations/transports`; `POST /integrations/supplier/import` (integration.manage); `POST /integrations/email/mime-inbound` (integration.read); `GET /integrations/dlq` + `POST /integrations/dlq/{id}/resend` (integration.manage); `POST /integrations/{id}/rate-limit` (integration.manage).
- Workflows: `GET /admin/workflows/versions` (rules.read), `POST /admin/workflows/activate` (admin.settings, аудит ACTIVATE).
- Client risk: `GET /clients/{id}/risk`.
- AI evaluation: `POST/GET/DELETE /ai/evaluation/datasets[/{name}/{version}]`, `POST /ai/evaluation/datasets/seed`, `POST /ai/evaluation/compare`, `GET /ai/evaluation/runs/{run_id}`, `GET /api/v1/ai/human-review`.
- Admin org-rules (реорганизация ч.7): CRUD `/admin/rules` + `simulate`/`test`/`executions` (rules.manage / rules.read); бизнес-календарь `/admin/calendar/days` CRUD (admin.settings).
- Health findings: `GET /projects/{id}/health-findings` (чтение проекта).

Все новые пути покрыты контрактом: 33 пути/метода + 17 401-проб (`scripts/w15_contract_check.py` → PASS; запускается и из `w15_block_process` P1).

## 5. Внешние блокеры

Полная редакция: **`docs/w15/W15_EXTERNAL_BLOCKERS.md`** (11 блокеров — все внешние по природе: инфраструктура/credentials/эксплуатация; таблица A статус→адаптер-готовность→что проверить после доступа; таблица B кандидаты; таблица C не-блокеры; §4 runbooks активации).

**3 новые переклассификации PARTIAL → EXTERNAL_BLOCKED (применены дельтой, основания документированы):**
1. **R-03-008** (PostgreSQL — главный источник данных): внутренняя часть доведена (ADR-001 PG-совместимый адаптер, миграции идемпотентны/обратимы, `migrations_apply_from_zero` PASS с пустым diff моделей↔БД); остаток — нет PG-инстанса в среде (блокер №1 таблицы A).
2. **R-12-019** (1С/ERP: 7 сущностей ТЗ 12.22): контракт и живые адаптеры полны, mock-TEST VERIFIED (w14_block_e 113 PASS), supplier-каналы W15-E; живой инстанс 1С/МойСклад + credentials не предоставлены (блокер №7).
3. **R-13-004** (PostgreSQL RLS): RLS-политики применимы только на живом PostgreSQL (блокер №1/№3); app-слой tenant_guard (ADR-004) полный и проверен (D3 — 8 проверок, S3 — 79 проверок).

Не переклассифицированы (честно, по правилу §7): R-12-006 — Graph/Gmail HTTP-адаптеры это внутренний остаток; R-13-031 — процедурный хвост ротации fernet_key; R-12-035 — драйверы WebDAV/SharePoint/Drive/OneDrive не реализованы (смешанный остаток).

## 6. Честные остатки и следующие кандидаты

Восемь честных PARTIAL перечислены в §1. Следующие кандидаты (из notes дельт, приоритет по ценности закрытия):

1. **Справочники Industry и Document Types** (R-01-043): модель+API+seed справочника отраслей и связь с Rules; org-справочник типов документов с админ-API вместо свободных строк (после закрытия — ужесточение ворот document_type).
2. **Holding parent-org** (R-02-061): parent/holding-поля Organization + иерархия (миграция/модель; поведение COMPANY saved views уже задокументировано как один контур = одна компания).
3. **Privacy-таксономия** (R-13-067): 4-классное поле контента документов (бизнес/персональные/технические/безопасность/AI) + маппинг на значения классификатора по мере появления.
4. **ACL-колонки на documents** (R-13-017/R-13-076): перенос ACL из org.settings JSON в колонки — отдельная миграция при разморозке documents.py.
5. **Graph/Gmail HTTP-адаптеры** (R-12-006): при подтверждении владельцем объёма подключения (контракты OAUTH2+webhook уже declared).
6. **reprocess → 202** (R-05-005): ok()→accepted() в documents.py при разморозке; далее инкремент — AI evaluation run, supplier import, /integrations/{id}/sync (синхронные, запинены тестами).
7. **Payment-модель** (смежные R-10-073/R-02-061): отдельная сущность платежей вместо прокси Revenue PLANNED в client risk.
8. Прочее из дельт: таблица golden_datasets и SQL-колонки метрик runs (R-11-043/044); авторасписание retention воркером (R-03-061); SFTP-драйвер при появлении зависимости (R-12-004); alias-эндпоинты §5.26 (R-05-026); Evidence accuracy в evaluation (R-07-045); WAL/ретрай на SQLITE_BUSY для изолированных контуров (D-SI-500, см. тест-отчёт §2).

---

*Все VERIFIED-утверждения опираются на дельты `/home/z/diag/w15_delta_{A1,A2,B1,B2,C,D,E,F,G,I}.tsv`, коммиты W15 (`4ae7bbb`…`aedfcd3`), изолированные прогоны `tests/run_isolated.py` (артефакты `tests/artifacts/*-isolated`) и отчёт `W15_TEST_REPORT.md` (17/17).*
