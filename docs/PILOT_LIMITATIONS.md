# PILOT LIMITATIONS (P1.6-9)

**Честная фиксация ограничений пилота MODULCONTROL.** Три уровня: **PILOT SUPPORTED** (можно использовать в пилоте как есть), **PILOT RESTRICTED** (можно с явными ограничениями), **PILOT NOT SUPPORTED** (не обещать клиенту). Уровни согласованы с `docs/P15_PILOT_READINESS.md` и кодом (feature flags: `automated_actions:false`, `email_connector:false`, `ai_provider:mock`).

| Возможность | Уровень | Ограничение | Что после пилота |
|---|---|---|---|
| Полный коммерческий цикл: клиент→RFQ→КП→маржа→договор→проект→спецификация→закупка→PO→поставка→исполнение→финансы→handover→закрытие | **PILOT SUPPORTED** | — | Расширение сценариев по фидбеку пилота |
| Rules Engine (Margin Guard, бюджет, дедлайны) | **PILOT SUPPORTED** | — | Каталог правил шире, редактор правил в UI |
| Project Truth (RESOLVED/CONFLICT/UNKNOWN) | **PILOT SUPPORTED** | — | — |
| Аудит действий (audit_logs) | **PILOT SUPPORTED** | — | — |
| RBAC по матрице (`docs/PILOT_ROLE_MATRIX.md`) | **PILOT SUPPORTED** | Требует настройки пользователей/ролей ПЕРЕД пилотом; 17 RBAC-эскалаций из P1.5 trace — артефакт настройки, не дефект | Тонкая настройка ролей под штат |
| Backup/Restore DB+FILES с верификацией (sha256, integrity, orphans) | **PILOT SUPPORTED** | Offsite — локальная директория (в бою — смонтированный внешний носитель) | Offsite на внешний bucket |
| Health (/health) и метрики (/metrics, в production — auth+admin.monitoring) | **PILOT SUPPORTED** | — | Внешний мониторинг/alerting |
| Дисковая защита (пороги 80/90/95, safe-list очистка) | **PILOT SUPPORTED** | — | — |
| Multi-tenant изоляция (org-скоуп, object-level auth) | **PILOT SUPPORTED** | — | — |
| Single-process backend (SSE-уведомления in-memory) | **PILOT RESTRICTED** | НЕ масштабируется на несколько процессов/реплик; SSE-тикеты живут в памяти одного backend-процесса (топология 1 backend + 1 worker, flock-гард) | Redis-тикеты / общий store для SSE, несколько реплик |
| SQLite вместо PostgreSQL | **PILOT RESTRICTED** | Один файл БД, ограничение на конкурентную запись; короткие транзакции уже обеспечены — но рост нагрузки упирается в движок | PostgreSQL (перенос, 6 известных блокеров миграции — P1.5 §10) |
| Финансовые источники | **PILOT RESTRICTED** | Только системные Cost/Revenue (акты, закупки); внешняя бухгалтерия НЕ интегрирована; CURRENT-формула единая, но без бухгалтерской сверки | Интеграция с бухгалтерией (импорт/экспорт, API) |
| AI-слой | **PILOT RESTRICTED** | mock/локальный провайдер; распознавание документов ограничено ТЕКСТОВЫМИ PDF/DOCX/XLSX (без OCR) | Реальный LLM-провайдер (openai/gemini/openai-compatible), OCR-контур |
| Clarification loop (вопросы по RFQ) | **PILOT RESTRICTED** | Вопросы фиксируются в системе, автоматического диалога с клиентом нет | Автоматизированный канал уточнений |
| Интеграции (email-коннектор, inbox) | **PILOT RESTRICTED** | Выключены по умолчанию (feature flag `email_connector:false`); email отправка КП — DRAFT_ONLY без SMTP | Включение коннектора после настройки SMTP/ящика |
| Топология worker | **PILOT RESTRICTED** | Отдельный worker-процесс ОБЯЗАТЕЛЕН в production-режиме (в dev — in-process); ровно 1 backend + 1 worker | Кластеризация воркеров на общей очереди |
| Сканы/фото документов (OCR) | **PILOT NOT SUPPORTED** | OCR отсутствует; сфотографированные/отсканированные документы не распознаются | OCR-сервис + переобучение экстрактора |
| Полностью автономный AI | **PILOT NOT SUPPORTED** | Принятие решений без человека запрещено; `automated_actions:false`, все AI-действия требуют подтверждения (`ai.approve_action`) | Постепенное открытие автодействий с аудитом |
| Автоматический inbox/email-приём заявок | **PILOT NOT SUPPORTED** | Заявки вводятся вручную; автоматический приём писем не работает | Email-коннектор + парсинг входящих |
| Production PostgreSQL / масштабирование / HA | **PILOT NOT SUPPORTED** | Только SQLite + single-process; горизонтальное масштабирование и отказоустойчивость не обеспечиваются | PG + Redis + systemd/docker-оркестрация |
| Мобильное приложение | **PILOT NOT SUPPORTED** | Только адаптивный веб (проверено на 390px); нативного приложения нет | Мобильный клиент post-pilot |

**Ограничения — часть контракта пилота; скрывать их нельзя.**

---
*Документ соответствует состоянию кода на 2026-10-07 (P1.5 readiness + P1.6 deployment/security-блоки). Пересматривается при каждом изменении уровня возможностей.*
