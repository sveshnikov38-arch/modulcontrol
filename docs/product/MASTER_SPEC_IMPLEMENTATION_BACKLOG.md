# MASTER SPEC IMPLEMENTATION BACKLOG — волна 1 (PROMPT 1 of 2)

Источник карты: `docs/product/MASTER_SPEC_TRACEABILITY.md`. Порядок — функциональные срезы, каждый вертикален (модель/сервис/API/RBAC/аудит/события/UI/тесты).

## Срез S4 — State machines: ISSUE/TASK без мёртвых состояний (E-6, E-7)
- `app/domain/workflows.py`: ISSUE — убрать мёртвый ключ `NEW_ANY`; ACCEPTED_RISK из NEW/UNDER_REVIEW/CONFIRMED/IN_PROGRESS (`issue.resolve`); NEW/UNDER_REVIEW/CONFIRMED/IN_PROGRESS → CLOSED (`issue.resolve`, семантика merge); resolve → assert_transition.
- TASK: NEW→IN_PROGRESS→DONE|CANCELLED (+ OVERDUE обработка планировщика), wiring `workflow_entity="TASK"` в resources.py.
- resolve issue: обоснование обязательно для всех severity (CRITICAL — уже было).
- Тесты: `tests/master_spec_s4_state_machines.py`.

## Срез S5 — Actions, эскалации, merge (G-1/G-2/G-4/G-5)
- POST/GET `/issues/{id}/actions` → Task(issue_id, source USER), permission task.update/issue.update; UI на issue-карточке.
- Планировщик: `issue_age_escalation` (CRITICAL 2д/HIGH 5д/MEDIUM 10д/LOW 20д) → notify owner+PM + ESCALATION-Task (дедуп открытой ESCALATION-задачи), дедуп notify 24ч.
- Миграция: `issues.merged_into_id` (String(64), nullable).
- POST `/issues/{id}/merge` {primary_issue_id}: оба открытые, один проект/org, не self; дубль → CLOSED (resolution=merged into, merged_into_id), primary.occurrence_count += dup; аудит + событие ISSUE_MERGED; primary остаётся активной.
- UI Control Center: фильтры severity/owner/min-impact/возраст, диалоги действия/merge.
- Тесты: `tests/master_spec_s5_issue_actions.py`.

## Срез S6 — События и операционка outbox (D-3/H-2/H-4)
- Подписчики: CHANGE_IMPLEMENTED → schedule DEMAND_RECALC (существующий сервис) + notify PM; SPECIFICATION_APPROVED, BASELINE_APPROVED → notify PM; SHORTAGE_DETECTED → notify procurement/PM; ACT_STATUS_CHANGED(APPROVED) → notify finance.
- Admin API: GET `/admin/outbox/events?status=FAILED`, POST `/admin/outbox/events/{id}/requeue` (FAILED→PENDING, next_retry_at=null; permission admin.audit; аудит).
- Тесты: `tests/master_spec_s6_events_outbox.py`.

## Срез S1 — Truth: реестр источников, конфликты, changed/unknown, as-built (A-3/A-5/A-6/A-7/A-8)
- `app/domain/source_priority.py`: реестр + PURCHASE_ORDER/DELIVERY/ACT/AS_BUILT/QUOTE_VERSION/BASELINE/CLARIFICATION_ANSWER.
- `truth_service.py`: конфликт APPROVED_QUOTE_VERSION vs CONTRACT; конфликт PO_TOTAL_MISMATCH (из warnings канона, значение не исправляется); `changed` из initial vs current; `unknown` из UNMATCHED; truth.as_built сводка.
- UI TruthTab: рендер новых конфликтов (существующий массив), сводка as-built.
- Тесты: `tests/master_spec_s1_truth_conflicts.py`.

## Срез S2 — PROJECTED без смешивания с ACTUAL (B-1)
- `build_financial_summary`: projected = последний ChangeImpactRun (projected_revenue/cost/margin, run id/created_at) + forecast канона; note P1-4 сохраняется.
- UI FinanceTab: карточка «Прогноз (PROJECTED)».
- Тесты: `tests/master_spec_s2_projected.py`.

## Срез S3 — Baseline vs Current + SUPERSEDED спеки (D-1/D-2/D-5)
- GET `/projects/{id}/baseline-vs-current`: строки (equipment_id) qty/price baseline vs current, финансы (planned revenue/cost/margin), открытые CR; read-only.
- `specification-versions/{id}/approve`: прежняя current → SUPERSEDED (переход машины? SpecificationVersion вне машин — серверная смена + аудит).
- UI: кнопка «Сравнить с текущим» в секции Baseline.
- Тесты: `tests/master_spec_s3_baseline_diff.py`.

## Срез S7 — Lead→RFQ, rebind КП, поля требования (C-4/C-6/C-7)
- POST `/leads/{id}/to-rfq` (дедуп активного RFQ лида, source_channel=LEAD, событие RFQ_CREATED).
- Миграция: `requirements.priority` (Integer), `requirements.owner_comment` (Text); PATCH-поддержка.
- apply уточнения: rebind позиций ТЕКУЩИХ версий КП со старого требования на преемника (исторические версии не изменяются).
- Тесты: `tests/master_spec_s7_leads_requirements.py`.

## Ограничения волны
- Миграции — ТОЛЬКО на изолированных БД тестов; каноническая БД (lockdown) не мигрируется и не трогается.
- Никаких записей в live через API; live backend :3010 в lockdown не перезапускается.
- Финансовый канон: значения PO-2025-0192/АКТ-2025-0044 не изменяются; несогласованность отражается конфликтами/предупреждениями.
- Полный acceptance-аудит — после PROMPT 2.

## Отложено (с причинами)
- F-6 EQUIPMENT-акты: нужна семантика «акта на оборудование» (решение владельца).
- H-5 email/Telegram: интеграционный слой ч.12 ТЗ.
- C-2 ai_raw-поле: append-only журналы (extract_links/audit/answer_applications) покрывают восстановление исходного AI-результата.
- Мультивалюта канона: вне бизнес-ядра волны 1 (фиксируется как RUB).

---

# ВОЛНА 2 — MASTER SPEC PROMPT 2 (выполнена 2026-10-27)

Все срезы вертикальные (модель/миграция/сервис/API/RBAC/аудит/события/UI/тесты), по коммиту:

- **W1 (F-6)** `bd6d7f9` — ворота актов на оборудование (EQUIPMENT/INSTALLATION сверяются с реестром установки: не пуст, без REJECTED/CONFLICT, ≥1 верифицированная позиция; override пакета не продлевается на акт). Тест 16/16.
- **W2 (H-5)** `11bc76b` — внешние каналы уведомлений: NotificationChannel (EMAIL/TELEGRAM/WEBHOOK), dispatch вне транзакции (job notification.deliver), честный журнал NotificationDelivery, Fernet-секреты + маскирование, API CRUD. Миграция a8b9c0d1e2f3. Тест 18/18.
- **W5 (I)** `e7f40ca` — OCR-провайдер (tesseract/pdftoppm + vision_llm-контракт), скан без выполненного OCR не получает READY (REVIEW_REQUIRED с причиной), POST /documents/{id}/reprocess, GET /documents/review/queue, prompt-injection фрейминг. Тест 15/15 (реальное распознавание).
- **W6 (J)** `5f1aeb9` — Prompt Registry подключён к gateway (prompt_vars, {{var}}), admin API промптов, ассистент через Orchestrator (телеметрия), персистентная история evaluation (ai_evaluation_runs), correction loop → KnowledgeEntry CANDIDATE. Миграция b9c0d1e2f3a4. Тест 18/18.
- **W7 (K)** `ae98b7b` — Knowledge Engine: ревизии (append-only), отклонение/отзыв с причинами, гибридный поиск (семантика честно недоступна на mock), аудит использования (USER/AGENT), знания в ассистенте с источниками. Миграция c0d1e2f3a4b5. Тест 21/21.
- **W8 (L)** `ecf4a2e` — InboxEvent обрабатывается (EMAIL_RECEIVED → письма+вложения→документы+RFQ; CRM_LEAD_UPSERT → лиды; неизвестное → FAILED с причиной), IMAP-вложения → документы, авто-синхронизация по расписанию (integration.sync job), SSRF коннекторов, серверный секрет inbox-вебхука. Миграция d1e2f3a4b5c6. Тест 18/18.
- **W9 (M)** `4e0a878` — trusted_proxy_hops (XFF не обходит rate limit), Job DLQ admin API (список/requeue с аудитом), smoke_common per-instance base. Тест 12/12 (3 контура).
- **W10 (UI)** `eb31090` — Admin: «Каналы уведомлений», «Знания», «Задания (DLQ)»; Интеграции: auto_sync; Документы: очередь проверки с причинами и переобработкой.

## Ограничения волны 2 (те же, что в волне 1)
- Миграции — ТОЛЬКО на изолированных БД; каноническая БД (lockdown) не мигрировалась.
- Никаких записей в live через API; live backend :3010 в lockdown не перезапускался.
- Финансовый канон: значения PO-2025-0192/АКТ-2025-0044 не изменялись.

## Отложено после волны 2 (внешние зависимости, не функциональные пробелы)
- Реальные LLM/vision-провайдеры, email/Telegram credentials, CRM/ERP/1С-инстансы — контракты реализованы, live-проверка требует внешних систем.
- PostgreSQL-проверка (pg-инстанс), антивирусный сканер, tesseract rus-traineddata — внешние зависимости.
- Полный acceptance-аудит и визуальная шлифовка — отдельный этап по ТЗ (§13/§14 промпта).
