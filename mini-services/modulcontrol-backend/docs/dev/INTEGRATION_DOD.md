# Integration Definition of Done — MODULCONTROL (W14 Block E)

**Источник:** ТЗ ч.12 §12.88 (R-12-085 — 23 пункта), ч.8 §8.70 (R-08-063 —
19 пунктов). Статусы честные: ✅ реализовано и проверено тестами
(`tests/w14_block_e_integrations.py`, изолированный прогон
`tests/run_isolated.py`), 🟡 реализовано без живого внешнего контура
(adapter-no-creds), ❌ не реализовано / EXTERNAL_BLOCKED. Документ —
контрольный чек-лист приёмки НОВОЙ интеграции (ТЗ 12.73: Connector →
Contract → Mapping → Events → Permissions → Tests → Sandbox).

| # | Пункт ТЗ 12.88 | Статус | Доказательство |
|---|----------------|--------|----------------|
| 1 | Connector реализован на SDK (BaseConnector, ТЗ 12.71) | ✅ | `app/integrations/sdk.py` (authenticate/health_check/pull/push/subscribe/transform/validate/disconnect); mock-провайдеры `app/integrations/providers.py`; тест E1 |
| 2 | Connector Contract декларирован (supported_entities/operations, authentication, rate_limits, webhook_support, sync_strategies, error_mapping) | ✅ | `ConnectorContract` + `GET /integrations/{id}/contract`; тест E5 |
| 3 | Domain layer: External payload → Canonical → доменная запись | ✅ | `integration_sync._upsert_domain_entity` (leads/products), тест E12 (sync через worker); outbound: ERP push E19, CRM Deal Updated E20 |
| 4 | Canonical Data Model + mapping не теряет поля | ✅ | `upsert_mapping` (sync_mappings: external↔verno + provenance), тест E12 |
| 5 | Source of Truth по полям определён (ТЗ 12.19-12.20) | 🟡 | Реестр полей в ТЗ 12.19 VERIFIED ранее; код не переопределяет SoT: sync пишет только недостающее (upsert, без перезаписи чужих полей) |
| 6 | Sync Strategy: Full/Incremental/Webhook/Scheduled + preferred order | ✅ | `SyncStrategy` + `preferred_sync_strategy` (Webhook>Incr>Sched>Full), тест E8 |
| 7 | Entity Mapping (12.62) + Mapping Table (12.63) | ✅ | `sync_mappings` (миграция 0045), API `/integrations/{id}/mappings`, тест E12 |
| 8 | AI-Assisted Mapping: suggestion → validation → mapping (не наоборот) | ✅ | `suggest_entity_mapping` (suggested_by="AI", mapping_status=SUGGESTED) + confirm API человеком, тест E13 |
| 9 | Conflict detection: SYNC_CONFLICT, значения не теряются | ✅ | `sync_conflicts` (verno_value + external_value), warehouse 50 vs 40 — тест E9 |
| 10 | Conflict policies: source priority / newest wins / manual queue | ✅ | `apply_policy` (SOURCE_PRIORITY/NEWEST_WINS/VERNO_WINS/EXTERNAL_WINS/MANUAL) + `POST /integrations/conflicts/{id}/resolve`, тест E9 |
| 11 | Data Quality: VALID/WARNING/INCOMPLETE/CONFLICT/UNKNOWN | ✅ | `sync_mappings.data_quality` (CHECK-констрейнт), тест E12 |
| 12 | Data Provenance: source_system/source_record_id/source_timestamp/sync_timestamp/connector_version | ✅ | `sync_mappings.provenance` (CONNECTOR_VERSION="w14-e-1.0"), тест E12 |
| 13 | Retry Policy 1м/5м/15м/1ч/6ч + конфигурируемые попытки | ✅ | webhook `RETRY_DELAYS_SECONDS=[60,300,900,3600,21600]`, `GET /integrations/retry-policy`, тест E14 |
| 14 | Rate Limiting коннектора: req/min, req/hour, concurrency | ✅ | SDK `RateLimiter` (токен-бакет, in-memory — честно для одного инстанса), `GET /integrations/{id}/rate-limit`, тест E2 |
| 15 | Sandbox TEST/PRODUCTION; в TEST реальных вызовов нет | ✅ | `ConnectorState.mode` + `SandboxViolation` гард; `POST /integrations/{id}/mode`, тест E3 |
| 16 | Credentials: шифрование (не plaintext в БД), rotatable/revocable | ✅ | `connector_credentials` (Fernet, ключ из MC_FERNET_KEY) + `credential_vault` rotate/revoke; OAuth-цепочка тест E10 |
| 17 | OAuth2: Authorization → Consent → Token → Refresh | 🟡 | API authorize/token/refresh/revoke реализованы; TEST — mock-провайдер (честно помечен), PRODUCTION — external-blocked (нет OAuth-приложений провайдеров), тест E10 |
| 18 | Events: External Event → Internal Event → outbox (ТЗ 12.66/12.69) | ✅ | IntegrationEvent на каждом sync + envelope (ТЗ 12.47) в payload; outbox-шина W8 (`app/core/events.py`), тест E15 |
| 19 | Webhooks in/out: HMAC, timestamp, nonce, replay, rate limit | ✅ | `POST /webhooks/incoming/{provider}` (X-Signature/X-Timestamp/X-Nonce + IP-allowlist + provider rate limit) + исходящие WebhookDelivery (W8), тест E6 |
| 20 | Idempotency синхронизаций (повтор не создаёт дубль) | ✅ | дедуп SHA-256 писем (ТЗ 12.14), upsert-mapping по внешнему ключу, jobs.idempotency_key; тест E7 (повтор ingest → DUPLICATE) |
| 21 | Permissions: integration.read/manage; import.run/export.run на каждый набор | ✅ | все новые эндпоинты под auth.require; экспорт под export.run + {resource}.read (C-14) |
| 22 | Integration Tests: unit/contract/auth/error для коннектора | ✅ | `tests/w14_block_e_integrations.py` (E1–E21, 113 проверок: контракт, auth, sandbox-ошибки, rate limit, честный 415/422, ERP push E19, CRM write-back E20, lifecycle E21) |
| 23 | Stale Data / Freshness: UI видит свежесть (ТЗ 12.85) | ✅ | `last_sync_at` + `freshness_minutes` + `is_stale` в `GET /integrations` (W8) + `last_synced_at` в mappings API, тест E16 |

## Ч.8 §8.70 (R-08-063) — сводка тех же пунктов по-другому разрезу

- Аутентификация/авторизация: ✅ (scopes integration.*; API Keys R-08-050 VERIFIED)
- Tenant-изоляция каждого sync: ✅ (org-фильтры во всех выборках; тест E11 — org-scope)
- Нормализация: ✅ (transform/validate SDK)
- События/аудит: ✅ (IntegrationEvent + audit_service на конфликтах/mapping/импортах)
- Ошибки человекочитаемы: ✅ (честные 422/415 с code: UNSUPPORTED_FORMAT / EXTERNAL_BLOCKED / NEEDS_*)
- DLQ: ✅ (webhook DEAD + admin DLQ W8, R-12-056 VERIFIED ранее)

## Честные ограничения (не выдавать за выполненное)

1. **Живые IMAP/SMTP/CRM/ERP (R-08-064/065) — EXTERNAL_BLOCKED**: адаптеры
   (`connectors.py`) готовы, внешние credentials/инстансы отсутствуют.
2. **PDF-экспорт/импорт**: движка печати в контуре нет — честный 422
   UNSUPPORTED_FORMAT (XLSX/CSV/JSON реальные).
3. **In-memory rate limiting / nonce-кэш**: корректны для одного инстанса
   uvicorn; кластер требует shared store (зафиксировано в DoD п.14/19).
4. **OAuth PRODUCTION**: exchange/refresh к реальным провайдерам не выполняется
   (нет client_id/secret) — TEST mock, PRODUCTION external-blocked.
5. **AI-классификация писем**: rules активны всегда; AI-хук возвращает None,
   пока AI-контур не сконфигурирован (не имитируем AI).
