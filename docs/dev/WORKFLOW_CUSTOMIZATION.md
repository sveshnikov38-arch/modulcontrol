# WORKFLOW_CUSTOMIZATION — настраиваемость процессов (ТЗ ч.1 §16, R-01-026)

## 1. Фактическая конфигурируемость (VERIFIED)

| Уровень | Механизм | Где | Статус |
|---|---|---|---|
| Статус-машины | 17 машин централизованы в коде: `WORKFLOW_DEFINITIONS` (initial/transitions/terminal + permission на ребре) | `app/domain/workflows.py:11-326` | VERIFIED |
| Edge-permissions | каждый переход может нести право (`transition_requirements`); исполнение — `lifecycle_service.assert_transition` + endpoint-only операции | workflows.py:333-360; lifecycle_service.py:122-173 | VERIFIED |
| Endpoint-only ограничения | DELIVERY/WORK_PACKAGE/ACT/AS_BUILT — статус меняется только бизнес-эндпоинтами (409 WORKFLOW_TRANSITION_REQUIRED при generic PATCH) | lifecycle_service.py:84-121 | VERIFIED |
| Правила (rules engine) | BusinessRule per-org: condition/action/priority/scope/project, статусная машина правила (ACTIVE/PAUSED/ARCHIVED/DRAFT/DRY_RUN — управляемые переходы `/rules/{id}/status`), версионирование контента (version_number++ при PATCH content-полей), simulate/test, 12 действий (create_issue/approval/task/risk, escalate, notification, block, trigger_ai_analysis, change_status, assign_user, request_clarification, recalculate), DRY_RUN, дедуп-ключи, DLQ-ручки | admin.py (rules CRUD/status/simulate/test), services/rule_engine.py, events/rule_runner.py | VERIFIED (Block A) |
| Workflow-версионирование (правил) | version_number у BusinessRule + аудит STATUS_CHANGE/UPDATE | admin.py patch_rule | VERIFIED |
| WorkflowDefinition (per-org) | таблица `workflows` (org+entity_type+name UNIQUE, JSON definition: initial/states/transitions/condition/approvals, status ACTIVE, version_number) — модель есть, seed-bootstrap пишет дефолты | models/system.py:13-21 | PARTIAL |
| Системные правила | is_system — неизменяемые (409 SYSTEM_RULE_IMMUTABLE) — GUARD-правила меняются только кодом | admin.py:266-316 | VERIFIED |

## 2. Честные границы (что НЕ настроить без кода)

1. **Рантайм-движок переходов читает только статический WORKFLOW_DEFINITIONS**:
   per-org `WorkflowDefinition` из БД движком `assert_transition` не
   консультируется; GET /admin/workflows отдаёт статический словарь машин.
   Настраиваемость процессов сегодня = правка кода машин + per-org правила
   поверх (rules engine). Подключение DB-определений к движку — доработка
   (таблица и JSON-формат уже существуют);
2. права переходов фиксированы в машинах (edge-permissions) — новое право =
   каталог permissions.py;
3. условия переходов (condition) в машинах не вычисляются (пустые dict) —
   условия живут в rules engine, а не в статус-машинах.

## 3. Рекомендуемый путь (если владельцем утверждено)

1. `assert_transition(entity_type, org)`: переопределение машины из
   `workflows` (ACTIVE, старшая version) с fallback на статическую;
2. валидатор JSON-определения (initial/терминальность/ссылки прав);
3. UI-редактор в admin + прогон регрессии S4 (машины не должны сломаться).

## Требование → Статус → Evidence

| Требование | Статус | Evidence |
|---|---|---|
| R-01-026 (настраиваемые workflow) | PARTIAL | rules engine (12 действий, версии, DRY_RUN) + edge-permissions VERIFIED; per-org WorkflowDefinition к движку НЕ подключён; GET /admin/workflows статичен |
| R-10-004/008/010 (rules lifecycle/actions) | DONE/PARTIAL | Block A: lifecycle+actions, versioning; tests/w14_block_a_rules.py |
