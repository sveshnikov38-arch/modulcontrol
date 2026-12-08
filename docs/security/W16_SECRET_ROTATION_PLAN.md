# W16 SECRET ROTATION PLAN (owner-approval required)

Статус документа: **ГОТОВ К OWNER-APPROVAL**. Ротация НЕ выполнялась (W16/W16.5).
Все проверки выполнены на disposable-копии БД (см. W16_5_SECRET_ROTATION_READINESS.md).

Дата подготовки: 2026-11-17 (W16.5-OWNER-GATE §1).
Инструмент: `mini-services/modulcontrol-backend/scripts/security/key_migration_tool.py` (v1.0).
Источник истины по механизму: `app/core/config.py`, `app/services/connectors.py`, `bootstrap.sh`.

## 0. Что известно о секретах (факт)

| Секрет | Где живёт | На что влияет |
|---|---|---|
| `MC_JWT_SECRET` | PFS `/home/user_skills/modulcontrol-secrets/modulcontrol-secrets.env` (mode 600/700; единственный разрешённый источник, fail-closed) | подпись JWT (access/refresh), SSE-билетов; derive HMAC-ключа подписи document-links (если не задан явный `MC_DOCUMENT_LINK_SECRET`) |
| `MC_FERNET_KEY` | тот же PFS-файл | Fernet-шифрование: `users.mfa_secret`, `integrations.credentials_encrypted`, `webhook_endpoints.secret_encrypted`; схема: `Fernet(base64(sha256(значение)))` |
| Публичный дефолт | `change-me-in-production-modulcontrol` | запрещён в production (fail-fast `validate_production_security`); для document-links HMAC применяется отдельная проверка в bootstrap |

Проверки bootstrap (не ослабляются при ротации): JWT ≠ дефолт; FERNET ≠ дефолт; JWT ≠ FERNET; непустые.

Зашифрованные данные в восстановленной БД (пара `632160348d…` + storage 232, W16):
- `users.mfa_secret` — 1 значение (admin, rowid 1, entity `61871dfe-9d8a-4146-90aa-abf5572a618a`);
- `integrations.credentials_encrypted` — 3 строки, все NULL (EMPTY_INTENTIONAL);
- `webhook_endpoints` — 0 строк.

## 1. Последствия ротации (что должен понять владелец ДО одобрения)

### 1.1 Ротация MC_FERNET_KEY (шифрование)
- Все зашифрованные блобы перешифровываются инструментом: decrypt(old) → encrypt(new) в ОДНОЙ
  транзакции + round-trip проверка + manifest для отката.
- MFA-секрет admin остаётся валидным: повторный enroll НЕ требуется (это прямое следствие
  round-trip-гарантии инструмента, проверено на disposable-копии).
- Значения, не читаемые ни старым, ни новым ключом (UNREADABLE) или не являющиеся Fernet-токеном
  (NOT_TOKEN), инструментом НЕ трогаются и БЛОКИРУЮТ миграцию по умолчанию (стоп-критерий,
  exit 2). Принудительное продолжение — только осознанно, через `--skip-unreadable`.
- Отключение сервиса на время миграции ОБЯЗАТЕЛЬНО (миграция должна выполняться на остановленном
  backend'е или под maintenance-lock: `scripts/security/maintenance_lock.sh`); параллельная запись
  в БД во время ротации недопустима.
- После ротации новый `MC_FERNET_KEY` записывается в PFS-файл (mode 600) ДО старта backend.

### 1.2 Ротация MC_JWT_SECRET (подпись токенов)
- Все выданные access/refresh токены и SSE-билеты инвалидируются мгновенно: все пользователи
  перелогиниваются. Активные сессии обрываются.
- ВНИМАНИЕ: HMAC-ключ подписи document-links (signed download URL) выводится от `jwt_secret`
  с домен-разделителем. При ротации JWT все ранее выданные signed-ссылки станут недействительными
  (отказ 403 при повторном использовании). Это НЕ потеря данных — ссылки выдаются заново через
  обычный flow скачивания. Чтобы избежать инвалидации ссылок, задайте явный
  `MC_DOCUMENT_LINK_SECRET` ДО ротации JWT (тогда derive не зависит от jwt_secret).
- Сами JWT не хранятся в БД — перешифровка не нужна; БД-значения не затрагиваются.
- Если в БД есть блобы, зашифрованные по legacy-схеме (derive от jwt_secret — только при
  историческом пустом MC_FERNET_KEY), то ротация JWT без предварительной миграции на отдельный
  FERNET сделает их нечитаемыми. В восстановленной БД таких блобов НЕТ (mfa_secret читается
  отдельным MC_FERNET_KEY — доказано W16/W16.5); правило: сначала FERNET-миграция, потом JWT.

### 1.3 Порядок (рекомендуемая последовательность)
1. FERNET-миграция (инструмент, на остановленном backend'е) + обновление PFS + старт + проверка.
2. (Опционально, отдельным окном) установка явного `MC_DOCUMENT_LINK_SECRET`.
3. (Опционально, отдельным окном) ротация JWT с обновлением PFS + рестарт (все перелогиниваются).

## 2. Процедура FERNET-ротации (пошагово, по owner-команде)

```bash
# 0. Предварительно: остановить backend; убедиться, что PFS-файл читается (bootstrap fail-closed).
# 1. Сгенерировать новый ключ (ЗНАЧЕНИЕ НИКУДА НЕ ВЫВОДИТЬ):
NEW=$(python3 -c "import secrets; print(secrets.token_hex(32))")
# 2. Инвентаризация (read-only, на БОЕВОЙ БД безопасна):
key_migration_tool.py inventory --db <DB> --old-source "$MC_FERNET_KEY" --new-source "$NEW"
#    Стоп-критерий: если есть UNREADABLE/NOT_TOKEN — миграция заблокирована, решение владельца.
# 3. Dry-run (без изменений):
key_migration_tool.py migrate --db <DB> | cat
# 4. Применение (одна транзакция, round-trip, manifest):
key_migration_tool.py migrate --db <DB> --apply
# 5. Обновить PFS: MC_FERNET_KEY="$NEW" (атомарно: временный файл mode 600 + mv).
# 6. Старт backend (bootstrap fail-closed), проверка: health 200, login, MFA-статус admin.
# 7. Проверка inventоry пост-фактум: OLD_KEY_OK=0, NEW_KEY_OK=N.
```

Откат (если после ротации обнаружен дефект):
```bash
# backend остановлен; PFS ещё содержит новый ключ (или уже возвращён старый — см. ниже)
key_migration_tool.py reverse --db <DB> --apply   # decrypt(new) → re-encrypt(old) по manifest
# вернуть старый MC_FERNET_KEY в PFS (атомарно), старт, проверка.
```

## 3. Гарантии и ограничения инструмента (проверено W16.5)

- plaintext НИКОГДА не выводится; в manifest — только sha256-отпечатки (12/16 hex) блобов и
  key-source, rowid, счётчики;
- сбой в середине миграции = откат транзакции (БД байт-в-байт не изменена);
- повторный запуск после успешной миграции — идемпотентный no-op;
- reverse работает строго по manifest с проверкой отпечатков обоих ключей;
- rollback восстанавливает plaintext под старым ключом; байт-в-байт совпадения ciphertext с
  исходным НЕТ (Fernet содержит случайные IV/время) — это ожидаемо и на целостность данных
  не влияет (проверено: классификация OLD_KEY_OK×1 восстановлена, приложение расшифровывает).

## 4. Критерии успеха ротации (по факту, после owner-команды)

1. inventory: OLD_KEY_OK=0; UNREADABLE=0; NOT_TOKEN=0.
2. Приложение (boot с новым ключом) расшифровывает mfa_secret admin; логин/MFA работают.
3. bootstrap fail-closed проходит с новым PFS-файлом.
4. Manifest сохранён (откат возможен в течение всего окна наблюдения).
5. Отпечатки старого/нового ключей зафиксированы в отчёте ротации (значения — никогда).

## 5. Отпечатки, зафиксированные при W16.5 dry-run (не секреты)

- old key source fp (текущий MC_FERNET_KEY из PFS): `dd9342e4e8cf`
- new key source fp (одноразовый тестовый ключ dry-run): `c02fe442755d`
- мигрированная строка: users.mfa_secret rowid=1 entity=`61871dfe-9d8a-4146-90aa-abf5572a618a`
  (old blob sha16 `b3ad84efcfcab540…` → new blob sha16 `07ebac2dfd19c93d…`)

## 6. Статус

| Пункт | Статус |
|---|---|
| Механизм загрузки секретов исследован | VERIFIED |
| key_migration_tool + rollback исследованы | VERIFIED |
| Dry-run миграции на disposable-копии | VERIFIED (8 шагов, см. W16_5_SECRET_ROTATION_READINESS.md) |
| Классификация значений | VERIFIED (1 OLD_KEY_OK / 19 EMPTY / 0 UNREADABLE / 0 NOT_TOKEN) |
| Расшифровка исходным ключом / повторное шифрование тестовым | VERIFIED |
| Rollback на disposable-копии | VERIFIED |
| Доступность данных приложению после миграции | VERIFIED (decrypt + boot health 200, write-lockdown ACTIVE) |
| Реальная ротация | НЕ ВЫПОЛНЯЛАСЬ — ожидает owner-approval (настоящий документ) |
