# SCALABILITY — отраслевая нейтральность ядра и путь роста (R-01-043, R-03-068)

## 1. Ядро без отраслевой зашивки (R-01-043, ТЗ §29)

Ядро отраслево-нейтрально: доменные сущности (проект/КП/договор/спецификация/
закупка/поставка/работы) и правила не содержат отраслевой семантики; пилот —
АСУ ТП («Северный завод») — данные, не код.

Где отраслевая конфигурация есть (перечень фактических точек):
- `BusinessRule` — per-org правила условия/действия (ACTIVE/DRY_RUN/PAUSED/ARCHIVED,
  versioning) — `app/models/system.py`, `app/api/v1/admin.py`;
- `WorkflowDefinition` — per-org JSON-определения (таблица `workflows`);
- Feature flags — per-org флаги (`app/models/system.py`);
- классификаторы: equipment_categories, manufacturers, документные типы
  (DOCUMENT_CLASSIFIER), custom_field_definitions — настраиваемые справочники;
- Client.industry — только атрибут клиента (`app/models/commercial.py:30`).

Где Industry-конфигурация ОТСУТСТВУЕТ (честно):
- единого механизма «Industry → Rules → Document Types → Equipment Types →
  Workflows → Validation Rules» (пакетная загрузка профиля отрасли) НЕ
  реализовано; настройка per-org — ручная по каждому уровню отдельно;
- применение per-org `WorkflowDefinition` рантайм-движком переходов не
  подключено (`docs/dev/WORKFLOW_CUSTOMIZATION.md`).

## 2. Топология (R-03-068, ТЗ §68) — фактическая

| ТЗ | Факт | Статус |
|---|---|---|
| 1 Frontend | Next.js :3000 (один инстанс) | VERIFIED |
| 1 Backend | uvicorn FastAPI :3010 | VERIFIED |
| 1 Worker | in-process или `python -m app.workers.runner` (flock-гард один на data-директорию, heartbeat в system_status) | VERIFIED |
| 1 PostgreSQL | SQLite (aiosqlite) — ADR-001 | PARTIAL |
| 1 Redis | нет: очередь — таблица jobs/outbox | PARTIAL (внешний блокер R-09-002) |
| 1 Object Storage | local storage + S3-интерфейс — ADR-005 | PARTIAL |

## 3. Путь роста (план, по ТЗ §68-69)

1. **Worker-реплики** — уже поддержанная граница: отдельный процесс + flock;
   следующий шаг — очередь задач с атомарной выдачей (SKIP LOCKED на PG),
   разделение очередей по приоритетам уже есть (high/default/low,
   `runner.py:QUEUES_BY_PRIORITY`).
2. **Dedicated AI workers** — вынос AI-задач в отдельные воркеры (ТЗ §69):
   задачи помечены task_type AI_ANALYSIS; нужна маршрутизация по типу.
3. **Backend replicas** — после live-PG: stateless API (org-контекст из JWT,
   session store в БД), SSE через sticky/паблишер.
4. **Read replicas / Search cluster** — FTS на PG → OpenSearch при росте
   (поиск сейчас — SQL LIKE + FTS SQLite, `app/services/search_service.py`).
5. **Выделенные очереди** (jobs/outbox → Redis Streams/Kafka) — за интерфейс
   emit_event (ADR-006); шина не проникает в домен.

## Требование → Статус → Evidence

| Требование | Статус | Evidence |
|---|---|---|
| R-01-043 (ядро без отрасли, Industry-пакеты) | PARTIAL | конфигурируемые уровни VERIFIED; единый Industry-механизм отсутствует |
| R-03-068 (топология 1×всё, рост) | PARTIAL | 1×FE/1×BE/1×Worker VERIFIED; PG/Redis/S3 заменены SQLite/jobs/local; реплики — план |
