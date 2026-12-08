# Repository Layer (ТЗ 5.68, 9.116; R-05-068 + R-09-108)

> Примечание W15-G: файла `docs/dev/REPOSITORY_LAYER.md` в репозитории не было
> (в задании помечен «существует» — расхождение зафиксировано честно, аналог
> прецедента W15-F/SECURITY_POSTURE.md). Файл создан этим блоком.

## Назначение

Repository — единственное место, где живёт доступ к данным модели:

```text
database access
queries
transactions
```

Он НЕ принимает решений («можно ли согласовать quote», «допустим ли переход
статуса», «какой код ошибки вернуть клиенту») — это задача service/domain layer
и API-эндпоинта (ТЗ 5.68–5.69). AI и API используют service layer, сервисы —
репозитории (ТЗ 9.116).

## Контракт BaseRepository (app/repositories/base.py)

| Правило | Содержание | Проверка |
|---|---|---|
| Org-scope обязателен | `organization_id` — обязательный аргумент конструктора; пустое значение → `ValueError` (fail-closed). Все SELECT неявно фильтруются по организации; чужой id → `None`/пустой список (существование чужих объектов не раскрывается, ТЗ 13.50) | `tests/w15_block_process.py` (P0) |
| Граница транзакции | Репозиторий выполняет только `flush()`; COMMIT/ROLLBACK — на уровне сервиса/эндпоинта. `IntegrityError` всплывает к вызывающему и отображается в доменную ошибку (409) там же | докстринг `base.py`; тест P0 (rollback после `add` без commit → строка отсутствует) |
| Никаких решений | Валидации домена, права, статусы, коды ошибок — не в репозитории | ревью (чеклист DEV_PROHIBITIONS_W15) |
| Модель с org-колонкой | Модель без `organization_id` не может быть обёрнута репозиторием | `ValueError` в конструкторе |

API репозитория: `get / list / count / exists / add / create / update / delete`.

## Reference-реализации W15

| Репозиторий | Модель | Файлы |
|---|---|---|
| `InvoiceRepository` | `app/models/invoicing.py::Invoice` | `app/repositories/invoices.py`; потребитель `app/api/v1/invoices.py` |
| `SavedViewRepository` | `app/models/collaboration.py::SavedView` | `app/repositories/saved_views.py`; потребитель `app/api/v1/saved_views.py` |

`app/api/v1/invoices.py` и `app/api/v1/saved_views.py` переведены на репозитории
в W15-G БЕЗ изменения поведения: наборы `tests/w15_block_data.py` (D5 Invoice —
жизненный цикл/уникальность/изоляция; D7 saved-views visibility/права) остаются
зелёными (прогон W15-G: artifacts/20261109-220550Z-isolated, ALL PASS).

## Adoption Status (W15)

- **Базовый слой**: `BaseRepository` — org-scope принудителен, commit вне слоя — Готово.
- **Reference (2)**: `InvoiceRepository`, `SavedViewRepository` + перевод двух
  эндпоинт-файлов — Готово.
- **Инкрементальный план** (следующие волны, по одной модели за блок, с прогоном
  смежных наборов): `DocumentRepository` (ACL-ворота F сохраняются выше слоем),
  `ClientRepository`, `ProjectRepository`, `RfqRepository`, `EquipmentRepository`
  (пример ТЗ 9.116), затем домены finance/delivery. Каждое расширение =
  новый файл `app/repositories/<entity>.py` + перевод конкретного API-файла +
  регресс-прогон его тестов.

## Запрет параллельных реализаций

Запрещается:

- писать новые SELECT/запросы к обёрнутым моделям МИНУЯ репозиторий в новых
  файлах API/сервисов;
- создавать второй базовый слой (datasource/DAO/“store”) с дублирующей
  семантикой — единая точка доступа `app/repositories/base.py`;
- возвращать commit внутрь репозитория (нарушение границы транзакции);
- обходить org-scope (ручные `organization_id ==` выборки мимо `_org_scoped()`).

Контроль: ревью (чеклист `docs/dev/DEV_PROHIBITIONS_W15.md`), тест P0
(`w15_block_process.py`) фиксирует контракт базового слоя.
