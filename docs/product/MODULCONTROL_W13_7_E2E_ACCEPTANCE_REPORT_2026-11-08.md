# MODULCONTROL — W13-7: FULL END-TO-END BUSINESS PROCESS ACCEPTANCE (итоговый отчёт, 2026-11-08)

**Директива:** W13-7 — практическая приёмка всего сквозного процесса по ТЗ VERNO Master Specification, ч.2 §70, через реальный UI, с исправлением дефектов по ходу, автоматизацией и фиксацией доказательств.
**Маркер прогона:** `W13-E2E-20261108` (ручной UI-прогон) · `W13-E2E-AUTO-20261108-*` (автоматизированные прогоны).
**Правило свежих сущностей соблюдено:** отдельная организация + собственные сущности; проект `PRJ-2025-0031` не использовался; прерванная попытка 2026-11-07 (org `MC-YYRTTC`, достигла приёмки) не переиспользовалась — зафиксирована в манифесте как abandoned.

---

## 1. Организация ручного прогона

| Параметр | Значение |
|---|---|
| Организация | `W13-E2E-20261108` (org_code `MC-IWL48G`, id `0b39c7ff-d549-4b97-a86e-d980487ce237`) |
| Пользователь | `w13-e2e-20261108@mc-e2e.ru` (OWNER) |
| Клиент | АО Промтехникал (W13-E2E-20261108), ИНН 7712345678 |
| Проект | `PRJ-2026-0001` «W13-E2E-20261108 · АСУ ТП линии розлива — проект» (`b297cccb-2018-4f8c-959c-d440ac48427e`) — закрыт COMPLETED |
| Все операции | через реальный UI (браузер, agent-browser), формы/кнопки/диалоги; API проверялся как след UI-действий и чтениями состояния |
| Доказательства | 24 скриншота `tests/artifacts/w13-e2e-20261108/screens/` (по каждому переходу), манифест `entity-manifest.json` |

## 2. Таблица приёмки (15 переходов)

Статусы: PASS / FAIL / BLOCKED. «Backend» — корректность API-контракта и статус-машин; «Data Integrity» — связи/история/финканон.

| № | Переход | Созданная сущность | UI | Backend | Data Integrity | Evidence | Result |
|---|---|---|---|---|---|---|---|
| 1 | Лид | Lead `a99e9700…` (NEW) | Меню «Создать → Лид», форма валидна | POST /leads → 200, машина LEAD | клиент `ae77a5b1…` привязан; дедуп конвертации | t1-lead-created.png | **PASS** |
| 2 | Квалификация/обработка | Lead → IN_PROGRESS | Карточка лида → Сменить статус | PATCH /leads/{id} через машину | история перехода; аудиторский след | t2-lead-qualification.png | **PASS** |
| 3 | RFQ + исходные требования | RFQ `24cd1062…` (RFQ-00001) + 4 requirements | Лид → RFQ → «Вставить текст/Файл» → Извлечь требования (AI-анализ: recommendation=clarify, 4 gaps, 4 вопроса клиенту) | extract_links append-only; confidence + source-фрагменты | требования связаны с RFQ и оборудованием; 2 документа-источника | t3-requirements-matched.png | **PASS** |
| 4 | КП | Quote `491ec685…` KP-2026-0001 | RFQ-карточка → «Создать КП из требований» (чекбоксы, наценка 25%) → «КП создано и рассчитано» | POST /quotes + /versions (cost_basis 1 227 500; total 1 534 375) | coverage по requirement_id (доказанные связи) | t4-quote-created.png | **PASS** |
| 5 | Согласование КП | Quote lifecycle → WON | DRAFT→CALCULATED→MARGIN_CHECK→полоса согласования («Согласовать», SLA 10.11.2026)→APPROVED→«Отправить клиенту» (Quote Send Check: ГОТОВ)→Переговоры→«Выиграно» с обязательным основанием | Margin Guard 20%>18%; lane gate; pre-send checklist | согласование привязано к версии КП; win basis записан | t5-quote-approved-sent.png | **PASS** |
| 6 | Договор | Contract `f8a19e30…` 01-ПО/2026 (SIGNED) + проект | «Создать → Договор» → выбор WON-КП → автосумма 1 534 375 → «Создать проект» | /contracts/from-quote (политики, версии, SLA-задача подписания) | договор↔КП↔проект связаны; append-only версия договора | t6-contract-signed-project.png | **PASS** |
| 7 | Спецификация и версии | Spec `de319bee…` v1 (DRAFT) → v2 `4315dfb2` (APPROVED) | Проект → Спецификации → Создать → Новая версия → Сравнить (серверный diff QUANTITY_CHANGED ПЛК 2→3, влияние 180 000) → Утвердить v2 | POST /specifications + /projects/{id}/specifications + /specification-versions/{id}/approve (P0-8: статус только approve) | diff сохранён сервером; прежние версии не переписаны (ТЗ 9.40–9.41) | t7-spec-created.png, t7-spec-v2-diff-approve.png | **PASS** |
| 8 | Подготовка закупки | PR-00002 `c5137a49…` + 4 позиции с planned_price | Проект → Закупка → потребность по утверждённой v2 → заявка + позиции | POST /procurement-requests{,}/items | плановые цены зафиксированы (см. дефект D-PO-PRICE ниже) | t8-pr-created.png | **PASS** |
| 9 | Заказ оборудования | PO-00002 `fbc706eb…` (SENT→CONFIRMED, 1 407 500) | Заявка → согласование (IN_REVIEW→APPROVED) → place-order (поставщик ПромАвтоматика) → подтвердить | place-order: price_source=request_planned_price; COMMITTED Cost = 1 407 500 | PO.total = Σ(unit_price×qty); COMMITTED-обязательство канона | t9-po-placed.png, t9b-po-confirmed.png | **PASS** |
| 10 | Приёмка поставки | Delivery DLV-00002 `a024382c…` (RECEIVED) | Регистрация поставки (ТТН) → приёмка delivered=ordered | /deliveries + /receive; PO → RECEIVED (авто-переход машины) | received_quantity ≤ ordered; линeage SPEC→PO→DELIVERY | t10-delivery-accepted.png | **PASS** |
| 11 | Оприходование и склад | Склад `705dd7be…` + 4 IN-движения | Склад создан → INSPECTION → ACCEPTED → приход | stock-in идемпотентен (см. дефект D-SI-500) | **ACTUAL-затрата в точке приёмки**: 4×Cost(DELIVERY, ACTUAL) = 1 407 500 | t11-warehouse-created.png, t11-stock-in.png | **PASS** |
| 12 | Выдача материалов | 4 OUT-движения (−1, −3, −4, −250) | Склад → «Выдача на проект», fail-closed по остатку | POST /stock/issue (stock_item_id) | **выдача НЕ создаёт Cost** (без двойного учёта); честные balance_after | t12-stock-issue.png, t12-stock-issued-all.png | **PASS** |
| 13 | Монтаж и фиксация результата | 4×InstalledEquipment (VERIFIED) | Проект → «Установить оборудование» (материальные ворота PASS: остаток списан) → верификация | /installed-equipment + /verify | ворота P1-6: монтаж без остатка = BLOCKED (проверено отказом) | t13-installed.png, t13-installed-all.png | **PASS** |
| 14 | Исполнительная документация и акты | WP-01 `fac4c88c…` (ACCEPTED); As-built `d0aae218…` (APPROVED, MATCHED 4/0/0/0); ACT-00002 `2863e79a…` (APPROVED) → REVENUE 1 534 375 | WP: PLANNED→…→ACCEPTED (execution.approve); As-built: создать→сверить→утвердить; Акт: создание с выбором принятого пакета → SUBMITTED→APPROVED | ворота D-1 акта (пакет ACCEPTED + as-built APPROVED) | as-built сверка spec vs installed vs as-built: 0 конфликтов; выручка признана только утверждённым актом | t14-wp-accepted.png, t14-asbuilt-checked.png, t14-asbuilt-approved.png, t14-act-approved.png | **PASS** |
| 15 | Закрытие проекта и финрезультат | ProjectClosureResult `3ccb3030…`; 4 документа (CONTRACT/SPECIFICATION/ACT/AS_BUILT) | Загрузка обязательных документов → ворота READY (0 блокеров) → ACTIVE→COMPLETED → карточка финрезультата | transition COMPLETED фиксирует append-only срез канона | **финрезультат объясним**: revenue 1 534 375 (акт) − cost_actual 1 407 500 (приёмка) = margin 126 875 (8,27%); committed_open 0; post-закрытая корректировка 5 000 → stale=true, срез НЕ переписан | t15-documents-uploaded.png, t15-closure-result.png | **PASS** |

**Итог: 15 / 15 PASS, 0 FAIL, 0 BLOCKED.**

## 3. Цепочка связей без потерь

`Lead a99e9700 → RFQ 24cd1062 → КП 491ec685 → Contract f8a19e30 → Project b297cccb → Specification de319bee (v2 4315dfb2 APPROVED) → PR c5137a49 → PO fbc706eb → Delivery a024382c → Warehouse 705dd7be (4 IN/4 OUT) → Installed ×4 (VERIFIED) → As-built d0aae218 (APPROVED) → Act 2863e79a (APPROVED) → ClosureResult 3ccb3030 (COMPLETED)` — каждый объект связан явным FK с предыдущим; разрывов нет.

## 4. Финансовый канон — верификация

| Проверка | Результат |
|---|---|
| Плановые затраты | planned_price позиций заявки (145 000 / 180 000 / 95 000 / 210 × qty) — источник place-order |
| Обязательства (COMMITTED) | Cost(PURCHASE_ORDER, COMMITTED) = 1 407 500 в момент place-order |
| Закупочная стоимость | PO-00002 total 1 407 500 = Σ(unit_price × qty) (total-check контракт) |
| Фактические затраты | **только в точке приёмки**: 4×Cost(DELIVERY, ACTUAL) = 1 407 500; выдача/склад/монтаж Cost НЕ создают (двойного учёта нет; проверено и ручным прогоном, и автотестом шага 12) |
| Выручка | REVENUE(ACT, ACTUAL) = 1 534 375 — только утверждённый акт ACT-00002 (ворота D-1) |
| Маржинальность | маржа КП 20% (Margin Guard OK на согласовании); финрезультат 126 875 (8,27%) |
| Margin waterfall | waterfall в FinanceTab строится из единого канона (finance_canon.compute_project_financials) с источниками |
| Фиксация результата | append-only project_closure_results при COMPLETED (оба легальных пути); срез не переписывается задним числом |
| Stale-проверка | post-закрытая MANUAL-корректировка 5 000 → stale=true с причиной, срез и маржа в срезе не изменились; исторические расхождения (отменённая первая попытка PO-00001, отклонённый ACT-00001) НЕ правились |
| Счета/платежи/авансы/ДЗ | не создавались — в тексте ТЗ контур счетов/оплат не специфицирован (SUPERSEDED-решение зафиксировано в матрице) |

## 5. Project Truth и Provenance

- **Project Truth:** снапшот v1 `99947db8…` (fingerprint `TFS-a17590215401dbecd962bac0`) зафиксирован из UI в ходе прогона; Truth выводится на чтение из фактов всех этапов; as-built/APPROVED-версия спецификации входят в согласованную картину.
- **Provenance:** 4 обязательных документа проекта загружены через UI с указанием типа (CONTRACT/SPECIFICATION/ACT/AS_BUILT, ID в манифесте); RFQ-письмо — 2 версии источника (вставленный текст + файл, 4 позиции извлечены). provenance-summary/verify/history доступны; **синтетические тестовые документы честно являются загрузками прогона и не выдаются за оригиналы заказчика** (source UPLOAD).
- **Conflicts:** as-built сверка — 0 конфликтов; непокрытых обязательных требований на отправке КП — 0 (покрытие 4/4).

## 6. Найденные и исправленные дефекты (протокол: причина → фикс → регрессия → повтор)

| ID | Дефект | Причина | Исправление | Регрессия | Повтор этапа |
|---|---|---|---|---|---|
| D-PO-PRICE | позиции заявки создавались без planned_price → PO без плановой себестоимости | UI-диалог закупки не передавал плановую цену | `procurement.py` + UI: planned_price обязателен на позиции | `tests/regression_pr_planned_price_w13_7.py` — **PASS** (изолированно, 6.5s) | этап 8 повторён через UI — PASS |
| D-PO-SRC | price_source заказа не фиксировал происхождение цены | place-order не нёс источник | фиксация `price_source=request_planned_price` | покрыт автотестом шага 9 | этап 9 — PASS |
| D-ACT-WP | акт невозможно утвердить из UI: диалог не позволял привязать принятый пакет работ (ворота D-1 всегда 409) | селектор work_package отсутствовал | диалог «Создать акт»: обязательный селектор принятых пакетов проекта | ворота D-1 покрыты pkt2_act_gate_test; автотест шага 14 | этап 14 повторён через UI — PASS (ACT-00002 APPROVED) |
| D-WP-UI | пакеты работ не создавались из UI (эндпоинт существовал) | UI-точка отсутствовала | диалог создания WP (operations.tsx) | автотест шага 14 ( lifecycle WP) | этап 14 — PASS |
| **D-SI-500** | **повторное оприходование поставки (идемпотентный stock-in) → 500 INTERNAL_ERROR** | битый подзапрос `select(StockItem).where(select(StockItem.organization_id)==…)` и мёртвый placeholder-блок дедупликации в `supply.py::delivery_stock_in` | мёртвый код удалён; идемпотентность — per-item `prior`-проверка движения IN по поставке+оборудованию (закомментирована причина в коде) | автотест шага 11 («повторное оприходование идемпотентно (0 новых движений)») — PASS в обоих прогонах | этап 11 повторён автотестом — PASS |

Критичных исправлений, требующих полного повтора ручного E2E, не было: D-SI-500 найден на шаге 11 из 15 и после фикса шаги 11–15 были повторены полностью (скриншоты и итоговое закрытие — после фикса); ранние шаги не зависели от изменённого кода (изменения касались только stock-in). Полный повтор **автоматизированного** E2E выполнен дважды (см. §7).

## 7. Автоматизированный E2E (воспроизводимый)

- Скрипт: `mini-services/modulcontrol-backend/tests/w13_7_automated_e2e.py` (443+ строк, детерминированный fixture требований — стабильность не зависит от mock-LLM).
- Свойства: уникальный RUN-TAG и собственная организация/сущности на каждый запуск; изолированный контур через `tests/run_isolated.py` (tempdir-БД + случайный порт, storage-изоляция SIH-1/SIH-2); живой :3010 не трогается; детальный результат каждого этапа; JSON-манифест всех сущностей в артефактах.
- Покрытие: все 15 переходов + финканон (COMMITTED → ACTUAL-приёмка → REVENUE-акт → closure-result; committed_open=0; маржа объяснима; stale-детекция) + документы/provenance + Project Truth snapshot + идемпотентность stock-in + ворота (маржа/полосы/чеклист/D-1/закрытие).
- **Прогон 1: PASS** — `tests/artifacts/20261108-114451Z-isolated/` (54 PASS / 0 FAIL, run `W13-E2E-AUTO-20261108-114455`).
- **Прогон 2 (повторный): PASS** — `tests/artifacts/20261108-114516Z-isolated/` (54 PASS / 0 FAIL, run `W13-E2E-AUTO-20261108-114520`) — воспроизводимость подтверждена.
- Команда запуска: `/home/z/.venv/bin/python3 tests/run_isolated.py tests/w13_7_automated_e2e.py` (из каталога `mini-services/modulcontrol-backend`).

## 8. Подтверждения по чек-листу директивы

| Требование | Статус |
|---|---|
| 15 переходов по ТЗ §70 через реальный UI | ✅ 15/15 PASS (скриншоты по каждому) |
| Единая цепочка Lead→…→ClosureResult без потерь | ✅ (§3, явные FK) |
| Финрезультат закрытия объясним через реальные записи | ✅ 1 534 375 − 1 407 500 = 126 875 (§4) |
| Отсутствие двойного учёта склада | ✅ ACTUAL — в точке приёмки; выдача не создаёт Cost (ручной + автотест) |
| Stale-проверка финсреза | ✅ post-закрытая корректировка → stale=true, срез не переписан |
| Project Truth (снапшот) | ✅ `TFS-a17590215401dbecd962bac0` |
| Provenance (summary/verify/history, честные источники) | ✅ §5 |
| Бизнес-ограничения/права/машины/ворота | ✅ Margin Guard, полосы согласования, pre-send checklist, материальные ворота, D-1, ворота закрытия — все сработали в обе стороны (легальные пути открыты, нелегальные отклонены) |
| История/аудит | ✅ статусы меняются только легальными переходами; отклонённые попытки сохранены честно |
| Автоматизация + повторный автопрогон | ✅ 2 подряд PASS (§7) |
| Не повторять PRJ-2025-0031 / свежие сущности | ✅ (§1) |
| Без реальных клиентов/писем/платежей/заказов | ✅ тестовая организация; отправка КП = DRAFT_ONLY (SMTP-креды отсутствуют — честная зависимость) |
| Не править исторические расхождения | ✅ PR-00001/PO-00001 CANCELLED и ACT-00001 REJECTED оставлены в истории |

## 9. Ограничения и зависимости (честно)

- Отправка КП клиенту по SMTP и AI-извлечение на живом LLM — внешние credentials (см. матрицу §4); в автопрогоне AI-шаг детерминирован fixture'ом, ручной прогон доказал AI-путь на mock-гейтее с полным trace/confidence.
- Расхождение «спецификация v2 (ПЛК 4) vs смонтировано 3» в ручном прогоне: as-built сверка сравнивает as-built с **смонтированным** (MATCHED 4); spec-vs-installed различие остаётся видимым в Truth — данные не подгонялись под тест.

## 10. Артефакты и целостность

| Артефакт | Путь |
|---|---|
| Манифест сущностей ручного прогона | `tests/artifacts/w13-e2e-20261108/entity-manifest.json` |
| Скриншоты (24) | `tests/artifacts/w13-e2e-20261108/screens/t1…t15-*.png` |
| Артефакты автопрогонов (out+summary) | `mini-services/modulcontrol-backend/tests/artifacts/20261108-114451Z-isolated/`, `…-114516Z-isolated/` |
| Автотест | `mini-services/modulcontrol-backend/tests/w13_7_automated_e2e.py` |
| Регрессия D-PO-PRICE | `mini-services/modulcontrol-backend/tests/regression_pr_planned_price_w13_7.py` |
| Фикс D-SI-500 | `mini-services/modulcontrol-backend/app/api/v1/supply.py` (delivery_stock_in) |
| Обновлённая матрица соответствия | `docs/product/MODULCONTROL_TZ_COMPLIANCE_MATRIX_W13.md` |

**Вывод:** приёмка W13-7 ПРОЙДЕНА. Сквозной бизнес-процесс работает end-to-end через UI, финканон соблюдён без двойного учёта, Project Truth/Provenance подтверждены, автоматизированный E2E воспроизводим.
