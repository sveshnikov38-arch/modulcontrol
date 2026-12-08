# Sandbox instance servers (W17, task 4-c — MODULCONTROL W17 block D)

Локальные TEST-инстансы, эмулирующие целевые API-контракты CRM / ERP / 1C для
сквозной проверки коннекторного слоя (R-08-065, R-12-019). Живых CRM/ERP/1C в
контуре нет — это санкционированная стратегия верификации владельца задачи;
продакшн-эндпоинты остаются честной внешней зависимостью (см. финальный отчёт).

## Запуск

```bash
/home/z/.venv/bin/python3 index.py --mode 1c  --port 3031
/home/z/.venv/bin/python3 index.py --mode crm --port 3032
/home/z/.venv/bin/python3 index.py --mode erp --port 3033
/home/z/.venv/bin/python3 index.py --mode all   # все три в одном процессе (потоки)
```

Python 3.11+ (venv `/home/z/.venv`), зависимости: `fastapi`, `uvicorn`, `httpx`
(уже в requirements backend). Bun/Node не требуется — package.json не нужен.

## Контракты

### PORT 3031 — «1С:Предприятие» OData-style (`--mode 1c`)

- Сущности: `Catalog_Контрагенты`, `Catalog_Номенклатура`,
  `Document_ПоступлениеТоваровУслуг`.
- Список: `GET /odata/StandardODATA/{entity}` → envelope
  `{"odata.metadata": "...", "odata.count": N, "value": [...]}`; каждая запись
  содержит `Ref_Key`, `DataVersion`, `@odata.etag` (W/"DataVersion%00'N'"),
  поле `updated` (для инкрементальной синхронизации).
- Query: `$top`, `$skip`, `$filter=updated gt datetime'2026-01-01T00:00:00'`.
- Совместимость с живым адаптером `app/services/connectors.py`:
  `GET /standard.odata` (service root, `_test_1c`) и
  `GET /standard.odata/{catalog}` (список, `_fetch_1c_catalog`).
- CRUD: `POST /{entity}` (создание, новый Ref_Key + DataVersion=1);
  `PATCH|DELETE /{entity}(guid'{Ref_Key}')` c заголовком `If-Match`
  (версия из `@odata.etag`); **чужая версия → 412 PRECONDITION_FAILED**
  (эмуляция конкурентного изменения в 1С).
- Auth: Basic `odata_user` / `odata_pass` (неверные → 401).

### PORT 3032 — CRM REST (`--mode crm`)

- Сущности: `/api/v1/contacts`, `/api/v1/deals`, `/api/v1/activities`.
- Список: cursor-пагинация `?limit=&cursor=` →
  `{"data": [...], "page_info": {"total", "has_more", "next_cursor"}}`.
- CRUD: POST создаёт; `PATCH /api/v1/{entity}/{id}` обновляет (`updated_at`).
- Webhook-симуляция: `POST /api/v1/webhooks/test`
  `{"url", "secret", "token"?, "event_type", "payload"?, "tamper"?}` →
  сервер POST-ит на `url` тело `{"event_type","event_id","payload","timestamp"}`
  с заголовками `X-Signature = HMAC-SHA256(secret, body)` (hex),
  `X-Timestamp` (unix sec), `X-Nonce` (uuid) и
  `Authorization: Bearer {token}` (проброс для backend-auth).
  `tamper: true` → подпись вычисляется неверным секретом (негативный тест
  верификации на стороне MODULCONTROL).
- Auth: Bearer `sandbox-crm-token-2026` (неверный → 401).

### PORT 3033 — ERP REST (`--mode erp`)

- Сущности: `/api/v1/counterparties`, `/api/v1/nomenclature`,
  `/api/v1/purchase_orders`.
- CRUD: POST (создание, `version=1`); `PATCH|PUT /{entity}/{id}` c
  `expected_version` в теле — **несовпадение → 409 VERSION_CONFLICT**
  (эмуляция конкурентного изменения в ERP).
- Идемпотентный bulk: `POST /api/v1/sync/batch`
  `{"idempotency_key": "...", "operations": [{"op":"upsert","entity":"...",
  "match": {...}|null, "record": {...}}]}` → `{"batch_id", "idempotency_key",
  "applied", "results": [...]}`. Повтор с тем же `idempotency_key` возвращает
  **тот же сохранённый результат** с `idempotent_replay: true` — дубликаты
  исключены по построению (ключ + тело хранятся in-memory).
- Auth: Bearer `sandbox-erp-token-2026` (неверный → 401).

### Общее (все три инстанса)

- Состояние целиком in-memory (dicts), детерминированный seed-набор при первом
  обращении (3 контрагента 1С, 3 позиции номенклатуры, 1 документ поступления;
  2 контакта + 2 сделки CRM; 1 контрагент + 1 позиция ERP).
- `GET /healthz`, `GET /__state` (дамп состояния), `POST /__reset` (сброс),
  `POST /__config` `{"fail_next_requests": N}` — следующие N «боевых» запросов
  отвечают 500 (проверка retry/backoff коннектора; health/state/config не
  считаются).
- `?latency_ms=NNN` на любом маршруте — симуляция задержки (≤2000 мс).

## Isolation notes

Песочницы не хранят организационных данных: одна песочница = одно «внешнее
окружение»; разграничение организаций выполняется коннекторным слоем
MODULCONTROL (org-scoped конфиг/credentials интеграции и org-scoped запросы к
домену — см. `app/integrations/connector_contracts.py`). Sandbox-токены —
тестовые константы, не секреты.
