# MODULCONTROL — W16 IMPLEMENTATION PLAN (FINAL INTERNAL REQUIREMENTS CLOSURE)

Дата: 2026-11-10. База: git `a3e88f0` (W14-3 Block B+C) + восстановленные данные (см. `W16_RESET_CHECKPOINT_20261110.md`).
Контрольная точка W15 `1e784d0` отсутствует (сбросы 2026-11-10, дважды: ~11:31 и ~17:07 UTC). Продолжение — с доступного checkpoint, W13–W15 заново не запускаются.
Реестр: `docs/w14/MODULCONTROL_MASTER_REQUIREMENTS_REGISTRY.csv` (состояние W14-3; дельты W15 утеряны, статусы 8 очередных REQ = PARTIAL в обеих версиях — очередь не меняется).
Источник формулировок: реестр + точные положения ТЗ (`upload/TZ_MODULCONTROL.txt`, выписки ниже) + W15 §7 (честные остатки, `W15_IMPLEMENTATION_REPORT.md`).

## 0. Правила W16 (по директиве владельца)

- Режим IMPLEMENT AND VERIFY: реализация + тесты + evidence; не останавливаться после аудита.
- Рабочие агенты НЕ коммитят; коммиты — только координатор, покомитно по блокам, полный diff перед коммитом.
- Скоуп строго = 8 REQ: R-01-043, R-02-061, R-05-026, R-12-006, R-12-035, R-13-031, R-13-067, R-13-076. Расширения — только если прямо требует исходное ТЗ в пункте требования.
- Расхождение очереди: директива называет R-05-026 «alias-пути»; реестр/ТЗ §5.26 — контракт documents upload-url (presigned) / confirm-upload / process. По правилу «для каждой записи взять из реестра» реализуется контракт ТЗ §5.26; alias-семантика (создание/разрешение/конфликты/удаление источника/аудит) покрывается жизненным циклом одноразовых upload-алиасов (tickets) внутри этого контракта.
- EXTERNAL_BLOCKED не маскируется: live-creds (Graph/Gmail/S3/SharePoint online, KMS/HSM, RLS уровня СУБД) — внешний остаток; внутренние адаптеры и enforcement доводятся до конца и проверяются против локальных stub.
- VERIFIED только при наличии тестов+evidence.
- Изоляция: тесты через `tests/run_isolated.py` (isolated_backend, свой порт, временная БД/storage); живой :3010 — только для браузерных сценариев координатора (write-lockdown снят решением владельца для W16-записей, см. checkpoint §2.3).
- Миграции: один алебик-лайн (без веток): `i1j2k3l4m5n6 → <w16-block-A> → <w16-block-C>`; блок B миграций не требует. From-zero прогон обязателен в финале.
- W13-7 E2E (15/15) и W14-регрессия остаются зелёными.

## 1. Очередь (формулировки ТЗ — дословно)

| REQ | ТЗ | Требование (ТЗ дословно/сжато) | Остаток (W15 §7 + реестр) |
|---|---|---|---|
| R-01-043 | ч.1 §29 | Отрасли (строительство, промышленность, автоматизация, медоборудование, инженерные системы, энергетика, машиностроение, др.); ядро отраслево-нейтрально; «Отраслевые правила должны быть конфигурацией: Industry→Rules→Document Types→Equipment Types→Workflows→Validation Rules» | Нет справочника Industry (Client.industry — свободный текст) и org-справочника Document Types (свободные строки); звенья Rules/Equipment Types/Workflows/Validation Rules есть — замкнуть цепочку |
| R-02-061 | ч.2 §61 | Multi-Company: «Holding ├── Company A/B/C с разграничением данных» | Изоляция данных доказана (org-FK guard); отсутствует сама структура: parent/holding-поля Organization, иерархия, права holding, UI |
| R-05-026 | ч.5 §5.26 | Documents API: `POST /documents/upload` (multipart), «для больших файлов предпочтительно» `POST /documents/upload-url` (presigned URL), `POST /documents/{id}/confirm-upload`, `POST /documents/{id}/process`, `GET /documents/{id}/processing-status` | upload-url / confirm-upload / process отсутствуют; остальное есть (W15 сверка §5.26: поля все присутствуют) |
| R-12-006 | ч.12 §12.9 | Email Connector: «IMAP / Microsoft Graph / Gmail API / SMTP — в зависимости от инфраструктуры клиента» | IMAP+SMTP готовы; Graph/Gmail HTTP-адаптеры не написаны; test_connection без обработчика email_imap |
| R-12-035 | ч.12 §12.38 | Document Storage Integration: «S3, S3-compatible, WebDAV, SharePoint, Google Drive, OneDrive» через Connector → VERNO Document Registry | LocalStorage+S3Storage есть; WebDAV/SharePoint/GDrive/OneDrive драйверы не реализованы |
| R-13-031 | ч.13 §13.40–13.41 | IN TRANSIT + AT REST; ключи: «key management, rotation, access control, audit» | TLS+Fernet есть; ротация ключей — процедурный остаток → автоматизировать (версионирование ключей, re-encrypt, аудит операций с ключами) |
| R-13-067 | ч.13 §13.83–13.84 | Retention: «Организация может определить documents/logs/AI runs/emails/notifications собственными retention policies»; Privacy Boundary: «разделять business/personal/technical/security/AI data и применять разные retention/access policies» | Org-настраиваемых retention-политик нет; privacy-таксономия как поле контента — остаток |
| R-13-076 | ч.13 §13.93 | Security DoD (23 критерия ТЗ): tenant isolation, authorization, RLS, RBAC, ABAC, documents ACL, private storage, file validation, secrets, scoped keys, service accounts, AI permissions, immutable audit, security logs, API protection, rate limits, prod isolation, backup, restore test, incident workflow, deletion control, AI data control, security regression | Остаток внутренний: documents ACL, ABAC, audit-триггеры БД, incident workflow (регламент); RLS = EXTERNAL (SQLite/СУБД-уровень), приватный S3-бакет = EXTERNAL |

## 2. Блоки и порядок

### W16-A — Справочники и организационная модель (R-01-043, R-02-061)
1. **Industry directory** (глобальный справочник, tenant-guard global): модель `industries` (code, name, description, is_active, sort), seed 8+ отраслей из ТЗ §29; admin CRUD + lifecycle (ACTIVE/ARCHIVED, деактивация не ломает ссылки); связь цепочки: `business_rules.industry_code` (опц.), выбор Industry в профилях org → фильтрация каталогов (doc types/equipment types) по отрасли.
2. **Document Types directory** (org-scoped): модель `document_types` (org_id, code, name, industry_code?, is_active); автосид из существующих distinct document_type значений (совместимость); админ-API; валидация document_type против справочника в пользовательских формах (upload/spec) — мягкие ворота: неизвестное значение → ошибка валидации с подсказкой, legacy-значения зарегистрированы сидом.
3. **Holding hierarchy**: `organizations.parent_organization_id` (nullable, FK→organizations, CHECK parent != id); сервис: создание родителя/дочерней, защита от циклов (обход предков), глубина ≤ N (защита); данные дочерних org НЕ разделяются автоматически (изоляция остаётся строгой — без утечек); наследование настроек: org.settings.holding_policy — явный allowlist (fallback-настройкиFeatureFlag/BusinessRule scope HOLDING); права: holding-scoped роль HOLDING_ADMIN — cross-org read-only отчётность (явно выданная), иначе никакой утечки; UI: дерево организаций в админке.
4. Сквозной тест ≥3 организаций (holding + 2 компании): изоляция, права, отсутствие утечки клиентских/финансовых данных.
Тесты: `tests/w16_block_a_directories.py` (Industry/DocTypes: CRUD, lifecycle, валидация, tenant isolation, permissions, совместимость) + `tests/w16_block_a_holding.py` (иерархия: циклы, наследование, изоляция, права, 3+ org).
Миграция: `xxxx_w16_block_a_directories_holding` (industries, document_types, organizations.parent_organization_id, business_rules.industry_code).

### W16-B — Alias (presigned upload) и интеграционные хвосты (R-05-026, R-12-006, R-12-035) — 2 параллельных агента
**2-a R-05-026 documents alias-контракт:**
- `POST /api/v1/documents/upload-url` → создаёт ОДНОРАЗОВЫЙ upload-алиас (ticket: token, entity/org context, expires_at ~15 мин, max_bytes, expected_sha256?); presigned-путь `/api/v1/documents/upload-alias/{token}` (PUT multipart) для локального хранилища; создание document в PENDING.
- `POST /api/v1/documents/{id}/confirm-upload` — фиксация: sha256, размер, версия v1, постановка в очередь обработки; повторный confirm → 409; чужой org → 404; истёкший/использованный token → 410/404.
- `POST /api/v1/documents/{id}/process` — явный (ре)запуск обработки (домен-идемпотентно, версии immutable).
- Поведение при удалении документа → алиас инвалидируется; аудит DOCUMENT_UPLOAD_URL_ISSUED/CONFIRMED/REJECTED; endpoint-only статусы P0-8 сохраняются.
- Тесты `tests/w16_block_b_documents_alias.py`: создание/изменение/разрешение/конфликты/истечение/удаление источника/аудит/permissions/tenant isolation.
**2-b R-12-006 + R-12-035 адаптеры:**
- Graph/Gmail email-адаптеры в `app/services/connectors.py` (контракт как IMAP/SMTP: конфиг-поля в PROVIDERS, fetch/send, token refresh, Message-ID дедуп, envelope mapping, ошибки→retry/DLQ по существующей pipeline); `test_connection` для email_imap (лёгкая IMAP-проверка) + для graph/gmail (token-валидация).
- Storage-драйверы WebDAV/SharePoint/GDrive/OneDrive в `app/services/storage.py` (StorageAdapter: save/read/delete/exists/signed_url; WebDAV: signed через внутренний прокси-токен; GDrive/OneDrive/SharePoint: OAuth2 client-credentials/service account; S3-compatible уже есть).
- Тесты `tests/w16_block_b_adapters.py`: локальные stub-серверы (127.0.0.1 HTTP) — авторизация, mapping, sync, идемпотентность, ошибки, retry, DLQ, аудит; live-creds → EXTERNAL_BLOCKED (декларативно, без маскировки).
Миграций нет (конфиг-поля PROVIDERS в metadata/JSON).

### W16-C — Безопасность (R-13-031, R-13-067, R-13-076) — после A, параллельно 3 агента
**3-a R-13-031 ключи:** версионирование Fernet-ключей (`MC_FERNET_KEY` + `MC_FERNET_KEYS_PREVIOUS`), encrypt-всегда-текущим / decrypt-любым; сервис ротации (CLI/endpoint admin): re-encrypt секретов/бэкап-ключей, отчёт до/после; аудит ключевых операций (key_id, actor, action: ROTATE/USE-FAIL) в security_logs; access control: ключи только env/защищённое хранилище (уже есть), fail-fast. Тесты `tests/w16_block_c_keys.py`: rotate→старые данные читаются→новые пишутся новым→re-encrypt→предыдущий выведен→аудит.
**3-b R-13-067 retention:** модель `retention_policies` (org_id, domain: documents|logs|ai_runs|emails|notifications, data_class: business|personal|technical|security|ai, days, action: DELETE|ANONYMIZE|ARCHIVE), admin API (org-scoped, permission), `retention_service`: effective rule (политика org > дефолт; защищённый класс переживает базовый срок), dry-run + enforcement (worker/scheduler + ручной run), аудит применения; privacy boundary: поле `privacy_class` на documents + access policy (personal/security — видимость ограничена). Тесты `tests/w16_block_c_retention.py`: 5 доменов × классы, приоритеты, dry-run, enforcement, изоляция org.
**3-c R-13-076 DoD:** documents ACL (колонки owner_user_id/shared_user_ids/acl_level + enforcement в documents API: read/write/delete, наследование от проекта, ужесточение), ABAC-хук (атрибутные правила: department/project-role) в authorization-точке, SQLite audit-триггеры для критических таблиц (иммутабельность audit_logs: триггер против UPDATE/DELETE), регламент `docs/dev/INCIDENT_WORKFLOW_W16.md`, сводный `docs/dev/SECURITY_DOD_W16.md` (23 критерия: DONE/PARTIAL/EXTERNAL + evidence). Тесты `tests/w16_block_c_security_dod.py`: ACL негативные + обход прямым API-вызовом невозможен, ABAC, audit-иммутабельность, регрессия политик.
Миграция: `xxxx_w16_block_c_security` (retention_policies, documents ACL/privacy_class, ключевые индексы).

### W16-D — D-SI-500 (SQLite WAL/retry) — решение
ТЗ не содержит обязательного требования WAL (ч.13 — доступность/целостность на уровне политик). Одиночный писатель SQLite — осознанная архитектура. В W16-D: включить `busy_timeout` + WAL в engine connect_args (безопасное улучшение надёжности, снимает `database is locked` в конкурентных легитимных сценариях) + retry-обёртка в isolated harness. Не задерживает W16; фиксируется как улучшение, не как обязательство ТЗ.

## 3. Проверки после каждого блока
1. Профильный набор блока (run_isolated) — PASS.
2. Смежные W14-наборы (block_a_rules / block_b_api / block_e_integrations / block_d_ai по касанию) — PASS.
3. `bun run lint` (если UI затронут).
4. Evidence в дельту блока (`docs/w16/w16_delta_<block>.tsv`).
5. Координатор: diff-ревью → коммит блока.

## 4. Финал (§9 директивы)
- Все W16-наборы + W14-регрессия (9/9) + W13-7 E2E (15/15) + from-zero migration + безопасность + браузерные сценарии затронутых функций (agent-browser, живой стек :3000/:3010).
- Мастер-реестр: дельты 8 REQ (единственный писатель — координатор), матрица ТЗ, W16_IMPLEMENTATION_REPORT.md, W16_TEST_REPORT.md, обновлённые блокеры, коммиты, компактный checkpoint.
- Автоматическое «весь проект завершён» НЕ объявляется: сверка, что не осталось обязательных REQ с неполным статусом (внутренние PARTIAL = 0; внешние — честно в блокерах).
