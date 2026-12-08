# MODULCONTROL — W14 EXTERNAL BLOCKERS REGISTRY (2026-11-08)

Классификация по директиве ТЗ-W14 §5: интеграции со статусом «реализованы и подключены / адаптер готов, credentials отсутствуют / mock / не реализованы / требуют внешней инфраструктуры». Mock никогда не выдаётся за живое подключение. Отсутствие credentials не блокировало остальную разработку.

| # | REQ | Блокер | Чего не хватает | Текущий статус | Что готово | Действие для снятия |
|---|---|---|---|---|---|---|
| 1 | R-03-008, R-04-002 | Живой PostgreSQL | Инстанс PostgreSQL в инфраструктуре | EXTERNAL_BLOCKED (ADR-001) | PG-совместимая модель кода, alembic-цепочка, from-zero тест; SQLite-адаптер для песочницы | поднять PG → переключить `MC_DATABASE_URL` → прогнать from-zero + наборы |
| 2 | R-04-030, R-04-063, R-09-072, R-09-093 | pgvector + GIN/HNSW | Расширения PG (vector, pg_trgm) | EXTERNAL_BLOCKED | semantic-retrieval работает через приложение-поиск; схемы индексов описаны | после п.1: `CREATE EXTENSION vector` + миграции индексов |
| 3 | R-04-070, R-13-004 | Row Level Security | PG RLS-политики | EXTERNAL_BLOCKED | изоляция на app-слое (org_id сквозной, tenant_guard before_flush) — покрыта тестами всех наборов | после п.1 включить RLS как второй рубеж (ADR-004) |
| 4 | R-03-043 | Антивирус/sandbox для upload | Внешний AV-сервис/контейнер | EXTERNAL_BLOCKED | MIME/extension/size/hash валидация (R-13-019 VERIFIED) | подключить ClamAV-контейнер → hook в pipeline загрузки |
| 5 | R-07-083, R-11-025(частично) | Живые LLM-провайдеры | API-ключи Gemini/OpenAI | EXTERNAL_BLOCKED (детерминированный/mock-режим честно помечен) | AI gateway: каскад провайдеров, fallback, schema-валидация, бюджет/приоритеты/деградации (Block D) | задать ключи в env → провайдер переключится каскадом |
| 6 | R-08-064, R-12-006(живой) | Живой email-обмен | IMAP/SMTP/Gmail/Graph credentials | EXTERNAL_BLOCKED (адаптеры + mock-транспорт готовы) | полный pipeline: RAW→CLASSIFY→LINK, threading, matching, outgoing-машина (Block E) | ввести credentials → режим PRODUCTION коннектора |
| 7 | R-08-065, R-12-013/019(живой) | Живые CRM/ERP | Инстансы Bitrix24/amoCRM/МойСклад/1С + ключи | EXTERNAL_BLOCKED (mock-ERP/CRM, sync-цепочки VERIFIED в TEST) | Connector SDK, mapping, conflicts, ERP PO-цепочка, CRM WIN-push (Block E) | доступы к инстансам → TEST→PRODUCTION |
| 8 | R-12-022(живой) | Живой склад/WMS | Инстанс складской системы | EXTERNAL_BLOCKED | Warehouse Truth, конфликты источников, source priority (E/F) | доступ к API склада |
| 9 | R-09-002(частично) | Redis + Object Storage | Сервисы в инфраструктуре | EXTERNAL_BLOCKED | in-memory очереди/кэш/локальный storage + S3-интерфейс (ADR-005) | поднять сервисы → переключить конфиг |
| 10 | R-03-075/076, R-14-046..054(прогон) | Docker-демон, CI-runner | Внешний runtime/CI | EXTERNAL_BLOCKED (артефакты созданы: docker-compose.yml, checks.sh, DEPLOYMENT.md) | compose-файл, локальный CI-скрипт, canary-план 5→25→50→100 | CI-runner → сборка/прогоны по RELEASE_GATE.md |
| 11 | R-13-031(частично) | Шифрование at-rest БД | SQLCipher/FDE для SQLite | PARTIAL (компенсация: шифрование бэкапов Fernet — VERIFIED) | план FDE→SQLCipher в SECURITY_POSTURE.md | включить SQLCipher или перейти на PG+FDE |

**Итог:** 11 блокеров, все — внешние по природе (инфраструктура/credentials), каждый с готовым программным контуром. Внутренних блокеров нет.
