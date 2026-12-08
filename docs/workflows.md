# workflows.md — статус-машины сущностей (ТЗ ч.3 §54, Part 10; R-03-054)

Единственный источник — `app/domain/workflows.py:WORKFLOW_DEFINITIONS` (17 машин);
исполнение — `app/services/lifecycle_service.py` (PATCH-статусы без машины → 409).
Формат: `from → to {permission}`; переход только через `assert_transition` или
endpoint-only операцию.

## LEAD (воронка)
NEW→QUALIFICATION|IN_PROGRESS|ARCHIVED; QUALIFICATION→IN_PROGRESS|LOST|ARCHIVED;
IN_PROGRESS→QUOTATION|LOST|ARCHIVED; QUOTATION→NEGOTIATION|LOST|ARCHIVED;
NEGOTIATION→WON|LOST|ARCHIVED; ARCHIVED→NEW (возврат). Терминальные: WON, LOST.

## RFQ
NEW→QUALIFICATION|IN_PROGRESS; QUALIFICATION→IN_PROGRESS|LOST|ARCHIVED;
IN_PROGRESS→CLARIFICATION|QUOTATION; CLARIFICATION→IN_PROGRESS|QUOTATION;
QUOTATION→NEGOTIATION|LOST|ARCHIVED; NEGOTIATION→WON(quote.approve)|LOST|QUOTATION;
ARCHIVED→NEW. Терминальные: WON, LOST.

## QUOTE (КП)
DRAFT→CALCULATED|APPROVAL_REQUIRED|CANCELLED; CALCULATED→MARGIN_CHECK|DRAFT;
MARGIN_CHECK→APPROVAL_REQUIRED|APPROVED(quote.approve)|DRAFT;
APPROVAL_REQUIRED→APPROVED(quote.approve)|DRAFT|REJECTED; APPROVED→SENT|DRAFT;
SENT→NEGOTIATION|WON(quote.approve)|LOST(quote.approve);
NEGOTIATION→WON/LOST(quote.approve)|SENT. Версии КП — отдельный контур
(quote_versions, e2e_p1_5). Терминальные: WON/LOST/CANCELLED/REJECTED.

## CONTRACT
DRAFT→INTERNAL_REVIEW→LEGAL_REVIEW→APPROVAL→SIGNED(contract.update)→ACTIVE→
COMPLETED(contract.update)|CANCELLED. Терминальные: COMPLETED, CANCELLED.
Версии договора — contract_versions/clauses/deviations (AI-сверка CONTRACT_AUDITOR).

## SPECIFICATION — честно: статус-машины в WORKFLOW_DEFINITIONS НЕТ.
Версионирование: specification_versions (v1,v2…; статус DRAFT по умолчанию,
approved_by/approved_at; diff-контур SPECIFICATION_COMPARISON + ручное
approve: `POST /specification-versions/{version_id}/approve` → событие
`SPECIFICATION_APPROVED`, `app/api/v1/projects.py:601`). Позиции —
items+parameters; изменения — событие SPECIFICATION_CHANGED.
Формализация машины — бэклог.

## PROCUREMENT_REQUEST (PR)
DRAFT→IN_REVIEW→APPROVED(procurement.approve)|DRAFT; APPROVED→ORDERED|CANCELLED;
ORDERED→CLOSED. APPROVED→ORDERED исполняется ТОЛЬКО бизнес-операцией
`POST place-order` (P1.5-1 контракт заморожен): PO создаётся сразу SENT как
производное следствие согласованной заявки; согласование закупки — один раз
на уровне PR. Терминальные: CLOSED, CANCELLED.

## PURCHASE_ORDER (PO)
DRAFT→REVIEW→APPROVAL→SENT(procurement.approve)|DRAFT; SENT→CONFIRMED|CANCELLED;
CONFIRMED→PARTIALLY_RECEIVED|RECEIVED; PARTIALLY_RECEIVED→RECEIVED|сам;
RECEIVED→CLOSED. Синхронизация статуса PO — по приёмкам delivery (supply).
Терминальные: CLOSED, CANCELLED.

## DELIVERY (поставка)
EXPECTED→IN_TRANSIT→RECEIVED(supply.update)→INSPECTION→
ACCEPTED|PARTIALLY_ACCEPTED|REJECTED(supply.update). Статус — endpoint-only:
меняется ТОЛЬКО `POST /deliveries/{id}/receive|transition` (приёмка регистрирует
позиции, обновляет полученное по заказу, синхронизирует PO, запускает аудит);
generic PATCH статуса → 409 WORKFLOW_TRANSITION_REQUIRED.
Недопоставки — SHORTAGE (OPEN→CANCELLED|RESOLVED_ADMIN; auto-lifecycle
PARTIALLY_CLOSED/CLOSED вне машины, manual статусы защищены).

## Execution (исполнение): WORK_PACKAGE / ACT / AS_BUILT / TASK / ISSUE / RISK
- WORK_PACKAGE: PLANNED→READY|CANCELLED(execution.update); READY→IN_PROGRESS;
  IN_PROGRESS→BLOCKED|COMPLETED; BLOCKED→IN_PROGRESS|CANCELLED;
  COMPLETED→ACCEPTED(**execution.approve**). Endpoint-only: только
  `POST /work-packages/{id}/transition` (ворота Execution Readiness).
- ACT (закрывающий документ): DRAFT→SUBMITTED(**execution.submit**);
  SUBMITTED→APPROVED|REJECTED(**execution.approve**, amount>0, server-side
  approved_by; ворота D-1: as-built CHECKED/APPROVED + WP ACCEPTED);
  APPROVED→REJECTED (аннулирование, снятие выручки P1.5); REJECTED→DRAFT
  (execution.update). Право суммы: коррекция — только новая версия
  `POST /acts/{id}/correct` (approve+причина), PATCH суммы на APPROVED → 409
  ACT_AMOUNT_FROZEN. Endpoint-only.
- AS_BUILT: RECEIVED→CHECKED|CONFLICT (сверка с Project Truth,
  `POST /as-built/{id}/check`); CHECKED→APPROVED(**execution.approve**,
  `POST /as-built/{id}/transition`)|CONFLICT; CONFLICT→CHECKED. Endpoint-only.
- TASK: NEW→IN_PROGRESS→DONE|CANCELLED (OVERDUE ставит планировщик мимо API).
- ISSUE: NEW/UNDER_REVIEW/CONFIRMED/IN_PROGRESS→ACCEPTED_RISK|CLOSED
  (issue.resolve, через resolve-эндпоинт); CONFIRMED→IN_PROGRESS;
  IN_PROGRESS→RESOLVED(issue.resolve); RESOLVED/REJECTED→CLOSED; CLOSED также
  из открытых как merge дубля. Терминальные: CLOSED, ACCEPTED_RISK.
- RISK: DETECTED→ASSESSED→MITIGATION_PLANNED→MONITORED→CLOSED(risk.update).

## Closure (закрытие проекта)
- PROJECT: PLANNING→ACTIVE(project.update); ACTIVE→ON_HOLD|COMPLETED(project.update);
  ON_HOLD→ACTIVE|CANCELLED. COMPLETED достижим через закрытие:
  ворота closure (handover_checks READY/READY_WITH_WARNINGS, отсутствие
  открытых недопоставок/критичных issues/change-запросов — closure_service),
  override — closure_override_records (право closure.override, аудит);
  финансовый результат закрытия — closure financial result (W13-7 t15).

## Общие свойства
- каждое ребро может нести `permission` (edge-permissions, D-6/Z-1);
- endpoint-only переходы (DELIVERY/WORK_PACKAGE/ACT/AS_BUILT) — 409 при generic PATCH;
- 422 WORKFLOW_ERROR для нелегального перехода (конверт ошибки);
- каждая машина имеет initial и терминальные статусы; мёртвых состояний нет (S4).

## Требование → Статус → Evidence

| Требование | Статус | Evidence |
|---|---|---|
| R-03-054 (workflows.md) | DONE | этот файл (сводка WORKFLOW_DEFINITIONS) |
| статус-машины 17 сущностей | VERIFIED | app/domain/workflows.py:11-326 |
| edge-permissions | VERIFIED | transition_requirements + D-6 (execution.submit/approve) |
| endpoint-only | VERIFIED | lifecycle_service.py:84-121 + P0-8 тесты |
| SPECIFICATION машина | PARTIAL | версионирование без формальной машины — бэклог |
