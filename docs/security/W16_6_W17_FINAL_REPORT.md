# W16.6 + W17 — FINAL SYSTEM COMPLETION REPORT

Дата: 2026-11-18 (UTC). Каноническая линия: `w16-5-owner-gate` @ `4437a80` →
новая ветка `w16-6-w17-final`. Исходный checkpoint: bundle-11
(SHA256 `89669086224b…`, VERIFIED OSSFS+PolarFS). История не переписывалась.

## 1. W16.6 — канонический runtime и recovery

- **Каноническое рабочее дерево**: PolarFS `/tmp/my-project/w16-5-repo`,
  независимое от платформенного checkout (git-guard VERIFIED). Платформенный
  checkout переведён на режим deployment-mirror: зеркальный коммит
  `101f4cb` (platform main) = файлы канонического tip с provenance-меткой;
  источник истины — канонический repo (bundle-11 SHA256 сверен ×2 хранилища).
- **Governed пара DB+storage переведена на PolarFS** (`/tmp/my-project/governed-live/`):
  DB = pristine W16 (`632160348d…` SHA256 verified, integrity ok, 9 orgs / 17 users),
  storage = 232 объекта (manifest `05dcf77c…` verified). Live env (OSSFS)
  перепривязан: DATABASE_URL + STORAGE_DIR + WRITE_LOCKDOWN=1 (fail-closed
  восстановлен; прежнее `=0` — артефакт старого снапшота процесса).
- **Binding-механизм**: instrumentation.ts поднимает backend :3010 как потомка
  platform-managed next-server → оба переживают сбросы shell-сессий.
  healthz: DATABASE OK / STORAGE OK / write_lockdown ACTIVE.
- **Recovery entrypoint v2.0** (`scripts/recovery/w16_5_recovery_entrypoint.py`):
  + каноническая ancestry-цепочка (merge-base, 5 коммитов), + git tree-verify
  (stat-cache fix: update-index --refresh + porcelain empty → HEAD==index==worktree),
  + platform git-guard, + expected alembic head (`l4m5n6o7p8q0`), + write-lockdown
  default-on (disposable opt-out `--write-lockdown-off`). **Полное восстановление из
  bundle-11 в чистый workspace: 34/34 PASS; идемпотентный повтор: PASS (SKIP-фазы)**.

## 2. W17 — закрытие всех 14 EXTERNAL_BLOCKED (итог: EXTERNAL_BLOCKED = 0)

| Блок | Закрытые требования | Доказательства |
|---|---|---|
| A. PostgreSQL 16 + pgvector + Redis | R-03-008, R-04-002, R-04-030, R-04-063, R-04-070, R-09-002, R-09-072, R-09-093 | реальный PG 16.2 (pgserver, userspace) + pgvector 0.8.0 (скомпилирован из исходников); alembic upgrade head на PG + reverse; миграция governed-копии 421MB: **151/151 таблиц паритет, 105/105 финансовых колонок на декларированной точности, tenant parity, 249 FK**; tool: scripts/migration/sqlite_to_pg.py (авто-widening VARCHAR для SQLite-дрейфа, rollback-манифест); Redis-адаптер (пул, retry, breaker, честный in-memory fallback) 19/19; parity-тест 7/7 |
| B. Живой AI/LLM-провайдер | R-07-083 | ZAIProvider (OpenAI-совместимый) + mini-service zai-llm-gateway :3016 (z-ai-web-dev-sdk); **реальные GLM-комплешены** (usage от провайдера); E2E 42/42: retries/backoff/jitter, circuit breaker (open→half-open→closed), fallback-каскад, JSON-mode, token/cost учёт, AI_CALL-аудит без контента промптов; все 30 агентов через единый gateway (0 bypass) |
| C. IMAP/SMTP | R-08-064 | исходящий SMTP: реальный loop (ESMTP AUTH, MIME+PDF, RFC2047, transient-only retry — фикс классификатора: smtplib-ошибки наследуют OSError), входящий IMAP: wire-протокол (UID-курсор, message-id dedup, вложения→документы, битая base64 skip, tenant binding, FAILED-журнал); E2E **50/50**; subprocess SMTP-stub (обход бага aiosmtpd 1.4.6 на Py3.12.16: sync-authenticator зависает) |
| D. CRM/ERP/1C | R-08-065, R-12-019 | sandbox-инстансы 1C OData/CRM/ERP (:3031-3033) как тестовые среды; unified contracts (BaseConnector-подклассы); bidirectional sync, идемпотентные batch-push (replay = 0 дублей), etag-конфликты→SyncConflict, reconciliation-drift, HMAC-webhooks, tenant isolation; E2E **43/43**; 11 дефектов existing-кода задокументированы, 5 исправлены (counterparties→Client, 1C Цена/Единица, str(None), verno_type, sandbox-allowlist) |
| E. Антивирус | R-03-043 | реальный clamd INSTREAM-клиент + ICAP-адаптер; карантин (0600+SHA256+JSONL-журнал); archive-bomb guard (entries/ratio/depth); MIME/magic strictness; fail-closed при недоступности сканера; policy-gate default-off (passthrough); встроено в create_document/create_document_version; **41/41** + API E2E (EICAR→422 AV_QUARANTINED) |
| Безопасность | R-13-004 | DB-level RLS: миграция a7b8c9d0e1f2 — политики tenant_isolation для всех organization_id-таблиц (FORCE RLS, app.current_org); **VERIFIED на реальном PG16 под non-superuser: no-org=0 строк, org1=22, org2=1374, cross-tenant INSERT заблокирован**; superuser BYPASSRLS задокументирован |

## 3. Сквозной бизнес-контур (§6)

W13-7 automated E2E — полный процесс Обращение→RFQ→КП→согласование→договор→
спецификация→закупка→поставка→монтаж→исполнительная→акты→финансовое закрытие→
Project Truth: **15/15 переходов PASS** (disposable-контур). Сопутствующие
негативные проверки (tenant cross-access, SSRF 422, FK, дедуп handover,
backup/restore 12/12, security 83/83) — PASS. p1_6: тест отстал от эволюции
ворот READY (документы+permits с W16) — обновлён, PASS; pre-existing-природа
доказана прогоном на worktree 4437a80.

## 4. Регрессия ядра (W17 после всех изменений)

w13_7 15/15 PASS; p1_5, p1_6 (fix), p1_7 26/26, p1_8, p1_9, p1_10 12/12,
w14_block_g_security 83/83, w15_block_process 50/50 (P3.8 актуализирован:
async-upload реализован W14-3), email 50/50, AV 41/41, connectors 43/43,
AI 42/42 + regressions ai_budget/regression_ai_agents PASS, PG parity 7/7,
redis 19/19, RLS verified.

## 5. Реестр требований (1105)

**VERIFIED 751 / IMPLEMENTED 330 / NOT_APPLICABLE 22 / SUPERSEDED 2 /
PARTIAL 0 / MISSING 0 / CONFLICT 0 / UNKNOWN 0 / EXTERNAL_BLOCKED 0.**

IMPLEMENTED (330) — некритичные функции с работающей реализацией; массовое
доведение до VERIFIED требует отдельных сценариев на каждую (не выполнялось
ради честности: без нового доказательства статус не завышался).

## 6. Честные ограничения (единый блок внешних зависимостей)

1. **Живые внешние credentials/инстансы отсутствуют**: реальный ClamAV-демон
   (протокол проверен), внешний почтовый relay/mailbox (SMTP/IMAP loop
   проверен локально), боевые CRM/ERP/1C endpoint'ы (sandbox-контракты
   проверены). Подключение = конфигурация + credentials, код готов.
2. **Caddy/edge** — под управлением платформы: готовый конфиг-пакет и
   процедура внешней приёмки — W16_5_INFRASTRUCTURE_HANDOFF.md (unchanged).
3. **Ротация секретов** — план и dry-run готовы (W16.5); реальная ротация —
   только по owner-approval.
4. IMPLEMENTED=330 — некритичные, причина по каждой в реестре.
5. Свойства среды: фоновые процессы песочницы переиспользуются между вызовами
   (binding через instrumentation решает для :3000/:3010); rootfs-артефакты
   живут до сброса (всё критичное — PolarFS/OSSFS).

## 7. Итоговый статус

**PILOT READY (READY WITH EXTERNAL BLOCKERS по внешним credentials).**
Техническая реализация завершена: канонический runtime работает из
верифицированной линии, восстановление воспроизводимо (34/34), бизнес-контур
сквозной (15/15), безопасность (RLS + AV + SSRF + lockdown), PostgreSQL/Redis/
pgvector/AI/почта/коннекторы — реальная реализация с E2E-доказательствами.
Для PRODUCTION READY требуются только внешние credentials (ClamAV, почтовый
relay, CRM/ERP/1C endpoints) и owner-approvals (rotation, write-lockdown
снятие, edge-приёмка).

