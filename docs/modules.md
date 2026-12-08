# modules.md — карта модулей API (ТЗ ч.3 §54, ч.5; R-03-054)

Фактические роутеры `app/api/v1/*` (34 файла), сгруппированы по бизнес-областям.
Права каждого эндпоинта — каталог `app/core/permissions.py`; UI-экраны —
`src/components/mc/views/*` (те же области).

## Коммерческий контур
- `clients.py` — клиенты + контакты (R-04-065 уникальность);
- `suppliers.py` — поставщики + цена-история;
- `leads.py` — лиды (воронка LEAD, конверсия lead_conversion_service);
- `rfqs.py` — RFQ: импорт, требования, уточнения, AI-анализ (202);
- `quotes.py` — КП + версии + маржа (margin_checks), approval-версии (e2e_p1_5);
- `contracts.py` — договоры: версии/пункты/отклонения, AI-сверка (202).

## Проекты и содержание
- `projects.py` — проекты, спецификации(+versions/approve), baseline+diff,
  change-requests(+impact), health(+findings);
- `issues.py` — проблемы (resolve/merge, visibility-наследование);
- `dashboard.py` — сводные данные, health-тренды, evaluation-статус.

## Закупки и снабжение
- `procurement.py` — заявки (place-order P1.5-1), предложения, PO (+items);
- `supply.py` — поставки (receive/transition), склады, stock, shortages;
- `resources.py` — справочники оборудования/категорий/альтернатив.

## Исполнение и финансы
- `execution.py` — work-packages, tasks, installed equipment, acts (ворота D-1),
  as-built (check/transition), handover;
- `finance_api.py` — costs/revenues/margin, канон P1.5, закрытие проекта
  (closure_service + override).

## Документы и знания
- `documents.py` — документы/версии/страницы/чанки, OCR (worker), verify,
  evidence; извлечение таблиц (document_extractor);
- `knowledge.py` — база знаний (APPROVED-записи, KNOWLEDGE_AGENT).

## AI
- `evaluation.py` — golden cases/runs/gate-status (Block D);
- AI-запуски — через `crud.py`/`admin.py` (`/ai/analyze` 202, agents registry
  `/admin/ai/agents|tools`, промпты).

## Сотрудничество и служебное
- `comments.py` — комментарии/упоминания; `saved_views.py` — сохранённые виды;
- `notification_prefs.py`, `notification_channels.py` — уведомления (M2);
- `attention.py` — центр внимания (агрегатор алертов);
- `governance.py` — governance-реестры (правила Block A смежные);
- `admin.py` — правила (BusinessRule CRUD/simulate/test/status), security
  settings/alerts/retention, AI-реестры, maintenance;
- `auth.py` — login/register/MFA/sessions/reauth; `apikeys.py` — API-ключи;
- `billing.py` — тарифы/лимиты/usage → `docs/dev/BILLING_ARCHITECTURE.md`;
- `integrations.py` — коннекторы (1C/email/CRM-заготовки), webhooks,
  sync-конфликты (Block E);
- `bulk.py` — пакетные операции (>50 → 202 job) и импорт-стейджинг;
- `export.py` — экспорт (себестоимость закрывается правом finance.read);
- `realtime.py` — SSE-поток событий (ticket-авторизация).

## Generic-слой
- `crud.py` — org-scoped CRUD по ResourceSpec (пагинация 25/100, hooks валидации,
  optimistic concurrency expected_updated_at — Block G).

Правила для новых модулей — `docs/dev/CONTRACT_TESTING.md` §«Правила».

## Требование → Статус → Evidence

| Требование | Статус | Evidence |
|---|---|---|
| R-03-054 (modules.md) | DONE | этот файл |
| карта API | VERIFIED | `ls app/api/v1` (34 модуля) + OpenAPI 324 пути |
