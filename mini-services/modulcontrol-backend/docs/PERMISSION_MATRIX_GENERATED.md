# PERMISSION MATRIX (GENERATED FROM CODE)

**Внимание:** файл генерируется `scripts/rbac_permission_matrix.py` из `app/core/permissions.py` (ALL_PERMISSIONS + SYSTEM_ROLES + has_permission). Ручные правки недопустимы: расхождение код > документ = код прав (PILOT_ROLE_MATRIX, прецедент). Регенерация: `python3 scripts/rbac_permission_matrix.py --write`.

Всего прав: **117** уникальных ключей.
D-6 baseline (2026-10-25): 109 (108 канонических + export.run от C-14); утверждено добавление execution.submit/execution.approve → фактическое число в этом коде: **117**.

## 1. Каталог прав по ресурсам

| Ресурс | Права |
|---|---|
| `admin` | `admin.users`, `admin.settings`, `admin.audit`, `admin.monitoring`, `admin.infrastructure`, `admin.ai`, `admin.local_edition` |
| `ai` | `ai.run`, `ai.approve_action` |
| `analytics` | `analytics.read` |
| `change` | `change.read`, `change.create`, `change.update`, `change.delete`, `change.approve` |
| `client` | `client.read`, `client.create`, `client.update`, `client.delete` |
| `closure` | `closure.override` |
| `contract` | `contract.read`, `contract.create`, `contract.update`, `contract.delete` |
| `document` | `document.read`, `document.upload`, `document.delete`, `document.verify` |
| `equipment` | `equipment.read`, `equipment.create`, `equipment.update`, `equipment.delete`, `equipment.approve_alternative` |
| `execution` | `execution.read`, `execution.create`, `execution.update`, `execution.delete`, `execution.submit`, `execution.approve` |
| `export` | `export.run` |
| `finance` | `finance.read`, `finance.create`, `finance.update`, `finance.delete` |
| `holding` | `holding.read`, `holding.manage` |
| `import` | `import.run` |
| `industries` | `industries.read`, `industries.manage` |
| `integration` | `integration.read`, `integration.create`, `integration.update`, `integration.delete`, `integration.manage` |
| `issue` | `issue.read`, `issue.create`, `issue.update`, `issue.resolve`, `issue.delete` |
| `knowledge` | `knowledge.read`, `knowledge.create` |
| `lead` | `lead.read`, `lead.create`, `lead.update`, `lead.delete` |
| `margin` | `margin.override` |
| `procurement` | `procurement.read`, `procurement.create`, `procurement.update`, `procurement.delete`, `procurement.approve`, `procurement.recalc` |
| `project` | `project.read`, `project.create`, `project.update`, `project.delete` |
| `quote` | `quote.read`, `quote.create`, `quote.update`, `quote.delete`, `quote.approve` |
| `requirement` | `requirement.read`, `requirement.update` |
| `rfq` | `rfq.read`, `rfq.create`, `rfq.update`, `rfq.delete`, `rfq.analyze` |
| `risk` | `risk.read`, `risk.create`, `risk.update`, `risk.delete` |
| `rules` | `rules.read`, `rules.manage` |
| `search` | `search.read` |
| `specification` | `specification.read`, `specification.create`, `specification.update`, `specification.delete` |
| `supplier` | `supplier.read`, `supplier.create`, `supplier.update`, `supplier.delete` |
| `supply` | `supply.read`, `supply.create`, `supply.update`, `supply.delete` |
| `warehouse` | `warehouse.read`, `warehouse.create`, `warehouse.update`, `warehouse.delete` |
| `webhook` | `webhook.manage`, `webhook.read`, `webhook.create`, `webhook.update`, `webhook.delete` |
| `workflow` | `workflow.manage` |

## 2. Матрица роль → права (SYSTEM_ROLES, wildcard развёрнут по has_permission)

| Роль | Прав (факт) | Права |
|---|---|---|
| `OWNER` | 117 | `admin.ai`, `admin.audit`, `admin.infrastructure`, `admin.local_edition`, `admin.monitoring`, `admin.settings`, `admin.users`, `ai.approve_action`, `ai.run`, `analytics.read`, `change.approve`, `change.create`, `change.delete`, `change.read`, `change.update`, `client.create`, `client.delete`, `client.read`, `client.update`, `closure.override`, `contract.create`, `contract.delete`, `contract.read`, `contract.update`, `document.delete`, `document.read`, `document.upload`, `document.verify`, `equipment.approve_alternative`, `equipment.create`, `equipment.delete`, `equipment.read`, `equipment.update`, `execution.approve`, `execution.create`, `execution.delete`, `execution.read`, `execution.submit`, `execution.update`, `export.run`, `finance.create`, `finance.delete`, `finance.read`, `finance.update`, `holding.manage`, `holding.read`, `import.run`, `industries.manage`, `industries.read`, `integration.create`, `integration.delete`, `integration.manage`, `integration.read`, `integration.update`, `issue.create`, `issue.delete`, `issue.read`, `issue.resolve`, `issue.update`, `knowledge.create`, `knowledge.read`, `lead.create`, `lead.delete`, `lead.read`, `lead.update`, `margin.override`, `procurement.approve`, `procurement.create`, `procurement.delete`, `procurement.read`, `procurement.recalc`, `procurement.update`, `project.create`, `project.delete`, `project.read`, `project.update`, `quote.approve`, `quote.create`, `quote.delete`, `quote.read`, `quote.update`, `requirement.read`, `requirement.update`, `rfq.analyze`, `rfq.create`, `rfq.delete`, `rfq.read`, `rfq.update`, `risk.create`, `risk.delete`, `risk.read`, `risk.update`, `rules.manage`, `rules.read`, `search.read`, `specification.create`, `specification.delete`, `specification.read`, `specification.update`, `supplier.create`, `supplier.delete`, `supplier.read`, `supplier.update`, `supply.create`, `supply.delete`, `supply.read`, `supply.update`, `warehouse.create`, `warehouse.delete`, `warehouse.read`, `warehouse.update`, `webhook.create`, `webhook.delete`, `webhook.manage`, `webhook.read`, `webhook.update`, `workflow.manage` |
| `ADMIN` | 117 | `admin.ai`, `admin.audit`, `admin.infrastructure`, `admin.local_edition`, `admin.monitoring`, `admin.settings`, `admin.users`, `ai.approve_action`, `ai.run`, `analytics.read`, `change.approve`, `change.create`, `change.delete`, `change.read`, `change.update`, `client.create`, `client.delete`, `client.read`, `client.update`, `closure.override`, `contract.create`, `contract.delete`, `contract.read`, `contract.update`, `document.delete`, `document.read`, `document.upload`, `document.verify`, `equipment.approve_alternative`, `equipment.create`, `equipment.delete`, `equipment.read`, `equipment.update`, `execution.approve`, `execution.create`, `execution.delete`, `execution.read`, `execution.submit`, `execution.update`, `export.run`, `finance.create`, `finance.delete`, `finance.read`, `finance.update`, `holding.manage`, `holding.read`, `import.run`, `industries.manage`, `industries.read`, `integration.create`, `integration.delete`, `integration.manage`, `integration.read`, `integration.update`, `issue.create`, `issue.delete`, `issue.read`, `issue.resolve`, `issue.update`, `knowledge.create`, `knowledge.read`, `lead.create`, `lead.delete`, `lead.read`, `lead.update`, `margin.override`, `procurement.approve`, `procurement.create`, `procurement.delete`, `procurement.read`, `procurement.recalc`, `procurement.update`, `project.create`, `project.delete`, `project.read`, `project.update`, `quote.approve`, `quote.create`, `quote.delete`, `quote.read`, `quote.update`, `requirement.read`, `requirement.update`, `rfq.analyze`, `rfq.create`, `rfq.delete`, `rfq.read`, `rfq.update`, `risk.create`, `risk.delete`, `risk.read`, `risk.update`, `rules.manage`, `rules.read`, `search.read`, `specification.create`, `specification.delete`, `specification.read`, `specification.update`, `supplier.create`, `supplier.delete`, `supplier.read`, `supplier.update`, `supply.create`, `supply.delete`, `supply.read`, `supply.update`, `warehouse.create`, `warehouse.delete`, `warehouse.read`, `warehouse.update`, `webhook.create`, `webhook.delete`, `webhook.manage`, `webhook.read`, `webhook.update`, `workflow.manage` |
| `COMMERCIAL_MANAGER` | 26 | `ai.run`, `analytics.read`, `client.create`, `client.read`, `client.update`, `document.read`, `document.upload`, `equipment.read`, `export.run`, `issue.read`, `lead.create`, `lead.delete`, `lead.read`, `lead.update`, `quote.approve`, `quote.create`, `quote.read`, `quote.update`, `requirement.read`, `requirement.update`, `rfq.analyze`, `rfq.create`, `rfq.delete`, `rfq.read`, `rfq.update`, `search.read` |
| `SALES_MANAGER` | 21 | `ai.run`, `analytics.read`, `client.create`, `client.read`, `client.update`, `document.read`, `document.upload`, `equipment.read`, `lead.create`, `lead.delete`, `lead.read`, `lead.update`, `quote.create`, `quote.read`, `quote.update`, `rfq.analyze`, `rfq.create`, `rfq.delete`, `rfq.read`, `rfq.update`, `search.read` |
| `TECHNICAL_SPECIALIST` | 16 | `ai.run`, `document.read`, `document.upload`, `equipment.create`, `equipment.read`, `equipment.update`, `issue.read`, `knowledge.create`, `knowledge.read`, `requirement.read`, `requirement.update`, `rfq.read`, `search.read`, `specification.create`, `specification.read`, `specification.update` |
| `PROJECT_MANAGER` | 35 | `ai.run`, `analytics.read`, `change.create`, `change.read`, `change.update`, `closure.override`, `contract.read`, `document.read`, `document.upload`, `equipment.read`, `execution.create`, `execution.read`, `execution.update`, `export.run`, `finance.read`, `issue.create`, `issue.read`, `issue.update`, `procurement.create`, `procurement.read`, `procurement.recalc`, `project.create`, `project.read`, `project.update`, `quote.read`, `rfq.read`, `risk.create`, `risk.read`, `risk.update`, `search.read`, `specification.create`, `specification.read`, `specification.update`, `supply.create`, `supply.read` |
| `PROCUREMENT_MANAGER` | 22 | `ai.run`, `analytics.read`, `document.read`, `document.upload`, `equipment.read`, `export.run`, `import.run`, `issue.read`, `procurement.approve`, `procurement.create`, `procurement.delete`, `procurement.read`, `procurement.recalc`, `procurement.update`, `project.read`, `search.read`, `supplier.create`, `supplier.read`, `supplier.update`, `supply.create`, `supply.read`, `warehouse.read` |
| `WAREHOUSE_MANAGER` | 12 | `document.read`, `document.upload`, `equipment.read`, `issue.read`, `project.read`, `search.read`, `supply.create`, `supply.read`, `supply.update`, `warehouse.create`, `warehouse.read`, `warehouse.update` |
| `FINANCIAL_MANAGER` | 13 | `analytics.read`, `contract.read`, `document.read`, `export.run`, `finance.create`, `finance.read`, `finance.update`, `issue.read`, `margin.override`, `procurement.read`, `project.read`, `quote.read`, `search.read` |
| `ENGINEER` | 12 | `document.read`, `document.upload`, `equipment.read`, `execution.create`, `execution.read`, `execution.update`, `issue.read`, `knowledge.read`, `project.read`, `risk.read`, `search.read`, `specification.read` |
| `INSTALLATION_MANAGER` | 11 | `document.read`, `document.upload`, `equipment.read`, `execution.create`, `execution.read`, `execution.update`, `issue.create`, `issue.read`, `project.read`, `search.read`, `supply.read` |
| `VIEWER` | 26 | `admin.audit`, `ai.run`, `analytics.read`, `change.read`, `client.read`, `contract.read`, `document.read`, `equipment.read`, `execution.read`, `finance.read`, `integration.read`, `issue.read`, `knowledge.read`, `lead.read`, `procurement.read`, `project.read`, `quote.read`, `requirement.read`, `rfq.read`, `risk.read`, `rules.read`, `search.read`, `specification.read`, `supplier.read`, `supply.read`, `warehouse.read` |
| `AUDITOR` | 14 | `admin.audit`, `analytics.read`, `contract.read`, `document.read`, `equipment.read`, `execution.read`, `finance.read`, `issue.read`, `procurement.read`, `project.read`, `risk.read`, `search.read`, `specification.read`, `supply.read` |

## 3. Инварианты D-6

- `export.run` присутствует: **да**
- `execution.submit` и `execution.approve` раздельные ключи: **да**
- wildcard `execution.*` не принадлежит ни одной роли: **да**
- исполнение: `execution.approve`, `execution.create`, `execution.delete`, `execution.read`, `execution.submit`, `execution.update`

## 4. История чисел (сохранение истории, без переписывания)

- Контракт пилота: «114 прав» (устарело дважды; документировано в PILOT_ROLE_MATRIX/PILOT_PRODUCT_CONTRACT с примечанием).
- 24.10.2026 (C-14): 109 прав (108 канонических + export.run) — подтверждено как D-6 baseline.
- 25.10.2026 (D-6): + execution.submit, + execution.approve → число по факту кода.
