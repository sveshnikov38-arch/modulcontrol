# AI_EVALUATION — метрики, golden dataset, regression gate

REQ: R-03-048/049 (ТЗ §48-49), R-07-045 (ТЗ 7.45), R-11-043/044/045 (ТЗ 11.47-11.49).
Реализация: `app/api/v1/evaluation.py`, модели `golden_cases`/`ai_evaluation_runs`
(`app/models/ai.py`), тест `tests/w14_block_d_ai.py` (секция D7).

## 1. Механизм (фактический)

1. **GoldenCase** (org-scope): agent_code (известный агент), task_type,
   `input_context` (обязателен `entity_id` реальной сущности org), `expected` —
   декларативные проверки `path/op/value` над выводом агента. Операции:
   nonempty, eq, ne, len_gte/len_lte/len_eq, gt/gte/lt/lte, contains, exists
   (+ kind=negative). CRUD: `GET/POST/DELETE /ai/evaluation/cases`.
2. **Прогон**: `POST /ai/evaluation/run` — агент выполняется через
   Orchestrator (полный продовый путь, реальная AiTask с журналом), вывод
   сравнивается с expected; `AiEvaluationRun` (cases_total/passed/score_percent/
   details/trigger MANUAL|REGRESSION) — персистентная история, тренд
   `GET /ai/evaluation/runs`.
3. **Метрики** (Block D, `_metrics`): accuracy, precision, recall, FP, FN,
   schema_validity — по per-case результатам (ТЗ 11.47).
4. **Regression Gate**: `GET /ai/evaluation/gate-status` — PASS при достижении
   порога score на эталоне; FAIL при недостижимом пороге; status в UI Evaluation
   (`src/components/mc/views/admin.tsx`, вкладка Evaluation: кейсы/прогон/история).

## 2. Golden Dataset — фактическое наполнение (честно)

- fixture репозитория: `tests/w14_block_d_golden.json` — 1 кейс (RFQ_ANALYZER,
  пустой RFQ, negative-проверки) — используется для сидирования в тесте D7;
- регрессионный датасет: `tests/regression_ai_agents_c10.py` — 30+ кейсов на
  6 живых агентов через продовый API (score 100% на mock-контуре);
- **ТЗ-объём 100×4 (RFQ/спецификации/сравнения договоров/поставки) НЕ наполнен** —
  операционная задача (наполнение реальными кейсами org), не код. Считаем PARTIAL.

## 3. Regression Gate — честный статус

- Данные для гейта есть: история прогонов, score, trigger=REGRESSION, gate-status.
- **Авторегрессия на смену промпта/модели/agent-версии НЕ привязана** (R-11-044):
  триггер прогонов — ручной; activate версии промпта не сверяется с историей
  score автоматически (R-11-045). Процедурно: перед activate — прогон
  `POST /ai/evaluation/run` и проверка gate-status (включено в RELEASE_GATE
  стадию 5). Автоматический блокер — не реализован.

## 4. Ограничения контура (честно)

- Прогоны в тестах — mock/детерминированный контур (ADR-003): живые LLM —
  внешний блокер по ключам, поэтому precision/recall на живой модели не измерены;
- Confidence Calibration, Human Acceptance Rate, Task Completion Rate (ТЗ 11.47)
  не вычисляются — отдельные метрики отсутствуют (только score кейса и
  accuracy/precision/recall/FP/FN/schema_validity).

## Требование → Статус → Evidence

| Требование | Статус | Evidence |
|---|---|---|
| R-03-048 (эталонные кейсы + метрики) | PARTIAL | evaluation.py: метрики accuracy/precision/recall/FP/FN/schema_validity есть; датасет 100×4 не наполнен; calibration не считается |
| R-03-049 (golden dataset — эталон версий) | PARTIAL | golden_cases персистентны + история прогонов; наполнение — операционная задача |
| R-07-045 (golden → run → compare) | PARTIAL | run/compare/gate-status есть; сравнение версий модели — ручное по истории |
| R-11-043 (evaluation layer) | PARTIAL | метрики блока D; calibration/HAR/TCR отсутствуют |
| R-11-044 (golden dataset + автотриггер) | PARTIAL | dataset+прогоны есть; авторегрессия на смену промпта — НЕТ (trigger MANUAL) |
| R-11-045 (AI regression gate) | PARTIAL | gate-status + история; автоматического блокера activate нет |
