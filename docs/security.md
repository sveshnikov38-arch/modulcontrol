# security.md — безопасность (ТЗ ч.3 §54, ч.13; R-03-054)

Детальные статусы и доказательства — `mini-services/modulcontrol-backend/docs/dev/`:
**SECURITY_POSTURE.md** (шифрование/ключи/бэкапы), **SECURITY_DOD.md** (критерии DoD),
**INCIDENT_RESPONSE.md**, **DISASTER_RECOVERY.md**. Здесь — карта.

## 1. Аутентификация (R-13-006/008/010)

- Email+password (bcrypt), MFA TOTP (enroll/verify/disable, backup-коды — sha256),
  API-ключи `mc_` (в БД только sha256, scoped) = service accounts (actor_type=API);
- JWT access ≤12ч / refresh 30д; ротация refresh с отзывом jti (revoked_tokens,
  персистентно); logout → revocation; device tracking `GET /auth/sessions`;
  re-auth (`assert_recent_auth`) на критических операциях (настройки
  безопасности, ротация ключей) — 403 REAUTH_REQUIRED;
- честно: реестр сессий процесс-локальный; OAuth/OIDC — адаптер-заготовка
  fail-closed (SsoNotConfigured); токены клиента — localStorage (Bearer-схема).

## 2. Авторизация: RBAC + ABAC + ACL

- RBAC: каталог ~165 разрешений (`app/core/permissions.py`), роли + user_roles,
  API-принципалы — подмножество;
- ABAC: `assert_abac` (`app/services/security_service.py`) — атрибуты
  visibility/владение/PM/org-settings; отказ → 404 + security_logs ABAC_DENIED;
- project visibility ORGANIZATION/DEPARTMENT/PROJECT_TEAM/PRIVATE — фильтр
  списков + наследование на issues (R-13-015);
- sensitive data: RESTRICTED-поля (cost/margin) — маскирование и защита записи
  без finance.read (R-13-016); document ACL — org/entity/uploaded_by + права
  document.* (поля allowed_roles/users — не введены, R-13-017 PARTIAL);
- переходы статусов — edge-permissions (`docs/workflows.md`).

## 3. Изоляция и защита данных

- org-изоляция: org_id сквозной + tenant_guard before_flush (ADR-004); чужой id
  → 404 (ТЗ 13.50);
- optimistic concurrency: expected_updated_at → 409 VERSION_CONFLICT (R-13-052);
- rate limit: auth-эндпоинты + `auth_rate_limits` (`app/core/ratelimit.py`);
- security headers + HSTS (`app/core/security_headers.py`), TLS на границе (Caddy);
- upload: ≤100МБ, whitelist расширений/MIME, магические байты, sha256 (R-13-019);
  malware-сканер — внешний AV, слот зарезервирован (честно EXTERNAL).

## 4. Шифрование и ключи (R-13-031)

- секреты/токены интеграций — Fernet (`credential_vault.py`); MFA-секреты — Fernet;
  API-ключи/backup-коды — sha256; пароли — bcrypt;
- at-rest: SQLite-файл и storage БЕЗ шифрования — ограничение среды, план
  FDE→SQLCipher (`SECURITY_POSTURE.md` §2); компенсация — опциональное
  Fernet-шифрование бэкапов (R-13-056, default OFF);
- ключи только из env (MC_FERNET_KEY/MC_JWT_SECRET/…); production fail-fast на
  дефолтном секрете; ротация процедурная (`scripts/security/key_migration_tool.py`).

## 5. Аудит и алерты

- audit_logs на каждой мутации (actor/action/old/new/request_id);
  каждый 403 → security_logs ACCESS_DENIED (шаблон маршрута, без деталей) (R-13-037);
- retention аудита: org-политика + критические записи хранятся всегда (R-13-035);
  общий механизм ретенции — `docs/dev/DATA_RETENTION.md`;
- security alerts: 5 классов детектора (burst-логины, объём экспорта, mass
  download, эскалация прав, AI-spike) — `GET /admin/security/alerts` (R-13-060).

## 6. Backup / DR / инциденты

- daily full backup (DB+storage) + offsite; шифрование опционально (R-13-056);
- RPO ≤24ч / RTO ≤30мин, процедура восстановления — DISASTER_RECOVERY.md;
- инциденты: конвейер DETECT→…→IMPROVE на lockdown/revocation/DLQ —
  INCIDENT_RESPONSE.md (пейджинг не автоматизирован — честно).

## Требование → Статус → Evidence

| Требование | Статус | Evidence |
|---|---|---|
| R-03-054 (security.md) | DONE | этот файл + SECURITY_* доки |
| R-13-006/008/010/013/015/016 | DONE | tests/w14_block_g_security.py (83/83) |
| R-13-017 (document ACL) | PARTIAL | без allowed_roles/users — SECURITY_DOD критерий 6 |
| R-13-031 (шифрование at-rest) | PARTIAL | SECURITY_POSTURE §2: FDE/SQLCipher — план |
| R-13-056/058/059/060 | DONE | G11; DR/IR доки; G8 |
