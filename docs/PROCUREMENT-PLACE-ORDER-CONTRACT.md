# CONTRACT: PROCUREMENT place-order → PO SENT (P0-8 FINAL, P1.5-1 FROZEN)

Статус: **FROZEN** (P1.5) · Зафиксировано: POST-P1 · Код: `app/api/v1/procurement.py::place_order`, `app/domain/workflows.py`

## Каноническая семантика

> **`PO SENT` при `place-order` является разрешённым производным результатом
> утверждённой Procurement Request (derived result of an approved PR).**

Закупочное согласование выполняется **один раз** — на уровне заявки,
правом `procurement.approve`. Для заказов, производных от заявки, отдельный
PO-путь `DRAFT → REVIEW → APPROVAL → SENT` **не дублируется**: PO создаётся
сразу со статусом `SENT`. Это не bypass — это официальный бизнес-путь,
зафиксированный в workflow-метаданных, аудите и регрессии.

## Контракт

### 1. Workflow definition (единственный источник)

`WORKFLOW_DEFINITIONS["PROCUREMENT_REQUEST"]` (app/domain/workflows.py):

| from | to | permission | примечание |
|------|----|-----------|------------|
| DRAFT | IN_REVIEW | — | |
| IN_REVIEW | APPROVED | **procurement.approve** | единственная точка закупочного согласования |
| IN_REVIEW | DRAFT | — | возврат на доработку |
| APPROVED | ORDERED | — (исполняется ТОЛЬКО `POST place-order`) | derived: PO SENT |
| APPROVED | CANCELLED | — | |
| ORDERED | CLOSED | — | |

Мета-аннотация (entity-level `note`): «APPROVED→ORDERED via place-order;
PO SENT = derived result of approved PR (single approval at PR level,
permission procurement.approve)».

`PURCHASE_ORDER` машина сохранена без изменений для заказов, НЕ производных
от заявки: `APPROVAL → SENT` требует `procurement.approve`.

### 2. Preconditions place-order

1. PR в статусе **APPROVED** (`assert_transition("PROCUREMENT_REQUEST", pr.status, "ORDERED")`);
   DRAFT/IN_REVIEW → `422 WORKFLOW_ERROR`; ORDERED/CLOSED/CANCELLED → `422 VALIDATION_ERROR`.
2. Право `procurement.create` у исполнителя (`403 FORBIDDEN` иначе).
   Право на само одобрение (`procurement.approve`) уже израсходовано на шаге
   `IN_REVIEW → APPROVED` — место единственного согласования по контракту.
3. Есть открытые позиции заявки (иначе `422`); поставщик существует в организации
   (иначе `404`).

### 3. Result (атомарно, одна транзакция)

- создан `PurchaseOrder` со статусом **SENT** (номер авто, total по позициям,
  `procurement_request_id` = ссылка на источник);
- позиции заявки скопированы в позиции заказа; позиции → ORDERED (+supplier);
- PR → **ORDERED**;
- **COMMITTED Cost** создан/обновлён (P1-4: `upsert_po_committed_cost`,
  идемпотентно по `source_type=PURCHASE_ORDER + source_id`);
- событие `PURCHASE_ORDER_CREATED` (payload: `from_request`, `pr_status=APPROVED`);
- **аудит PO**: `CREATE`, `new_value = {number, from_request, pr_status: "APPROVED",
  derived_from_request: true, workflow: "PROCUREMENT_REQUEST APPROVED→ORDERED (place-order); PO SENT по согласованной заявке (procurement.approve)"}`;
- **аудит PR** (parity, P1.5-1): `TRANSITION`, `{status: APPROVED} → {status: ORDERED,
  via: place-order, po_id, po_number}` — производный переход виден с обеих сторон.

### 4. Idempotency / закрытые bypass-пути

| Попытка | Результат |
|---------|-----------|
| повторный place-order по ORDERED-заявке | `422` «Заказ по заявке … уже размещён» |
| place-order из DRAFT / IN_REVIEW | `422 WORKFLOW_ERROR` |
| PATCH PR `DRAFT→APPROVED/ORDERED` (мимо согласования) | `422 WORKFLOW_ERROR` (enforce_patch_status) |
| PATCH PR `IN_REVIEW→APPROVED` без `procurement.approve` | `403 FORBIDDEN` |
| POST create PR/PO с финальным статусом | `422` (create-guard: только initial) |
| PO `APPROVAL→SENT` без `procurement.approve` | `403 FORBIDDEN` |

### 5. Source approval (источник одобрения)

- Статус APPROVED — единственный источник права на заказ; проставлен только
  переходом, требующим `procurement.approve`.
- Кто/когда одобрил — фиксируется в AuditLog (`UPDATE` по procurement-requests,
  actor + timestamp) и в `QuoteVersion`-стиле истории статусов; отдельные колонки
  `approved_by/approved_at` на PR не введены (осознанно: единственный источник —
  аудит, дублирование не создаётся).

### 6. Regression (зафиксировано)

- smoke scenario 10 (procurement): 51/51 — включая все bypass-строки таблицы §4;
- P1.5 regression `tests/p15_contract_freeze.py`: легальный путь, структурные
  маркеры аудита (derived_from_request / PR TRANSITION), bypass 422/403;
- P0-8 полный статус после P1-2 + P1.5-1: **VERIFIED** (контракт заморожен).

## Инвариант

> Если закупка требует approval — SENT/ORDERED невозможны без него.
> Нарушение инварианта = дефект; легальные пути описаны только здесь и в
> `WORKFLOW_DEFINITIONS`.
