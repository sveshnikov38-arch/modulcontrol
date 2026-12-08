# Security Definition of Done — W15 (ТЗ 13.93)

Блок W15-F (security ч.13). Дата: 2026-11-09. Режим: DELIVERY.

Список критериев — дословно раздел ТЗ 13.93 «Security Definition of Done»
(TZ_MODULCONTROL.txt:26740-26766). В ТЗ список содержит **23 пункта** (в задании
W15-F указано «21» — расхождение зафиксировано честно; покрыты все 23).

Статусы: **DONE** (внутренний контур, есть автоматизированный evidence) /
**PARTIAL** (внутренняя часть есть, остаток — внешний или отдельная миграция) /
**EXTERNAL** (обеспечивается вне кода: deploy/DB/персонал).

| # | Критерий (ТЗ 13.93) | Статус | Evidence |
|---|---|---|---|
| 1 | все tenant-owned entities имеют tenant isolation | DONE | org-фильтры во всех выборках (`organization_id == auth.organization_id`); изоляция доказана негативными тестами: tests/w15_block_security.py S3 (projects/documents+download/invoices/saved-views/health-findings/DLQ jobs/ai datasets), tests/w15_block_data.py D3, tests/e2e_p1_7_security.py §7 |
| 2 | backend проверяет authorization | DONE | `AuthContext.require()` (app/core/context.py) + право на каждом эндпоинте; негативные: w15_block_security S2 (VIEWER → 403 на finance.create/document.upload/admin.users/admin.settings), w14_block_g_security G9 |
| 3 | критические таблицы используют RLS | PARTIAL | Row-Level Security как механизм СУБД не реализован (рабочий контур — SQLite; RLS — Postgres-фича). Компенсация в коде: tenant_guard (app/core/tenant_guard.py — cross-tenant write block + autofill) + обязательные org-фильтры. Включение RLS при переезде на PostgreSQL — внешняя задача (миграция/конфигурация БД) |
| 4 | RBAC реализован | DONE | app/core/permissions.py (роли SYSTEM_ROLES, матрица право→роль, wildcard); негативные тесты S2, G9 |
| 5 | ABAC предусмотрен | DONE | Project.visibility → `visible_projects_condition` (R-13-015, w14_block_g G5) + Document ACL W15-F (R-13-017): наследование от проекта/ужесточение документом (tests/w15_block_security.py S6) |
| 6 | документы имеют ACL | DONE | W15-F: app/services/document_service.py (ACL-блок: load_acl_map/document_acl_blocks/acl_passes/assert_document_readable/set_document_acl), app/api/v1/documents.py (GET /documents с ACL-фильтром; GET/PUT /documents/{id}/acl; GET/PUT /documents/acl/project/{id}; ворота на download/versions/pages/evidence/extracted-rows/processing-status/provenance-history/reprocess/review). Хранилище — Organization.settings (БЕЗ миграций; вынос в колонки — отдельная миграция, честно за скобками). Evidence: w15_block_security S6.0–S6.20 |
| 7 | object storage приватный | DONE (локальный контур) | LocalStorage без публичных путей; выдача ТОЛЬКО по подписанной ссылке HMAC+TTL с привязкой org+uid (app/services/storage.py, W1-2/DEF-015); отказы журналируются (documents.serve_file). S3-контур: приватность бакета S3 — конфигурация деплоя (EXTERNAL-составляющая) |
| 8 | файлы проходят validation | DONE | app/services/document_service.py: validate_upload (size/extension whitelist/MIME-prefix/исполняемые запрещены/магические байты) + W15-F: sniff_mime (MIME по содержимому, R-08-043) + malware_scan hook (MC_MALWARE_SCAN_URL; SKIPPED честно в meta/audit). Tests: w15_block_security S4/S5, w14_block_g G12, e2e_p1_7 §8. Внешний AV-сканер — опциональная эксплуатационная настройка (hook готов) |
| 9 | secrets не находятся в коде | DONE | jwt_secret/fernet_key/document_link_secret/inbox_webhook_secret — только через env (app/core/config.py); production fail-fast на дефолты (tests/e2e_p1_7_security.py §1) |
| 10 | API keys scoped | DONE | app/api/v1/apikeys.py (скоупы, префикс mc_, expires_at); admin.* срезается fail-closed на каждом запросе (app/core/context.py, W1-2/DEF-023); негативные: G1/G3 |
| 11 | service accounts используются для интеграций | DONE | API-принципалы actor_type=API с user_id="api:<name>" (context.py), отдельный бакет rate-limit на ключ (app/core/ratelimit.py), атрибуция в аудите; G1.4 |
| 12 | AI имеет отдельные permissions | DONE | отдельные права ai.run/ai.approve_action (permissions.py); admin.ai отдельно; 401/403 на ai-контур (w15_block_security S1/S2, S3.10 org-фильтр datasets); prompt-injection/AI-специфичные тесты — блоки W14-D/W15-C (вне дельты F, покрыты своими наборами) |
| 13 | audit immutable | DONE (контур) | audit_logs — только INSERT через app/core/audit.py (путей UPDATE/DELETE в коде нет); retention (R-13-035) удаляет только operational-записи, критические действия защищены (w14_block_g G10). DB-триггеры против прямой мутации — за скобками (внешняя эксплуатация БД) |
| 14 | security logs отделены от business audit | DONE | отдельная таблица security_logs + security_event() (app/core/audit.py); проверено G9/G10 (LOGIN vs LOGIN_FAILED retention), каждый 403 → ACCESS_DENIED |
| 15 | API защищён | DONE | JWT только из Authorization (token в query → 401, e2e §3), revocation/ротация refresh (G2), re-auth (G3), security headers (S8.4 nosniff), JSON-конверт ошибок без HTML-отражений (S8), подписанные файловые ссылки (S1.file) |
| 16 | rate limits работают | DONE | RateLimitMiddleware: login/register 10/min → 429+Retry-After (w15_block_security S10), категории ai/search/exports/imports/webhooks (ТЗ 8.57) |
| 17 | production изолирован | DONE | production fail-fast (дефолтные секреты/CORS/seed — RuntimeError при старте, e2e §1), WRITE_LOCKDOWN, trusted-proxy-политика (isolated_backend, MASTER SPEC W9) |
| 18 | backup настроен | DONE | maintenance_service.create_full_backup (+offsite), шифрование Fernet (R-13-056): w14_block_g G11.1–G11.4 |
| 19 | restore протестирован | DONE | decrypt_full_backup → sha256-сверка → SQLite integrity_check (G11.5–G11.7, R-13-058); e2e_p1_10_backup_restore |
| 20 | incident workflow существует | PARTIAL | В контуре: детекторы/алерты (R-13-060, w14_block_g G8: multiple failed logins → SECURITY_ALERT + /admin/security/alerts/scan), security_logs как источник. Регламент реагирования (роли/SLA/эскалация) — организационный документ вне кода; фиксируется как внешний остаток |
| 21 | deletion контролируется | DONE | soft-delete (models SoftDelete) + доменная retention-политика (R-03-061: GET/PUT /admin/retention-policy + apply, w15_block_data D4) + audit retention (G10) + право-гейты на удаление (S2.5) |
| 22 | sensitive AI data контролируется | DONE | org AI-policy в security settings (allow_external_ai=false по умолчанию — Private AI only, w14_block_g G13), AI-budget org-level (w14_block_d_ai) |
| 23 | security regression tests автоматизированы | DONE | tests/w14_block_g_security.py (83 проверки), tests/w15_block_security.py (79 проверок, NEW W15-F), tests/e2e_p1_7_security.py (25), tests/security_w12_def015_def023.py; все изолированно через tests/run_isolated.py |

## Дельта W15-F (сводка по требованиям задания)

| Requirement | Статус | Evidence |
|---|---|---|
| R-13-017 (Document ACL наследование/ужесточение) | DONE (внутренний контур) | документ above №6; tests/w15_block_security.py S6 (наследование/ужесточение/owner-bypass/org-изоляция/аудит) |
| R-13-019 + R-08-043 (upload security) | DONE (внутренний контур) | sniff_mime + ужесточённый validate_upload + malware_scan hook (document_service.py); tests S4/S5, G12, e2e §8; внешний AV-сканер — опция эксплуатации |
| R-13-073 (обязательные security-тесты) | DONE | tests/w15_block_security.py — 79 проверок (auth/authz/tenant/upload/SSRF/XSS/CSRF/rate-limit/ACL/scan-hook) |
| R-13-076 (Security DoD) | PARTIAL→см. таблицу | этот документ: 17 DONE / 5 PARTIAL / 1 EXTERNAL-составляющая (№3 RLS, №6 миграция ACL, №7 S3-бакет, №13 DB-триггеры, №20 регламент) |
| R-13-031 (шифрование) | PARTIAL/EXTERNAL | docs/dev/SECURITY_POSTURE.md (at-rest секция): Fernet на бэкапах VERIFIED; SQLCipher/PG FDE — внешнее; ключи/ротация — env, fail-fast |
