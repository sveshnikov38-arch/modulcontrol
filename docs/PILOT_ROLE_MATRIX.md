# PILOT ROLE MATRIX (P1.6-6)

**Источник истины:** код `mini-services/modulcontrol-backend/app/core/permissions.py` — `SYSTEM_ROLES` + `ALL_PERMISSIONS`.
**Сгенерировано по коду:** 2026-10-07. Инструмент проверки — сопоставление этой матрицы со списком `SYSTEM_ROLES` в `permissions.py` (расхождение код > документ = код прав).

> **Актуализация числа прав (2026-10-25, D-6; история сохраняется, задняя перепись не производится):**
> в документе исторически указано «114 прав» (состояние на 2026-10-07). Факт по коду: на
> 24.10.2026 (C-14) — **109** (108 канонических + `export.run`); решением владельца D-6 от
> 25.10.2026 добавлены раздельные `execution.submit` / `execution.approve` — фактическое
> число прав считается **по коду** (`ALL_PERMISSIONS`), живая матрица генерируется из кода:
> `docs/PERMISSION_MATRIX_GENERATED.md` (скрипт `scripts/rbac_permission_matrix.py`, режим
> `--verify` для регрессии). Остальное содержание матрицы ниже — историческое (P1.6-6);
> назначение новых ключей исполнения ролям — default-deny до отдельного решения владельца
> (см. `docs/decisions/W5_OWNER_DECISIONS_2026-10-25.md`).

---

## 1. Главная матрица (контур «EXECUTION»)

Роли пилота в штатном операционном контуре: OWNER, ADMIN, COMMERCIAL_MANAGER, SALES_MANAGER, PROJECT_MANAGER, PROCUREMENT_MANAGER, WAREHOUSE_MANAGER, FINANCIAL_MANAGER, ENGINEER, INSTALLATION_MANAGER.

Обозначения контуров: **Кли/Лид/RFQ** — клиенты, лиды, RFQ+требования; **КП** — коммерческие предложения; **Дог** — договоры; **Прj** — проекты; **Спец** — спецификации; **CR** — change request; **Зак** — закупки (PR/PO); **Пост** — поставки; **Склад** — склад; **Фин** — финансы; **Исп** — исполнение (монтаж, пакеты работ); **Пробл/Риск** — issues/risks; **Док** — документы; **Кат** — каталог оборудования; **Адм/Аудит** — admin.*, audit, integrations, webhooks, rules, workflow.

| Role | Can view | Can create | Can edit | Can approve | Can override | Escalates to |
|---|---|---|---|---|---|---|
| **OWNER** | Всё (все 114 прав) | Всё | Всё | `quote.approve`, `procurement.approve`, `change.approve`, `equipment.approve_alternative` | `margin.override`, `closure.override` | — (конечная инстанция; системные эскалации приходят сюда по умолчанию) |
| **ADMIN** | Всё (все 114 прав) | Всё | Всё | `quote.approve`, `procurement.approve`, `change.approve`, `equipment.approve_alternative` | `margin.override`, `closure.override` | OWNER (спорные решения); фактически OWNER≈ADMIN |
| **COMMERCIAL_MANAGER** | Кли/Лид/RFQ, КП, Клиенты, Док, Кат, аналитика, поиск, проблемы, AI | Лиды, RFQ, КП, клиенты, документы | Лиды, RFQ, требования, КП, клиенты; delete: лид/RFQ/КП | **`quote.approve`** | — (нет `margin.override`) | КП ниже маржа-порога → **FINANCIAL_MANAGER** (`margin.override`); договор → **ADMIN/OWNER** (`contract.create`); закупки/спецификации → PM / PROCUREMENT |
| **SALES_MANAGER** | Кли/Лид/RFQ, КП, клиенты, Док, Кат, аналитика, поиск, AI | Лиды, RFQ, КП, клиенты | Лиды, RFQ, КП, клиенты; delete: лид/RFQ | — (нет `quote.approve`) | — | Approve КП → **COMMERCIAL_MANAGER**; маржа ниже порога → **FINANCIAL_MANAGER**; договор → **ADMIN/OWNER** |
| **PROJECT_MANAGER** | Прj, Спец, CR, Зак, Пост, Исп, Пробл/Риск, Док, Дог*(read), RFQ*(read), КП*(read), Фин*(read), Кат, аналитика, задачи (`task.*`) | Проекты, спецификации, CR, закупки (PR), поставки, объекты исполнения, проблемы, риски | Проекты, спецификации, CR, исполнение, проблемы, риски, все задачи проекта; delete: — | — (нет `change.approve`, нет `procurement.approve`) | **`closure.override`** (закрытие проекта с блокерами, причина по каждому) | Approve CR → **ADMIN/OWNER** (`change.approve`); approve закупки → **PROCUREMENT_MANAGER**; договор → **ADMIN/OWNER**; маржа → FINANCIAL_MANAGER |
| **PROCUREMENT_MANAGER** | Зак, поставщики, Пост, Склад*(read), Док, Кат, Прj*(read), проблемы, аналитика | Закупки (PR), поставщики, поставки | Закупки, поставщики; delete: закупка/поставщик | **`procurement.approve`** (gate place-order: PO только из APPROVED) | — | Изменения контракта → **ADMIN/OWNER** (`change.approve`); закрытие проекта → PM (`closure.override`); перерасход бюджета → **FINANCIAL_MANAGER**; склад-операции → WAREHOUSE_MANAGER |
| **WAREHOUSE_MANAGER** | Пост, Склад, Док, Кат, Прj*(read), поиск, проблемы | Поставки (`supply.create`), склады | Приёмка поставок (`supply.update`), склад | — | — | Создание/approve закупок → **PROCUREMENT_MANAGER**; финансы поставки → FINANCIAL_MANAGER |
| **FINANCIAL_MANAGER** | Фин, Прj*(read), КП*(read), Зак*(read), Дог*(read), Док, аналитика, проблемы | Финансовые записи (Cost/Revenue) | Финансовые записи; delete: — | — (нет ни одного `*.approve`) | **`margin.override`** (утверждение КП ниже порога, с причиной и аудитом) | Approve КП → **COMMERCIAL_MANAGER**; approve закупки → **PROCUREMENT_MANAGER**; закрытие с блокерами → PM/ADMIN (`closure.override`) |
| **ENGINEER** | Прj*(read), Спец*(read), Исп, Док, Кат, проблемы, поиск, база знаний, риски | Объекты исполнения | Исполнение (монтаж/верификация); delete: — | — | — | Приёмка поставок (`supply.update`) → **WAREHOUSE_MANAGER**; закупки → **PROCUREMENT_MANAGER**; аналоги оборудования (`equipment.approve_alternative`) → **ADMIN/OWNER** |
| **INSTALLATION_MANAGER** | Прj*(read), Исп, Пост*(read), Док, Кат, проблемы, поиск | Объекты исполнения, проблемы | Исполнение; delete: — | — | — | Регистрация поставок (`supply.create/update`) → **WAREHOUSE_MANAGER**; закупки → **PROCUREMENT_MANAGER**; спецификации → **PROJECT_MANAGER** |

\* — только просмотр (`*.read`), без изменения.

Вспомогательные роли из кода (вне EXECUTION-контура, для полноты): **TECHNICAL_SPECIALIST** (RFQ/требования/каталог/спецификации, без approve), **VIEWER** (read-only во все контуры + `admin.audit`), **AUDITOR** (read-only финансово-складской след + `admin.audit`).

## 1.1 Карта особых прав (approve / override)

Шесть прав, определяющих согласования и override-ворота:

| Право | Смысл | Кому принадлежит (по коду) |
|---|---|---|
| `quote.approve` | Утверждение КП (версия пиннится; P1-5) | OWNER, ADMIN, COMMERCIAL_MANAGER |
| `procurement.approve` | Утверждение закупки (PO SENT только из APPROVED — P0-8 контракт) | OWNER, ADMIN, PROCUREMENT_MANAGER |
| `change.approve` | Утверждение change request (базлайн) | OWNER, ADMIN |
| `equipment.approve_alternative` | Утверждение аналога позиции каталога | OWNER, ADMIN |
| `margin.override` | Утверждение КП ниже порога Margin Guard (причина + аудит) | OWNER, ADMIN, FINANCIAL_MANAGER |
| `closure.override` | Завершение проекта с блокерами ворот закрытия (причина по каждому блокеру) | OWNER, ADMIN, PROJECT_MANAGER |

## 1.2 Механизм эскалации согласований

- Настройка организации: `org.settings.approval_escalation_role` (**по умолчанию `ADMIN`**) — роль, куда уходит CRITICAL-уведомление, когда `ApprovalRequest` висит `PENDING` дольше SLA (резерв 48 ч, `APPROVAL_SLA_HOURS` в `app/workers/scheduler.py`).
- Просроченные задачи эскалируются исполнителю (или PM) — уведомление `ESCALATION`.
- Дедлайны Issues (окно 3 дня) → уведомление `DEADLINE` владельцу (дедуп 24 ч); диск → `DISK` для ADMIN (дедуп 6 ч).
- «Escalates to» в главной таблице — роль, к которой уходит задача/решение, когда у текущей роли нет права. Базовое правило: если право есть только у OWNER/ADMIN (`change.approve`, `equipment.approve_alternative`, `admin.*`, `rules.manage`, `workflow.manage`, интеграции/webhooks) — эскалация **ADMIN** (настраивается через `approval_escalation_role`).

## 2. Правила пилота

**403 в штатном workflow — это либо настройка роли перед пилотом, либо осознанное pilot rule.** Матрица ниже — ожидаемые эскалации, которые ЗАПРОЕКТИРОВАНЫ в ролевой модели (не дефекты):

| # | Ситуация | Кто получает 403 | Куда уходит действие |
|---|---|---|---|
| E1 | Approve КП | SALES_MANAGER | COMMERCIAL_MANAGER (`quote.approve`); при марже ниже порога — FINANCIAL_MANAGER (`margin.override`) |
| E2 | Создание договора из КП | COMMERCIAL_MANAGER, SALES_MANAGER | ADMIN/OWNER (`contract.create`) |
| E3 | Approve change request / утверждённых версий спецификации вне своей роли | PROJECT_MANAGER, PROCUREMENT_MANAGER | ADMIN/OWNER (`change.approve`) |
| E4 | Approve закупки (place-order) | PROJECT_MANAGER | PROCUREMENT_MANAGER (`procurement.approve`) |
| E5 | Создание закупок/PO | ENGINEER, INSTALLATION_MANAGER, WAREHOUSE_MANAGER | PROCUREMENT_MANAGER (`procurement.create`) — закупки не создаются из монтажного контура |
| E6 | Регистрация/приёмка поставок | ENGINEER, INSTALLATION_MANAGER | WAREHOUSE_MANAGER (`supply.create/update`) |
| E7 | Утверждение аналогов оборудования | все, кроме OWNER/ADMIN | ADMIN/OWNER (`equipment.approve_alternative`) |
| E8 | Утверждение КП ниже порога Margin Guard | COMMERCIAL_MANAGER, SALES_MANAGER | FINANCIAL_MANAGER (`margin.override`) — финансовое решение, не коммерческое |
| E9 | Финансовые записи | все, кроме OWNER/ADMIN/FINANCIAL_MANAGER | FINANCIAL_MANAGER (`finance.create/update`) |
| E10 | Управление пользователями/настройками/правилами/интеграциями | все роли EXECUTION-контура | ADMIN/OWNER (`admin.*`, `rules.manage`, `workflow.manage`, `integration.*`, `webhook.*`) |
| E11 | Удаление сущностей (проекты/договоры/спецификации/финансы) | большинство ролей имеет только create/update | ADMIN/OWNER — delete-права в пилоте сосредоточены у верхней роли |

**Перед стартом пилота:** проверить состав пользователей по ролям (`admin.users`), при необходимости расширить роли под штат (только через ADMIN/OWNER, с аудитом) — иначе каждый 403 будет означать ручное выполнение действия владельцем.

## 3. Известные эскалации из P1.5 trace

В acceptance trace P1.5 (`tests/p15_pilot_trace.py`, полный цепочка «Техническая поставка», 27 шагов) зафиксировано **17 RBAC-эскалаций**: роль в штатном сценарии не имела права, и действие выполнял OWNER (каждый случай зафиксирован трассировщиком как `{path, detail}` при 403). Ключевые точки: подбор оборудования (матчинг), согласование КП, договор+проект, поставки (`supply.*`), акт (`execution.*`), handover/закрытие (`closure.override`).

**Это НЕ дефект — это настройка ролевой матрицы перед пилотом.** Смысл: в trace все шаги исполнял минимальный набор пользователей, поэтому система честно отказывала по правам. Перед пилотом необходимо:

1. Завести пользователей под каждую роль EXECUTION-контура (§1) и раздать логины.
2. Прогнать контрольный сценарий заново с реальным распределением ролей — эскалации E1–E11 должны исчезнуть, останутся только осознанные (margin.override, closure.override — с причинами в аудите).
3. Настроить `approval_escalation_role` в настройках организации, если эскалация согласований должна идти не в ADMIN.
4. Критерий готовности: число 403-эскалаций в контрольном прогоне ≤ числа осознанных override-решений (каждое — с записью в `audit_logs`).

---
*Документ сгенерирован по коду `app/core/permissions.py` (SYSTEM_ROLES, ALL_PERMISSIONS) от 2026-10-07. Проверка актуальности: сравнить таблицы §1/§1.1 с текущим `SYSTEM_ROLES`; расхождение трактуется в пользу кода.*
