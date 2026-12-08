# Security Definition of Done — MODULCONTROL (W16, ТЗ 13.93 / R-13-076)

**Восстановление + актуализация:** W15 делал `docs/dev/SECURITY_DOD_W15.md`
(утерян) — суть восстановлена здесь с СВОЕЙ оценкой состояния на W16.
Каждая строка: критерий ТЗ 13.93 (дословные формулировки) → статус →
доказательство (модуль/тест/артефакт). Статусы честные:
DONE — реализовано и проверено автотестами; PARTIAL — реализовано частично,
ограничение названо; EXTERNAL_BLOCKED — упирается во внешнюю среду
(движок БД/инфраструктура), не выдавать за выполненное.

Актуальная оценка: **DONE 20 / PARTIAL 1 / EXTERNAL_BLOCKED 1** (см. сводку в конце; п.7 — DONE по коду с EXTERNAL-оговоркой о настройке внешнего S3-бакета).

| # | Критерий ТЗ 13.93 | Статус | Доказательство |
|---|-------------------|--------|----------------|
| 1 | все tenant-owned entities имеют tenant isolation | ✅ DONE | `OrgMixin.organization_id` на всех tenant-моделях (app/core/db.py); `tenant_guard` (app/core/tenant_guard.py: cross-tenant write block + autofill org/user); org-фильтры во всех выборках API. Тесты: `tests/regression_gap082_org_fk_isolation.py`, `tests/e2e_p1_7_security.py`, `tests/w16_block_c_security_dod.py` T11 (org B → 404 на 6 маршрутах) |
| 2 | backend проверяет authorization | ✅ DONE | `AuthContext.require` на каждом маршруте (JWT/API-key → permissions, app/core/context.py); проверка в эндпоинтах, не только в UI. Тесты: `tests/pkt7_rbac_split_test.py`, `tests/w16_block_c_security_dod.py` T12 (403 без права) |
| 3 | критические таблицы используют RLS | ⛔ EXTERNAL_BLOCKED | SQLite (локальный контур) НЕ поддерживает RLS. Компенсирующий контроль: org_id-guard в глубине (tenant_guard на сессии + org-фильтры в КАЖДОМ запросе + org-валидация FK, GAP-082) + тесты негативов через HTTP. На PostgreSQL RLS — план внедрения при переносе (решение владельца) |
| 4 | RBAC реализован | ✅ DONE | `app/core/permissions.py`: каталог прав, системные роли, wildcard; `sync_rbac` при старте (app/seed/bootstrap.py); API ролей/прав (admin.py). Тесты: `pkt7_rbac_split_test.py`, `tests/master_spec_w9_security_ops.py` T15 (document.verify default-deny) |
| 5 | ABAC предусмотрен | ✅ DONE (W16 Block C) | Единая точка `app/services/document_acl.py::evaluate_document_access(subject_attrs, doc_attrs) -> ALLOW/DENY`: атрибуты субъекта (user, org, права, членство, project_ids) × атрибуты объекта (acl_level, owner, shared, project-привязка); fail-closed (неизвестный уровень → DENY). Юнит-матрица 20 кейсов: `tests/w16_block_c_security_dod.py` T8 |
| 6 | документы имеют ACL | ✅ DONE (W16 Block C) | `documents.acl_level/owner_user_id/shared_user_ids` (миграция b16c2a3b4c5d6); ORG/PROJECT/RESTRICTED; enforcement во ВСЕХ документов-эндпоинтах включая `serve_file` (обход мимо ACL невозможен); PATCH /documents/{id}/acl (owner/admin, shared — только своя org, 422/403-негативы); наследование PROJECT от entity_type=project; legacy (NULL) ≡ ORG. Тесты: T1–T7, T9, T11 того же набора (81 проверка, изолированный прогон) |
| 7 | object storage приватный | ✅ DONE (код) / внешний S3-бакет — EXTERNAL-настройка | LocalStorage: приватные каталоги вне web-root, org-изолированные ключи `org-{org_id}/doc-{id}/...` (document_service), выдача байтов ТОЛЬКО через `GET /documents/files/{key}` с HMAC-подписью (отдельный ключ, TTL, org+uid-привязка — W1-2/DEF-015) + provenance-ворота W9-W2 + ACL-гейт W16C; S3-драйвер — presigned URL с серверной проверкой serve_file. Тесты: `tests/storage_isolation.py`, `tests/regression_storage_isolation.py`, `tests/security_w12_def015_def023.py`, T7 набора W16C. Конфигурация приватности внешнего S3-бакета (policy/ACL бакета) — вне кода: EXTERNAL-настройка при подключении |
| 8 | файлы проходят validation | ✅ DONE | `document_service.validate_upload`: размер (upload_max_bytes), whitelist расширений, MIME, магические байты (P1-7), запрет исполняемых (MZ/ELF); presigned-поток: max_bytes/expected_sha256 на ticket (R-05-026). Тесты: `tests/master_spec_w5_documents_ocr.py`, `tests/w16_block_b_documents_alias.py` T6 (413/422) |
| 9 | secrets не находятся в коде | ✅ DONE | pydantic-Settings из env/.env (app/core/config.py); `validate_production_security` — fail-fast на дефолтных секретах в production; секреты интеграций/webhook — Fernet-шифрование (credential_vault/keyring, W16 Block A, агент 3-a); тесты: `tests/backup_selftest.py`, `tests/offsite_config_test.py`, наборы W14 E |
| 10 | API keys scoped | ✅ DONE | `api_keys`: sha256-хеш (ключ не хранится), scopes-список, expires_at, revoke, last_used_at; admin.* скоупы запрещены и срезаются fail-closed на каждом запросе (W1-2/DEF-023, GAP-045) с записью в security_logs. Тесты: `tests/security_w12_def015_def023.py` |
| 11 | service accounts используются для интеграций | ✅ DONE | API-ключи = сервисные акторы: actor_type=API, атрибуция `source=API` в аудите (app/core/audit.py), scopes вместо пользовательских ролей; интеграционный контур W14 синхронизирует по ключам с минимальными scopes. Тесты: `tests/w14_block_e_integrations.py` |
| 12 | AI имеет отдельные permissions | ✅ DONE | Отдельные права `ai.run`, `ai.approve_action`, `admin.ai` (app/core/permissions.py); AI-действия не смешаны с бизнес-правами; бюджет/лимиты AI-контура. Тесты: `tests/ai_budget_w14.py`, `tests/master_spec_w6_ai.py` |
| 13 | audit immutable | ✅ DONE | append-only `audit_logs` на уровне БД: триггеры `audit_logs_no_update`/`audit_logs_no_delete` → `RAISE(ABORT, 'audit_logs is append-only')` (миграция e7f8a9b0c1d2; переутверждены идемпотентно миграцией b16c2a3b4c5d6 и boot-путём app/core/migrations.py — INSERT свободен). Тесты: `tests/w9_provenance_w1w2.py` T5 (fixture) и `tests/w16_block_c_security_dod.py` T10 (изолированный контур: UPDATE/DELETE → IntegrityError, INSERT ok); grep-инвариант «нет UPDATE/DELETE AuditLog в app-коде» (w9 T5g) |
| 14 | security logs отделены от business audit | ✅ DONE | Отдельные таблицы/каналы: `security_logs` (SecurityLog, `security_event()`) vs `audit_logs` (AuditLog, `audit()`); отказы файлов/подписей/ключей — в security_logs (serve_file `_deny`, API_KEY_ADMIN_SCOPE_STRIPPED), бизнес-действия — в audit_logs |
| 15 | API защищён | ✅ DONE | JWT access/refresh (typ-проверка, jti-logout), MFA TOTP (mfa.py), API-ключи, security headers middleware, docs/openapi скрыты в production, WRITE-LOCKDOWN-рубильник. Тесты: `tests/e2e_p1_7_security.py`, `tests/master_spec_w9_security_ops.py` |
| 16 | rate limits работают | ✅ DONE | `RateLimitMiddleware` (sliding-window 600/мин на /api/v1, Retry-After) + `auth_rate_limits` на login (ТЗ 13.58). Свидетельство: ретраи 429 в smoke-каркасе (smoke_common._send), `tests/e2e_p1_7_security.py`. Ограничение (честно): in-memory store — корректно для одного инстанса; кластер требует shared store |
| 17 | production изолирован | ✅ DONE | `validate_production_security` (env fail-fast), демо-seed отключён в production, /metrics под admin.monitoring, WRITE-LOCKDOWN для обслуживающих режимов, локальная редакция как отдельный флаг (admin.local_edition). Тесты: `tests/e2e_p1_7_security.py`, наборы p1.6 readiness |
| 18 | backup настроен | ✅ DONE | `maintenance_service` + scheduler: регулярные бэкапы БД (Fernet-шифрование), full-backup, offsite (`MC_BACKUP_OFFSITE_DIR`/durable), recovery kit (kit_scheduler), компонент BACKUP в /health. Тесты: `tests/backup_selftest.py`, `tests/offsite_config_test.py`, `tests/persistence_r1_kit_test.py` |
| 19 | restore протестирован | ✅ DONE | Полный restore e2e: `tests/e2e_p1_10_backup_restore.py` (restore из бэкапа проверяется на изолированном контуре); restore-скрипты `scripts/restore_db.sh`/`restore_full.sh` + `scripts/persistence/restore_kit.py` |
| 20 | incident workflow существует | ✅ DONE (W16 Block C) | `docs/dev/INCIDENT_WORKFLOW_W16.md`: фазы Detect→Contain→Eradicate→Recover→Lessons, роли Duty/Security-Owner/Coordinator, каналы (health/security_logs/audit_logs/lockdown), SLA по severity, шаблон записи, эскалации, чеклисты «утечка tenant-данных» и «компрометация ключей» (ссылка на scripts/w16_rotate_keys.py) |
| 21 | deletion контролируется | ✅ DONE | Soft delete (`SoftDelete.deleted_at`) + before_delete-гарды generic CRUD (BusinessRuleBlocked на связанные сущности) + manual-каскады; retention/privacy boundary — W16 Block B/C (retention_service, модели/API retention, миграция b16c1a2b3c4d5 — работа параллельного агента 3-b, вне скоупа R-13-076); удаление документов через generic DELETE не применяется к файлам (файлы переживают, serve_file гейтится provenance/ACL) |
| 22 | sensitive AI data контролируется | 🟡 PARTIAL | Что есть: доступ к документам (источникам AI) закрыт ACL/ABAC (W16 Block C); AI-контур отделён правами (ai.*); budget/лимиты; provenance источников. Чего нет: отдельной классификации чувствительности СОДЕРЖИМОГО промптов/ответов AI (privacy_class документов добавлен параллельным агентом 3-b миграцией b16c1a2b3c4d5 — маркер есть, сквозную политику «что можно отправлять в AI» нужно закреплять отдельной задачей) |
| 23 | security regression tests автоматизированы | ✅ DONE | Наборы в tests/ (прогон через tests/run_isolated.py — изолированные контуры, демон-паттерн): `w16_block_c_security_dod.py` (81 проверка: ACL/ABAC/триггеры/изоляция), `e2e_p1_7_security.py`, `master_spec_w9_security_ops.py`, `security_w12_def015_def023.py`, `w16_block_b_documents_alias.py`, `regression_gap082_org_fk_isolation.py`, `storage_isolation.py`/`regression_storage_isolation.py`, `master_spec_w5_documents_ocr.py`, `w14_block_a_rules.py` |

## Известные ограничения (честно, не выдавать за выполненное)

1. **RLS (п.3) — EXTERNAL_BLOCKED**: SQLite не поддерживает row-level
   security. Компенсация — org-guard в приложении (tenant_guard + org-фильтры
   + org-валидация FK + тесты негативов через HTTP). При переходе на
   PostgreSQL включить RLS по organization_id на критических таблицах
   (решение владельца).
2. **Список документов (generic GET /documents)** остаётся в scope организации:
   RESTRICTED-документ виден в СПИСКЕ члену org (имя/тип), но все точки
   СОДЕРЖИМОГО (деталь, версии, страницы, extracted-rows, evidence, compare,
   download, файлы, processing-status, provenance-history, review-queue) гейтятся
   ACL — RESTRICTED без права даёт 403/404 и не раскрывает байты. Постраничная
   фильтрация списка под ACL — отдельная задача (требует изменения generic CRUD).
3. **PROJECT-уровень ≡ ORG** (задокументированный fallback): модели членства
   в проекте в платформе нет — контекст `SubjectContext.project_ids` подготовлен
   (юнит-матрица T8.13–T8.16 покрывает обе семантики); включить проверку,
   когда появится источник проектного доступа.
4. **Rate limit in-memory** (п.16): кластер — нужен shared store (Redis).
5. **w9_provenance_w1w2 (fixture-часть)** падает на замороженной fixture-БД
   `data-w12/modulcontrol-w12.db` (схема W12-эры vs текущие модели — дрейф
   фикстуры; класс отказа pre-existing, подтверждён агентом 2-a; на схеме W16
   дополнился ожидаемо отсутствующими ACL-колонками). HTTP-часть W9 не зависит
   от этого и покрытие продублировано: W16C T7 (provenance-ворота W9-W2 на
   живом изолированном контуре) — PASS. Требуется рефреш fixture — отдельная
   задача владельца fixture (вне R-13-076).

## Прогон (артефакты верифицируемы)

- W16C: `tests/w16_block_c_security_dod.py` — **81/81 PASS** (изолированный
  контур, демон-паттерн; артефакты tests/artifacts/20261110-191736Z-isolated).
- Регрессия: `master_spec_w5_documents_ocr.py` PASS, `w16_block_b_documents_alias.py`
  PASS, `w14_block_a_rules.py` PASS (артефакты tests/artifacts/20261110-191855Z-isolated);
  `w9_provenance_w1w2.py` — предсуществующий отказ fixture-части (см. огр. 5).
- Миграция: `alembic upgrade head` на чистой БД → revision b16c2a3b4c5d6,
  колонки/индексы documents ACL + триггеры audit_logs созданы; UPDATE/DELETE
  audit_logs → RAISE(ABORT) — проверено на scratch-БД.
