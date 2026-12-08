# BILLING_ARCHITECTURE — Organization/Plan/Usage/Limit (ТЗ ч.3 §72-73, R-03-072)

Код: `app/core/billing.py` (ядро), `app/api/v1/billing.py` (API),
`app/models/tenancy.py` (Organization.plan), UI `src/components/mc/billing.tsx`.
Тесты: `tests/pkt_grants.py`, `tests/p15_contract_freeze.py`.

## 1. Фактические сущности (VERIFIED)

| Сущность ТЗ | Реализация | Где |
|---|---|---|
| Organization | `organizations` (+is_demo — биллинг скрыт) | tenancy.py |
| Plan | `org.plan`: TRIAL / FREE / PRO_MONTHLY / PRO_YEARLY (+legacy PROFESSIONAL); тарифная сетка PRO 2990 ₽/мес, 23900 ₽/год | billing.py:PLAN_LABELS/цены |
| Subscription | `plan_ends_at` + `billing_cycle`; TRIAL — `trial_ends_at` (TRIAL_DAYS=5, предупреждение за 24ч: WARNING_HOURS) | tenancy.py + effective_plan() |
| Usage | `usage()` — месячные счётчики по ключам users/projects/leads/rfqs/quotes/clients/suppliers/documents | billing.py:245 |
| Limit | PLAN_LIMITS: FREE — users 2, custom_roles 1, projects 3, leads 25, rfqs 10, quotes 10, clients 5, suppliers 5, documents 25, ai_runs_month 30 + фичи False (integrations/api_keys/import_export/local_edition); платные — без ограничений | billing.py:PLAN_LIMITS |
| Enforce | `enforce_limit()` / `enforce_limit_by_org_id()` на создание сущностей → BusinessRuleBlocked при превышении; `billing_summary()` для UI; эффективный план по времени: истёкший TRIAL/PRO → FREE | billing.py:289-330 |
| AI Budget | AI-расход: дневной лимит org + политика `ai_budget_policy` (degrade_mock/BLOCK), per-agent/per-user месячные лимиты — `enforce_ai_budget`, `enforce_ai_usage_limits` | billing.py:124-200; tests/ai_budget_w14.py |

## 2. Честные статусы по ТЗ §72

- **Invoice — НЕ реализован** (этап 2): контура счетов/оплат/авансов в системе
  нет (таблиц invoices/payments нет — проверено аудитом W13); в реестре
  отмечено SUPERSEDED решением владельца (в тексте ТЗ не специфицирован);
- **платежи — вне системы** (по ТЗ): при появлении — внешний провайдер
  (интеграционный контур Block E), внутренний домен — только Plan/Usage/Limit;
- Invoice/Usage-экспорт для внешнего биллинга — будущая задача (данных достаточно:
  usage-счётчики + ai_runs.cost).

## 3. Права и org-границы

- биллинг-операции — права владельца организации (OWNER), лимиты считаются
  строго в org-scope; demo-организация — PRO_YEARLY без ограничений
  (`effective_plan`), биллинг-виджет скрыт;
- тарифный каталог admin: `GET /billing/plans` + админ-тарифы.

## Требование → Статус → Evidence

| Требование | Статус | Evidence |
|---|---|---|
| R-03-072 (Org/Plan/Subscription/Usage/Limit/Invoice) | PARTIAL | Org/Plan/подписка/Usage/Limit/enforce VERIFIED (billing.py:31-330); Invoice отсутствует (SUPERSEDED владельцем) — честно |
| R-11-039/040 (AI budget/priority) | VERIFIED | enforce_ai_budget + политики degrade/BLOCK; tests/ai_budget_w14.py |
