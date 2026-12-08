# api.md — API-конвенции (ТЗ ч.3 §54, ч.5; R-03-054)

Подробная фиксация контрактов — `docs/dev/CONTRACT_TESTING.md` (Block B).
Здесь — сводка для ориентировки.

## 1. Поверхность

- База: `/api/v1/**` (FastAPI, `mini-services/modulcontrol-backend`), 324+ пути;
  OpenAPI — `/api/openapi.json` (генерируется из кода; вне production — P1-7);
  дрейф спецификация↔код проверяет контрактный тест (`tests/w14_block_b_api.py` B4).
- Прокси: Next.js `/api/mc/** → 127.0.0.1:3010` (серверно, формат сохраняется).
- Realtime: SSE `/api/mc/realtime/**` (ticket 60с против JWT, стрим-пасsthrough).
- System: `/live`, `/ready`, `/health`, `/metrics` (Prometheus-текст, вне prod).

## 2. Единый конверт (R-05-003)

- успех: `{ "data": …, "meta": … }`; списки — `meta.page/page_size/total`
  (`envelope.paginated()`);
- ошибка: `{ "error": { "code", "message", "details", "request_id" } }`
  (`app/core/errors.py`); `meta.request_id` = заголовок `X-Request-ID`
  (middleware, сквозной в логах);
- ответ — только через `envelope.ok/paginated/accepted`; ошибки — только через
  `AppError`-подклассы; собственные форматы запрещены (ТЗ 5.4).

## 3. Коды и долгие операции (R-05-005)

- 200/201 — синхронный результат; 202 Accepted + `{job_id, status: QUEUED}` —
  всё дольше ~2с или по ТЗ через job: /ai/analyze, /rfqs/{id}/analyze,
  /contracts/{id}/analyze, /equipment/{id}/suggest-alternatives, bulk>50,
  /imports; статус — `GET /jobs/{id}`;
- 409 — бизнес-конфликт (VERSION_CONFLICT, WORKFLOW_TRANSITION_REQUIRED,
  SYSTEM_RULE_IMMUTABLE, ACT_AMOUNT_FROZEN…); 422 — валидация/workflow;
  403 — нет права (+ACCESS_DENIED в security_logs); 404 — не найдено ИЛИ чужая
  организация (не раскрывать существование, ТЗ 13.50).

## 4. Права и org-scope

- право каждого эндпоинта — `auth.require(...)` по каталогу
  `app/core/permissions.py` (~165 разрешений, роли OWNER/ADMIN/…, API-принципалы);
- org-контекст — только из JWT; чужой id → 404; клиентский org_id в теле
  полномочием не является;
- переходы статусов несут собственное право (edge-permissions в
  `app/domain/workflows.py`) → `docs/workflows.md`.

## 5. Пагинация, bulk, идемпотентность, версии

- пагинация generic CRUD: `page ge=1`, `page_size` default 25, `le=100`
  (`app/api/v1/crud.py:296-319`);
- bulk: до 50 элементов синхронно, больше — 202 job; actions для
  leads/rfqs/quotes/issues/jobs (Block B);
- идемпотентность: `Idempotency-Key` middleware, TTL 24ч (`app/core/idempotency.py`);
- изменение контракта — только additive; breaking — через `/api/v2/` (ТЗ 5.2);
  optimistic concurrency: `expected_updated_at` → 409 VERSION_CONFLICT
  (projects/issues/quotes, Block G).

## 6. Правила для новых эндпоинтов (обязательные, из CONTRACT_TESTING.md)

1. ответ только через envelope; 2. право из каталога; 3. org-scope в каждом
запросе; 4. мутация → аудит (+ событие, где осмысленно); 5. breaking — только v2.

## Требование → Статус → Evidence

| Требование | Статус | Evidence |
|---|---|---|
| R-03-054 (api.md) | DONE | этот файл |
| R-05-003 (конверт {data,meta}) | VERIFIED | envelope.py + контрактные тесты каждого набора |
| R-05-005 (202-паттерн) | VERIFIED | envelope.accepted() + список операций |
| R-05-064/065 (OpenAPI/типы) | PARTIAL | OpenAPI из кода + drift-тест; TS-генератор `scripts/generate-api-types.ts` |
| R-05-063/077/078/079 (правила гл.) | DONE | docs/dev/CONTRACT_TESTING.md |
