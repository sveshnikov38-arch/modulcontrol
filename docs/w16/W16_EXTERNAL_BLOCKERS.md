# MODULCONTROL — W16 EXTERNAL BLOCKERS
Дата: 2026-11-10. Наследует `docs/w15/W15_EXTERNAL_BLOCKERS.md` и W14-редакцию; уточняет блокеры по итогам W16 для 8 закрытых REQ. Формат: внешний сервис → что нужно → что проверено без подключения → что проверить после доступа.

## Блокеры, относящиеся к очереди W16

| # | REQ | Внешняя зависимость | Что нужно | Проверено без подключения (внутренняя часть VERIFIED) | После получения доступа |
|---|---|---|---|---|---|
| E1 | R-12-006 | Microsoft Graph / Entra ID | tenant_id, client_id, client_secret, UPN почтового ящика (app-разрешения Mail.Read/Mail.Send) | Адаптер fetch/send/test против локальных stub: OAuth2 client_credentials, mapping envelope, дедуп Message-ID, retry/DLQ через общий диспетчер, 401-сценарии (78 проверок) | test_connection → sync реального ящика → сквозное «письмо → RFQ» на прод-данных |
| E2 | R-12-006 | Gmail API / Google Workspace | service account JSON (domain-wide delegation) ИЛИ OAuth client_id/secret/refresh_token | Тот же адаптер-контур против stub (list/get/send raw MIME, attachments API) | Аналогично E1 |
| E3 | R-12-006 | Живой IMAP/SMTP сервер клиента | хост/порт/логин/пароль или OAuth | IMAP/SMTP-адаптеры реализованы ранее (W8 A1-A4); test_connection для email_imap добавлен в W16 | test_connection → sync → витрина почты |
| E4 | R-12-035 | S3 / S3-compatible бакет (приватный) | endpoint, bucket, access/secret key, политика приватности | S3Storage класс готов (W14), контракт подписанных URL VERIFIED на внутреннем подписывателе; LocalStorage активен | lifecycle-тесты на реальном бакете + presigned URL + reconciliation |
| E5 | R-12-035 | SharePoint Online / OneDrive / Google Drive | tenant/client/secret + site_id/drive_id; Google: service account | Драйверы WebDAV/SharePoint/OneDrive/GDrive против stub (roundtrip/auth/юникод/fail-closed) | Подключение реального сайта/диска → миграция storage_key → чтение/запись |
| E6 | R-12-035 | WebDAV-сервер клиента | base_url, учётка | WebDAV-драйвер против stub (PUT/GET/DELETE/PROPFIND) | То же |
| E7 | R-13-031 | HSM/KMS (Vault/AWS KMS/ Yandex KMS) | инстанс + политика доступа | KeyRing + ротация + аудит полностью на env-ключах (секреты не в коде, fail-fast) | Перенос мастер-ключа в KMS/HSM; ротация через провайдера |
| E8 | R-13-031 | FDE/TDE на уровне СУБД + TLS-сертификаты реального прокси | инфраструктура деплоя | Application-level Fernet (6 доменов), HSTS-заголовки, fail-fast | Включение FDE диска/кластера; выпуск сертов |
| E9 | R-13-076 | RLS (критические таблицы) | PostgreSQL (SQLite RLS не поддерживает) | Компенсация: org_id-guard на каждом запросе + tenant_guard + HTTP-негативы (81 проверка ACL/изоляции) | Миграция на PG + RLS-политики + двойная проверка изоляции |

## Внешние блокеры вне очереди W16 (унаследованы, сводка)
Полный список — `docs/w15/W15_EXTERNAL_BLOCKERS.md` (11 позиций): live LLM-провайдеры (метрики качества на живых моделях), OCR-провайдер, реальные CRM/Telegram/Slack/Teams endpoints, S3-бакет (см. E4), RBAC-сервер внешних каталогов (LDAP/SSO). Позиции, чья внутренняя часть закрыта в W16 (E1–E6), остаются в списке только в части credentials/инстансов.

## Правило честности
EXTERNAL_BLOCKED присваивается только там, где остаток ТОЛЬКО внешний. Внутренние части всех перечисленных позиций реализованы и покрыты тестами (444 W16-проверки). Mock не выдаётся за live-интеграцию.
