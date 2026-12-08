# Definition of Done — backend feature (ТЗ 5.80 / R-05-079) — W15

DoD-чеклист ТЗ 5.80 + таблица фактического применения к W15-фичам.
Отметки: ✅ есть, ➖ N/A (с обоснованием), ⏳ частично/остаток (с планом).

## Универсальный чеклист

```text
[ ] Database model
[ ] Migration
[ ] Pydantic schemas
[ ] Repository
[ ] Service
[ ] API endpoint
[ ] Permission check
[ ] Validation
[ ] Audit
[ ] Event
[ ] Error handling
[ ] OpenAPI contract
[ ] Unit tests
[ ] Integration tests
[ ] Regression tests
[ ] Frontend contract compatibility
[ ] Documentation
```

AI-функции дополнительно: AI agent / Prompt version / Model configuration /
Tool permissions / Structured output / Evidence / AI run logging / Cost tracking /
AI evaluation / Human approval where required.

## Применение к W15-фичам (по фактам)

| Пункт | Invoices (D) | Retention (D) | Health-findings (D) | Saved-views (D) | Workflows ver. (A2) | Client risk (A2) | Integrations новые (E) | Documents ACL (F) | AI evaluation (C) | Imports confirm 202 (G) | Contract Analyst риск (G) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Database model | ✅ invoices | ➖ org.settings JSON (миграции блока запрещены) | ✅ project_health_findings | ✅ visibility колонка | ✅ WorkflowDefinition (сущ. версия) | ➖ read-only агрегат | ➖ сущ. модели (Equipment/SupplierOffer/...) | ➖ org.settings JSON | ➖ сущ. golden_cases/ai_evaluation_runs | ➖ сущ. ImportJob/Job | ➖ сущ. ai_findings |
| Migration | ✅ k4m5n6o7p8q9 | ➖ | ✅ | ✅ k3l4m5n6o7p8 | ✅ (сущ.) | ➖ | ➖ | ➖ | ➖ | ➖ | ➖ |
| Pydantic schemas | ✅ Body-модели + app/schemas Invoice (G) | ✅ RetentionPolicyIn + схема (G) | ✅ схема (G) | ✅ Body + схема (G) | ✅ WorkflowActivateIn + схема (G) | ✅ схема (G) | ✅ формы (multipart/JSON) + схемы (G) | ✅ ACL-Body | ✅ схемы манифестов (G) | ✅ ConfirmImportIn + JobAccepted (G) | ✅ payload-схема findings |
| Repository | ✅ InvoiceRepository (G) | ➖ сервис поверх settings | ➖ | ✅ SavedViewRepository (G) | ➖ | ➖ | ➖ (план инкремента — REPOSITORY_LAYER.md) | ➖ | ➖ | ➖ | ➖ |
| Service | ➖ (машина статусов в модели/домене) | ✅ retention_service | ✅ sync в projects.py health | ➖ | ✅ workflow_versioning_service | ✅ client_risk_service | ✅ import_parsers/webhooks/ratelimit/connectors | ✅ document_service | ✅ evaluation_metrics/datasets | ✅ handler IMPORT_CONFIRM | ✅ runners.contract_auditor |
| API endpoint | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ (6 новых) | ✅ (ACL + enforcement) | ✅ (9+) | ✅ (перевод на 202) | ✅ (job AI_ANALYSIS) |
| Permission check | ✅ finance.* | ✅ admin.settings | ✅ project.read | ✅ get_auth + MY/TEAM правила | ✅ rules.read/admin.settings | ✅ client.read | ✅ integration.* | ✅ document.* + ACL-ворота | ✅ ai.run | ✅ import.run | ✅ ai.run (запуск), контракт раннера |
| Validation | ✅ number/period/статусы | ✅ домены/days/overrides | ✅ severity-модель | ✅ visibility MY/TEAM/COMPANY | ✅ entity_type/mode | ✅ thresholds | ✅ XXE-guard/единицы/валюта/MIME | ✅ sniff/mime/exec-магия | ✅ per_case schema | ✅ NEEDS_VALIDATION гейт | ✅ детерминированный скан |
| Audit | ✅ CREATE/UPDATE/DELETE/TRANSITION | ✅ RETENTION_DOMAIN_APPLY | ➖ read-only | ✅ CREATE/UPDATE/DELETE | ✅ ACTIVATE | ➖ read-only | ✅ IMPORT/RESEND | ✅ upload/ACL | ➖ runs-журнал | ✅ IMPORT_CONFIRMED + IMPORT | ➖ findings-журнал (AiFinding) |
| Event | ➖ (биллинг вне Project Truth событий) | ➖ | ➖ | ➖ | ➖ | ➖ | ✅ job-очередь DLQ resend | ➖ | ➖ | ✅ job IMPORT_CONFIRM | ➖ |
| Error handling | ✅ 409/422/404 доменные | ✅ 422 | ✅ | ✅ 409/403/404 | ✅ 404/422 | ✅ INSUFFICIENT_DATA | ✅ 422/415 | ✅ 403/404 fail-closed | ✅ | ✅ 422 + FAILED/DLQ честно | ✅ fallback TOTAL_ONLY |
| OpenAPI contract | ✅ (контракт-чек G) | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ + 202-декларация | ➖ внутренний раннер (не HTTP) |
| Unit tests | ✅ D5 | ✅ D4 | ✅ D2 | ✅ D7 | ✅ W11 | ✅ W8 (risk) | ✅ w15_block_integrations | ✅ w15_block_security | ✅ w15_block_ai_eval | ✅ w15_block_process P2 | ✅ w15_block_process P4 |
| Integration tests | ✅ изолированный контур | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ e2e_p1_7 | ✅ | ✅ (202 → job → IMPORTED) | ✅ (in-process runner) |
| Regression tests | ✅ w15_block_data ре-прогон после рефактора (G) | ✅ | ✅ | ✅ | ✅ w14_block_a_rules | ✅ | ✅ w14_block_e + master_spec_w8/w2 | ✅ master_spec_w5 | ✅ w14_block_d + regression_ai_agents_c10 | ⏳ w14_block_e B-набор — прогон в G | ✅ regression_ai_agents_c10 |
| Frontend contract compatibility | ✅ B1 UI (CommercialView) | ✅ admin UI | ✅ B2 | ✅ saved-views-bar (B1) | ➖ UI не требуется | ✅ карточка клиента | ✅ operations | ✅ documents viewer | ✅ admin/eval UI | ⏳ UI-клиент дождётся 202 (поллинг) — план W16 | ➖ |
| Documentation | ✅ REPOSITORY_LAYER.md, 12 вопросов | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ w15_E прогресс | ✅ SECURITY_POSTURE/DOD | ✅ | ✅ дельта R-05-005 | ✅ runners docstring + ТЗ 7.20 |

AI-доп. пункты (для AI-фич — evaluation (C), Contract Analyst риск (G)):

| AI-пункт | AI evaluation (C) | Contract Analyst риск (G) |
|---|---|---|
| AI agent | ✅ раннеры/агенты реестра | ✅ CONTRACT_AUDITOR (сущ.) |
| Prompt version | ✅ binding prompt в details | ➖ детерминированный скан (без LLM) |
| Model configuration | ✅ binding model | ➖ |
| Tool permissions | ✅ invoke_tool | ➖ |
| Structured output | ✅ per_case + metrics | ✅ payload-структура findings |
| Evidence | ✅ evidence-поля кейсов | ✅ evidence_quote + Evidence.quoted_text (DIRECT) |
| AI run logging | ✅ ai_runs | ➖ задача журналируется как AiTask CONTRACT_AUDITOR |
| Cost tracking | ✅ cost_is_mock честно | ✅ cost=0 (без вызова модели) |
| AI evaluation | ✅ сам является контуром | ✅ проверяем детерминированным тестом |
| Human approval | ✅ gate blocking_policy | ✅ finding ≠ факт; Issue — только правила/approval (ТЗ 7.2) |

## Остатки (честно, с планом)

- Repository: покрыты 2 reference (invoices/saved-views); инкремент — план в REPOSITORY_LAYER.md.
- Frontend на 202/imports/confirm: поллинг job — план следующей UI-волны.
- R-05-026 (documents §5.26): upload-url/confirm-upload отсутствуют, reprocess — 200 с job_id вместо 202 (файл заморожен после F) — см. w15_delta_G.tsv.
- Live-LLM cost/калибровка AI evaluation — EXTERNAL (нет ключей провайдера).
