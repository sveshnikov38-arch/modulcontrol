# W16 — FINAL INTERNAL REQUIREMENTS CLOSURE (отчёт о реализации)
Дата: 2026-11-12 · HEAD: ca2d331 (линия c3c2160 → 281d47f → 7bf3acc → c842860 → ca2d331)

## Результат
Закрыты все 8 внутренних PARTIAL-требований исходного ТЗ (реестр 1105 позиций:
**VERIFIED 737 + IMPLEMENTED 330 + EXTERNAL_BLOCKED 14 + NOT_APPLICABLE 22 + SUPERSEDED 2 — PARTIAL 0**).

| Блок | Требования | Реализация | Коммит |
|---|---|---|---|
| A | R-01-043, R-02-061 | Industry-конфигурация (industry_profiles + document_types, цепочка Industry→Rules→DocTypes→Equipment→Workflows→Validation, lifecycle, apply+audit) + холдинг Holding→Company (parent_org_id, циклы/глубина, анти-угон, effective-settings root→org, двухуровневые права, system-scope для структурных записей, данные изолированы); миграция l4m5n6o7p8q0; UI «Отрасль»+«Холдинг» (браузерно верифицировано) | 7bf3acc |
| B | R-05-026, R-12-006, R-12-035 | presigned upload (upload-url/upload-file/confirm-upload, HMAC+TTL, SHA-контроль, негативы); Microsoft Graph Mail + Gmail API адаптеры (OAuth2, fetch→документы, дедуп, честные ошибки) + email_imap test_connection; WebDAV/SharePoint/GDrive/OneDrive StorageAdapter'ы (единый контракт, фабрика, внутренний HMAC-гейт, serve_file через адаптер) | c842860 |
| C | R-13-031, R-13-067, R-13-076 + D-SI-500 | реестр криптодоменов + verify-sweep (access control, аудит); org-retention по доменам (валидация fail-closed, планировщик, аудит); ABAC allowed_classifications в document ACL; verify_full_backup encrypted-aware (fix); WAL+busy_timeout | ca2d331 |

## Внешние блокеры (без изменений сущности)
- R-12-006/035: live-обмен (Graph/Gmail/WebDAV/Drive/S3) требует credentials клиента —
  без них честные ошибки; EXTERNAL_BLOCKED сохраняется только для реальных внешних
  вызовов в PRODUCTION (matrix W13 §4). Mock/live не подменялись.
- R-13-076: RLS — EXTERNAL_BLOCKED (SQLite не поддерживает RLS; канон — tenant_guard + OrgMixin,
  покрытие регрессиями). R-13-031: прозрачно-дисковое шифрование SQLite — документированное
  отклонение локальной редакции (at-rest закрыты secrets/MFA/credentials/backups R-13-056).

## Инциденты/решения
- tenant_guard блокировал структурные записи холдинга → holding_structure_scope
  (аналог /auth/register, permission-gated, commit внутри scope).
- Коллизия revision-идентификатора миграции (j2k3l4m5n6o7 занят W15) → l4m5n6o7p8q0.
- verify_full_backup не читал зашифрованные бэкапы (R-13-056) → encrypted-aware ветка.
- pre-existing дрейф легаси-набора security_w12 (падает идентично на чистом W15 c3c2160,
  вне батареи 17/17) — зафиксирован, не связан с W16.
