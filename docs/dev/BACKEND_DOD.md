# Backend Definition of Done (W14-3 Block B, R-05-079)

Дата: 2026-11-19. Фиксация DoD backend-фичи MODULCONTROL как артефакта.
Единый per-feature чек-лист в CI отсутствует — честно; список применяется
при ревью и закрывает расхождение реестра R-05-079.

## Базовый DoD (не-AI фича)

- [ ] Модель/схема данных (+ Alembic-миграция при новой схеме; CHECK/индексы —
      batch-recreate для SQLite по образцу 20261108_1200-h0c1d2e3f4a5)
- [ ] Endpoint: единый конверт `{data, meta}` / `{error}` (ТЗ 5.3-5.5); долгая
      операция → `202 {job_id, status: QUEUED}` (R-05-005)
- [ ] Права: `auth.require(...)`; org-scope в каждом запросе (чужой id → 404)
- [ ] Валидация входа: Pydantic-модель (или whitelist `write_fields` в generic CRUD)
- [ ] Аудит мутаций (`audit_service.audit`) + событие при необходимости
- [ ] Статус-машина: переходы только через `app/domain/workflows.py` (+ edge-permission)
- [ ] Ошибки: коды `app/core/errors.py` (401/403/404/409/422/500/503), никаких своих форматов
- [ ] OpenAPI: контракт генерируется из кода; контракт-тест дрейфа — B4 (w14_block_b_api)
- [ ] Тесты: изолированный прогон PASSED (`tests/run_isolated.py`), регрессия ключевых наборов
- [ ] Финансовый канон: выручка/затраты — только через `finance_canon` (авансы ≠ выручка)

## Дополнительный DoD для AI-фич

- [ ] Агент/runner зарегистрирован; prompt в Prompt Registry (версии, ARCHIVED-история)
- [ ] Structured output (output_schema агента) + evidence (source/confidence)
- [ ] Cost tracking (ai_runs: tokens/cost), degradation_mode при отказе модели
- [ ] Действия AI не мутируют напрямую: CREATE_DRAFT/RECOMMEND + подтверждение
      человеком отдельным правом (ТЗ 4.14)
- [ ] Evaluation: golden-кейсы/прогон (app/api/v1/evaluation.py)

## Repository Layer / слои (R-05-068)

- [ ] Бизнес-решения — в `app/domain/` и `app/services/`; доступ к данным —
      SQLAlchemy select в API/сервисах (см. docs/dev/REPOSITORY_LAYER.md —
      фактическое состояние: отдельного repository-слоя нет, конвертация не
      предпринималась, чтобы не ломать работающий код; интерполяция строк в SQL
      идентификаторами из внутренних констант — допустима, параметрами — данные)

## Известные осознанные отклонения (не баги)

- 201/204 не используются: создание/удаление отвечают 200 с конвертом (ТЗ 5.3
  сильнее REST-канона; зафиксировано в реестре R-05-005).
- `docs/api/openapi.yaml` как хранимый файл не ведётся — OpenAPI живой из кода.
- Frontend-типы API: `src/lib/api-types.generated.ts` (namespace ApiTypes),
  генерация — `scripts/generate-api-types.ts` (R-05-065).
