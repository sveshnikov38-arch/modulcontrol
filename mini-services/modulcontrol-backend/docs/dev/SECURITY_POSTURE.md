# Security Posture — MODULCONTROL backend

Статус: W15-F (security ч.13), режим DELIVERY. Дата: 2026-11-09.

Документ фиксирует фактическое состояние безопасности контура (без приукрашивания):
что реализовано в коде и проверено тестами, что компенсируется, а что остаётся
внешним (deploy/СУБД/организационные меры). Смежные документы:
docs/dev/SECURITY_DOD_W15.md (критерии ТЗ 13.93), docs/dev/INTEGRATION_DOD.md.

## 1. Шифрование (ТЗ 13.40)

### In transit
- TLS терминируется на прокси/деплой-уровне — **внешнее** (конфигурация окружения;
  в коде разрешён только http на loopback изолированных тестовых контуров).
- Токены передаются ТОЛЬКО в заголовке Authorization (JWT в query запрещён —
  P1-7; тест: tests/e2e_p1_7_security.py §3).
- Подписанные файловые ссылки: HMAC-SHA256 + TTL 600 c, привязка org+uid
  (app/services/storage.py, W1-2/DEF-015; тест: w15_block_security S1.file).

### At rest — реализовано в коде (VERIFIED)
- **Бэкапы**: шифрование Fernet (R-13-056) — `maintenance_service.create_full_backup(
  name, encryption_key=...)`: database.db и storage.tar.gz пишутся только как
  `.enc`, plaintext рядом не остаётся, манифест содержит sha256 шифртекста.
  Restore: `decrypt_full_backup` → sha-сверка → `PRAGMA integrity_check`
  (R-13-058). Evidence: tests/w14_block_g_security.py G11.1–G11.7 (83/83 PASS).
- **Секреты интеграций/webhook**: Fernet-шифрование в БД
  (`connectors.encrypt_secret`, ключ — settings.fernet_key; отдельный секрет,
  P1-7). Чужим ключом блоб не расшифровывается (e2e_p1_7 §2).
- **Изоляция данных организации** — компенсирующая мера для SQLite-контура:
  org-фильтры + tenant_guard (cross-tenant write block) + Document ACL (W15-F).

### At rest — внешнее (честно, не реализовано в коде)
- **SQLCipher / PostgreSQL FDE** (шифрование файла БД на диске) — НЕ реализовано.
  Текущий контур — SQLite-файл с правами на уровне ФС (обеспечивает деплой).
  При миграции на PostgreSQL — диск/кластер шифруется средствами СУБД/облака
  (EXTERNAL).
- Шифрование файлов в object storage по месту (S3 SSE и т.п.) — конфигурация
  хранилища (EXTERNAL); приватность обеспечивается подписанными ссылками.
- RLS критических таблиц — PARTIAL (см. SECURITY_DOD_W15 №3).

## 2. Ключи и ротация (ТЗ 13.41)

| Ключ | Назначение | Источник | Ротация |
|---|---|---|---|
| `jwt_secret` | подпись access/refresh | env (`MC_JWT_SECRET`/`MODULCONTROL_JWT_SECRET`); дефолт запрещён в production (fail-fast, e2e §1) | смена env + перезапуск; инвалидирует все сессии (осознанный контракт) |
| `fernet_key` | шифрование секретов в БД (интеграции/webhook) | env, отдельный от JWT (P1-7); пусто → derive от jwt_secret (совместимость, в production запрещён) | ручная процедура: перешифрование блобов не автоматизировано — **внешний остаток** (отмечено в дельте) |
| `document_link_secret` | подпись файловых ссылок (домен отделён от JWT — W1-2) | env; иначе детерминированный derive от jwt_secret с домен-разделителем | смена env; старые ссылки инвалидируются мгновенно (TTL ≤ 15 мин — окно разрыва минутное) |
| ключ бэкапа | Fernet-ключ шифрования бэкапа | передаётся оператором при создании бэкапа (не хранится рядом с артефактом) | на каждый бэкап — свой ключ (рекомендация контура; G11) |
| webhook secret | подпись доставок X-MC-Signature | генерируется (`generate_secret`), хранится зашифрованным, plaintext показывается один раз (ТЗ 8.49) | пересоздание endpoint |

Key management в объёме ТЗ 13.41: access control к ключам — env/деплой (EXTERNAL);
audit ключевых операций — создание/ротация API-ключей аудируются (REAUTH_REQUIRED
на ротацию, w14_block_g G3); автоматической ротации с двойным ключом (старый+новый
одновременно) в коде НЕТ — честно зафиксировано как внешний остаток.

## 3. Контур загрузки файлов (R-13-019/R-08-043, ТЗ 13.27/8.48)

Пайплайн каждого upload: MIME по содержимому (sniff_mime: pdf/png/jpeg/gif/zip/
OOXML/OLE2 + запрещённые MZ/ELF/gzip) → extension whitelist → MIME-prefix
whitelist → size limit (`upload_max_bytes`) → магические байты (контент vs
расширение) → malware scan hook (`MC_MALWARE_SCAN_URL`; не настроен/недоступен →
SKIPPED честно в meta/аудите, вердикт INFECTED → 422 до записи) → sha256 +
metadata → приватное хранилище. Имя файла и Content-Type клиента не являются
основанием решения. Evidence: tests/w15_block_security.py S4/S5 (79/79 PASS),
tests/w14_block_g_security.py G12, tests/e2e_p1_7_security.py §8.

## 4. Document ACL (R-13-017, ТЗ 13.23-13.24)

Документ без собственных ограничений наследует ACL проекта; явные
allowed_roles/allowed_users документа сужают (не расширяют) унаследованное;
владелец (uploaded_by) всегда имеет доступ; ACL организации изолирован
(Organization.settings["document_acl"], без миграций — вынос в колонки отдельной
миграцией). Ворота: список (GET /documents), чтение/версии/страницы/evidence/
extracted-rows, скачивание, reprocess/версии/review. Evidence:
tests/w15_block_security.py S6.0–S6.20.

## 5. Регрессионный контур

Изолированные наборы (tests/run_isolated.py; живой :3010 и постоянная БД не
используются): tests/w15_block_security.py (NEW, 79 проверок),
tests/w14_block_g_security.py (83), tests/e2e_p1_7_security.py (25),
tests/security_w12_def015_def023.py. Последний верифицированный прогон W15-F:
2026-11-09, все наборы 100% PASS (артефакты tests/artifacts/).

## 6. Открытые остатки (честно)

1. RLS на уровне СУБД — при переезде на PostgreSQL (EXTERNAL).
2. SQLCipher/PG FDE — шифрование файла БД (EXTERNAL).
3. Автоматическая ротация fernet_key с двойным ключом — процедурный остаток.
4. Внешний AV-сканер — hook готов (`MC_MALWARE_SCAN_URL`), включение —
   эксплуатационная настройка.
5. Регламент инцидентов (роли/SLA/эскалация) — организационный документ
   (в коде: детекторы/алерты R-13-060, security_logs).
6. ACL-колонки на documents (owner/allowed_roles/allowed_users как схема) —
   отдельная миграция; текущее хранилище — org settings JSON.
