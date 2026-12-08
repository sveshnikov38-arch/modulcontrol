# DATA_RETENTION — политики хранения и очистки (ТЗ ч.3 §61, R-03-061)

Механизм: `app/services/retention_policy_service.py` (Block F, R-09-095) +
audit-retention `POST /admin/security/retention/apply` (Block G, R-13-035) +
offsite/idempotency TTL (`app/core/config.py`, `app/core/idempotency.py`).
Тесты: `tests/w14_block_f_data.py` F7, `tests/offsite_config_test.py`,
`tests/f2_safe_maintenance_test.py`.

## 1. Политика по типам данных (фактическая)

| Тип данных | Политика | Механизм | Статус |
|---|---|---|---|
| Audit logs | долгий срок; критические записи (CREATE/APPROVE/REJECT/REVOKE/DELETE/SOFT_DELETE/EXPORT/AI_ACTION, security-классы) — НЕ удаляются никогда при audit_critical_keep_days=0 | org-политика `audit_retention_days`/`audit_critical_keep_days` + apply (dry_run по умолчанию) | VERIFIED (G10) |
| Documents (версии) | не подпадают ретенции — история документов сохраняется (soft delete, версионирование, provenance) | вне whitelist purge | VERIFIED |
| Логи приложений | структурные JSON-логи процесса; ротация файлов контура — внешняя (log-archive), политикой в БД не управляется | вне кода | PARTIAL |
| AI history (ai_tasks/ai_runs/findings) | не удаляется (журнал решений с provenance); месячные счётчики usage — отдельный ключ | вне whitelist purge | PARTIAL |
| Удалённые записи (soft delete) | `deleted_at` вместо физического удаления (ТЗ §62); purge soft-deleted — НЕ реализован | — | PARTIAL |
| Notifications | org-политика `notifications_days` (дни) | mark-and-purge whitelist | VERIFIED (F7) |
| Webhook deliveries | org-политика `webhook_deliveries_days` | whitelist | VERIFIED |
| Outbox events | только PROCESSED (FAILED сохраняются — DLQ), `outbox_processed_days` | whitelist | VERIFIED |
| Jobs | COMPLETED/CANCELLED с result, `jobs_completed_days` | whitelist | VERIFIED |
| Idempotency keys | TTL 24ч (жёсткий, не настраивается) | `idempotency.py:TTL_HOURS` | VERIFIED |
| Backups | keep_full_backups / keep_offsite (конфигурируемо), offsite-каталог приоритетов (offsite.py) | daily maintenance | VERIFIED |

## 2. Механизм purge (Block F)

- Политика — `organization.settings["retention_policy"]` (JSON: ключи whitelist,
  значения — дни); NULL/отсутствие ключа = срок не задан → **НИЧЕГО не
  удаляется (default-deny)**; ключ вне whitelist → 422.
- `purge_by_policy` — mark-and-purge по срокам, вызывается в daily maintenance
  воркера; ручной запуск `POST /retention/purge`; каждое удаление — аудит
  (`RETENTION_PURGE`).
- Консервативный whitelist — осознанное решение: финансы/аудит/события/inbox/
  ProjectTruthSnapshot/версии документов никогда не чистятся (ТЗ 9.103).

## 3. Границы (честно)

- «Настраиваемые политики» из ТЗ §61 покрывают 4 служебные категории
  (notifications/webhooks/outbox/jobs) + audit-retention; для **документов,
  логов приложений, AI history, soft-deleted записей** настраиваемой политики
  НЕТ (хранятся бессрочно) — см. таблицу §1;
- юридические сроки хранения учитываются консервативно: по умолчанию ничего
  не удаляется;
- ротация файловых логов контура — средствами ОС/архиватора, не продуктом.

## Требование → Статус → Evidence

| Требование | Статус | Evidence |
|---|---|---|
| R-03-061 (политики: документы/логи/AI/audit/удалённые) | PARTIAL | whitelist-mechanism + audit-retention VERIFIED; документы/логи/AI/soft-delete — бессрочно |
| R-09-095 (org-level retention) | DONE | tests/w14_block_f_data.py F7 (старый job удалён, audit нетронут) |
| R-13-035 (audit retention) | DONE | G10 + /admin/security/retention/apply |
