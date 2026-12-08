# W16.5 SECRET ROTATION READINESS (§1)

Дата: 2026-11-17 (UTC). Направление 1 W16.5-OWNER-GATE.
Реальные секреты НЕ менялись; реальная ротация НЕ выполнялась. Все проверки —
на disposable-копии БД на PolarFS. Формат статусов: VERIFIED / IMPLEMENTED /
PARTIAL / MISSING / CONFLICT / EXTERNAL_BLOCKED / UNKNOWN.

## 1. Исходное состояние

- W16 RECOVERY REGRESSION REPORT §2 ссылалась на `docs/security/W16_SECRET_ROTATION_PLAN.md`,
  но файл в канонической линии ОТСУТСТВОВАЛ (MISSING) — план был заявлен, но не закоммичен.
  → В рамках W16.5 план создан и закоммичен (см. §6).
- Механизм секретов (без изменений с W16): PFS-файл
  `/home/user_skills/modulcontrol-secrets/modulcontrol-secrets.env` (mode 600, каталог 700,
  mtime 2026-10-13 17:25:03 — НЕ ИЗМЕНИЛСЯ, sha256 `8b464e94a392225a9d7c85ca21f35b52621f95fcd8d7e9c0ff7131192cd18910`)
  → bootstrap.sh fail-closed (единственный источник; JWT ≠ дефолт, FERNET ≠ дефолт, JWT ≠ FERNET).
- Схема шифрования: `Fernet(base64(sha256(MC_FERNET_KEY)))` — точная реплика в инструменте.

## 2. Что сделано (проверки на disposable-копии)

Disposable-копия: `/tmp/my-project/w16-5-work/secret-dryrun/dryrun.db` (PolarFS) =
pristine DB `632160348d…` (421 068 800 B) + WAL/SHM. ЦЕЛЕВАЯ (governed) БД НЕ ОТКРЫВАЛАСЬ НА ЗАПИСЬ.

| Шаг | Проверка | Результат |
|---|---|---|
| 0 | PRAGMA integrity_check / foreign_key_check / alembic на копии | VERIFIED (ok / 0 / l4m5n6o7p8q0, 152 таблицы) |
| 1 | Расшифровка исходным ключом (app-level: `connectors.decrypt_secret`) | VERIFIED (json-dict, ключ `secret`) |
| 2 | `inventory` (read-only) | VERIFIED: users.mfa_secret 17 → EMPTY×16 + OLD_KEY_OK×1; integrations EMPTY×3; webhook_endpoints 0 |
| 3 | `migrate` dry-run (без --apply) | VERIFIED: «было бы мигрировано 1», изменений нет, RC=0 |
| 4 | `migrate --apply` | VERIFIED: migrated=1, пост-проверка NEW_KEY_OK×1, OLD-кандидатов 0, manifest создан (mode 600) |
| 5 | Идемпотентность: повторный `migrate` | VERIFIED: no-op («Кандидатов нет… уже мигрировано NEW_KEY_OK=1») |
| 6 | Доступность данных приложению: decrypt тестовым ключом + BOOT health с тестовыми ключами на мигрированной копии | VERIFIED (decrypt OK; health 200; write-lockdown ACTIVE — безопасный старт) |
| 7 | `reverse` dry-run по manifest | VERIFIED («1 записей», изменений нет) |
| 8 | `reverse --apply` (rollback) | VERIFIED: OLD_KEY_OK×1 восстановлен |
| 9 | Расшифровка исходным ключом ПОСЛЕ rollback | VERIFIED (json-dict идентичен по составу) |

Отпечатки (не секреты): old fp `dd9342e4e8cf`, new (тестовый) fp `c02fe442755d`;
db_sha256_before `a0530ec2f3b8a515a2a9c03e7dbf739c6d71ecc728163a59dd52aef1a39a384c`.
Manifest: `/tmp/my-project/w16-5-work/secret-dryrun/dryrun.db.key-migration-manifest.json`.

## 3. Классификация зашифрованных значений (§1.5 задачи)

| Состояние | Количество | Комментарий |
|---|---|---|
| EMPTY_INTENTIONAL | 19 | 16×users.mfa_secret, 3×integrations.credentials_encrypted |
| OLD_KEY_OK | 1 | users.mfa_secret admin (единственный блоб) |
| NEW_KEY_OK | 0 (до) / 1 (после apply) | идемпотентность подтверждена |
| UNREADABLE | 0 | блокирующих значений нет |
| NOT_TOKEN | 0 | мусорных значений нет |

## 4. Исключение утечек (§1.9)

- Значения ключей и расшифрованные данные НИКОГДА не печатались: весь прогон — через
  env-переменные внутри одного shell (скрипт `battery.sh`, mode 600); в логах/отчётах только
  отпечатки sha256 (12/16 hex) и счётчики.
- Найденный в ходе подготовки операционный риск задокументирован: одноразовый тестовый ключ
  живёт ТОЛЬКО в рамках одного запуска; повторная генерация между запусками делает
  мигрированное значение нечитаемым (на disposable-копии это безопасно и привело лишь к
  переделке прогона с чистой копии). → В план ротации (§2) включено правило: тестовый/новый
  ключ фиксируется на всё окно миграции, значение не покидает защищённое окружение.

## 5. Ограничения

- Проверка «данные доступны приложению» выполнена на уровне decrypt-функции приложения и
  boot-health с тестовыми ключами (write-lockdown ACTIVE; логин-под MFA не прогонялся, т.к.
  TOTP-коды владельца не используются в тестах). Полный логин-тест admin возможен только
  после реальной ротации по плану §2 (шаг 6).
- Dry-run выполнялся на копии pristine-БД W16; к моменту реальной ротации состав блобов
  может измениться (новые интеграции/webhooks) — поэтому inventory — обязательный первый шаг
  процедуры, стоп-критерий UNREADABLE/NOT_TOKEN сохраняется.

## 6. Артефакты направления

- `docs/security/W16_SECRET_ROTATION_PLAN.md` — создан (MISSING → IMPLEMENTED), owner-план:
  последствия, порядок, rollback, критерии успеха.
- `/tmp/my-project/w16-5-work/secret-dryrun/` — disposable-копия + manifest + скрипты прогона
  (PolarFS; в build-tree и governed-хранилища не попадает).
- Коммит направления: см. W16_5_FINAL_REPORT.md (точный SHA256 коммита).

## 7. Итог направления

**IMPLEMENTED + VERIFIED (readiness)**. Ротация готова к owner-approval: инструмент, план,
rollback и полная dry-run-батарея проверены на disposable-копии. Проблема default JWT secret
остаётся ОТКРЫТОЙ до фактической owner-approved ротации (это честный статус, как в W16).
