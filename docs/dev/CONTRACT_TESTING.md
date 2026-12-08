# Contract Testing (W14-3 Block B, R-05-063/064)

Дата: 2026-11-19 · Область: mini-services/modulcontrol-backend · Честная фиксация фактического состояния.

## Что зафиксировано кодом (не декларацией)

1. **OpenAPI = backend (R-05-064).** Спецификация генерируется FastAPI из кода
   (`/api/openapi.json`, вне production — P1-7), ручной спецификации нет, поэтому
   расхождение «документ ↔ код» по построению исключено. Контроль дрейфа —
   контрактный тест `tests/w14_block_b_api.py` (секция B4): сверяет
   `set(openapi["paths"])` с фактическими `APIRoute` приложения (оба направления,
   исключение — служебные `/.well-known/*`). Тест падает, если в коде появился
   маршрут, которого нет в OpenAPI (или наоборот).
2. **Единый конверт ответов (R-05-003).** Успех — `{data, meta}` (списки —
   `meta.page/page_size/total` через `envelope.paginated()`), ошибка —
   `{error:{code,message,details,request_id}}` (`app/core/errors.py`),
   `meta.request_id` = заголовок `X-Request-ID`. Это проверяется контрактными
   тестами в каждом наборе (`tests/smoke/`, `tests/w14_*`).
3. **Контракт долгих операций (R-05-005).** `202 Accepted + {job_id, status:
   QUEUED}` через `envelope.accepted()`: /ai/analyze, /rfqs/{id}/analyze,
   /contracts/{id}/analyze, /equipment/{id}/suggest-alternatives, bulk >50,
   /imports — т.е. каждая операция «дольше ~2с или по ТЗ через job» отвечает
   202, статус — `GET /jobs/{id}`.

## Что покрыто тестами per-endpoint

Полного «контракт-теста на каждый эндпоинт» НЕТ (324 пути) — честно. Покрытие
контрактов — по критическим цепочкам: 97+ наборов в `tests/` (master_spec_*,
regression_*, e2e_*, w13/w14) проверяют статус-коды, коды ошибок, конверты,
права (403), org-изоляцию (404 на чужой org) для ключевых эндпоинтов. Новые
эндпоинты W14-B покрыты `tests/w14_block_b_api.py`.

## Правила для новых эндпоинтов (обязательные)

- ответ только через `envelope.ok/paginated/accepted`; ошибка — через `AppError`
  (никаких собственных форматов — ТЗ 5.4);
- право — `auth.require(...)` из каталога `app/core/permissions.py`;
- org-scope: `organization_id == auth.organization_id` в каждом запросе; чужой id
  → `404 NOT_FOUND` (не 403, ТЗ 13.50);
- мутация → аудит (`audit_service.audit`) и, где смысл, событие (`events.emit_event`);
- изменение контракта — только additive; breaking — через `/api/v2/` (ТЗ 5.2).
