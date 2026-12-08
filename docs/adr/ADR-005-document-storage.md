# ADR-005: Document Storage — приватный local-адаптер + интерфейс S3; подписанные URL

REQ: R-03-055 (ТЗ §55 «ADR-005 Document Storage»), ТЗ 3.12, 8.46-8.47, 13.25-13.26.

## Context

Документы (PDF/DWG/XLSX, версии, страницы, чанки) — чувствительные данные
проекта. ТЗ предполагает S3-compatible Object Storage (ч.3 §82), но стек
Object Storage (как и Redis) — внешний блокер (R-09-002, W14_PLAN). Пилот
работает на одном узле; при этом правила доступа к файлам должны быть
едиными для обоих режимов.

## Decision

1. Абстракция `StorageAdapter` (save/read/delete/exists/signed_url) —
   `app/services/storage.py`; бэкенды: `LocalAdapter` (по умолчанию) и
   S3-адаптер (интерфейс готов, подключение — конфигурацией при появлении
   Object Storage).
2. Local-режим: приватный каталог вне веб-корня (`STORAGE_DIR`), доступ только
   через API; прямой веб-доступ к файлам отсутствует.
3. Выдача файлов — только подписанные org+user URL (`signed_url` с TTL) —
   правила доступа одинаковы для local и S3.
4. Целостность: sha256/mime/size фиксируются при каждой версии документа;
   идентификаторы — org-скоуп; связь с `document_versions` через `document_id`.
5. Резервное копирование: full-backup БД+storage одним конвейером
   (`maintenance_service.create_full_backup`, опциональное Fernet-шифрование,
   R-13-056); offsite-каталог — `docs/dev/DISASTER_RECOVERY.md`.
6. Границы честно: шифрование файлов at-rest в local-режиме отсутствует
   (ограничение среды — `docs/dev/SECURITY_POSTURE.md` §2); streaming uploads
   нет — файл читается целиком с лимитом 100 МБ (`config.upload_max_bytes`,
   R-03-064).

## Consequences

- (+) Единые правила доступа и проверки целостности; замена на S3 — без
  изменения вызывающего кода.
- (+) Приватный каталог + подписанные ссылки закрывают основные сценарии
  утечки в пилоте.
- (−) Диск одного узла — ограничение объёма; рост → S3-адаптер (готов).
- (−) 100 МБ в память запроса — осознанный компромисс пилота (см. PERFORMANCE).

## Status

accepted — 2026-11-08.

## Evidence

- `app/services/storage.py:1-25` — StorageAdapter ABC, подписанные URL.
- `app/core/config.py:95` — upload_max_bytes = 100 МБ.
- `tests/regression_storage_isolation.py`, SIH-1/SIH-2 — изоляция storage в тестах.
