# MODULCONTROL — DESIGN REVIEW ADDENDUM
## Корректировка ARCHITECTURE & REMEDIATION DESIGN (архитектура C) по итогам проектного обзора

**Артефакт:** `MODULCONTROL-PROVENANCE-DESIGN-ADDENDUM-20261102.md`
**Дата:** 2026-11-02 04:10 UTC (07:10 MSK)
**Базовый документ:** `MODULCONTROL-PROVENANCE-ARCHITECTURE-DESIGN-20261101.md` (от 2026-11-01 18:05 UTC, SHA-256 `a54796e7…2adfaeb`) — далее «Дизайн». Нумерация разделов ниже ссылается на разделы Дизайна.
**Режим:** READ-ONLY документация. Backend/frontend не изменялись. Миграции в проекте не создавались. БД не изменялась. Ветки/HEAD не менялись (main@8c8bed7). Коммитов нет. Hardening не переносился. Production/runtime не менялся. Seed/workers не запускались. WRITE_LOCKDOWN не отключался. Remediation не выполнялся.
**Статус:** ДОКУМЕНТ НА УТВЕРЖДЕНИЕ. После утверждения — остановка; реализация не начинается до явного разрешения старта W1.
**Копии:** `/home/z/my-project/docs/` (untracked, без коммита) и `/home/sync/modulcontrol-provenance-design-20261101T1810Z/` (рядом с базовым дизайном).

---

## 0. НАЗНАЧЕНИЕ ДОКУМЕНТА

Проектный обзор от 01.11.2026 одобрил архитектуру C как целевое направление и потребовал настоящих уточнений **до старта W1**. Каждому пункту обзора соответствует раздел Addendum, который заменяет/уточняет конкретные положения Дизайна. При противоречии приоритет — у Addendum.

### 0.1 Карта изменений

| Пункт обзора | Раздел Addendum | Что меняется в Дизайне |
|---|---|---|
| 1. Разделить provenance и состояние файла | §1 | §2.2, §4.1: независимые поля API; effective_classification; provenance_basis |
| 2. Запрет ретроспективного VERIFIED(UPLOAD) | §2 | §3.3, §4.2, §4.3: правило verified_source; RECONCILIATION |
| 3. Append-only история provenance | §3 | §2.2 (изменяемость-через-аудит), §3.1: аудит решений о происхождении |
| 4. NOT_PROVIDED vs потеря оригинала | §4 | §2.2, §3.3, §6.2: file_state=NOT_PROVIDED |
| 5. Lineage AI: смешанные источники, provider, транзитивность | §5 | §5.1, §5.2, §5.3 (новая §5.4) |
| 6. Финансовое покрытие: coverage_basis и upstream-цепочка | §6 | §7.1: цепочка с link_kind; связь ≠ доказательство |
| 7. Судьба seed-статусов | §7 | §8: RECONFIRMATION_PENDING; без массового сброса |
| 8. Delivery audits | §8 | §8.6: исторические/новые различимы; document_status v2 |
| 9. Обязательные тесты | §9 (матрица T1–T11) | §12 |
| 10. Организационные решения | §10 (матрица решений) | §13.2 закрыт; ветвление W1–W8 |
| 11. Ограничения | §0, §13 | — |

---

## 1. РАЗДЕЛЕНИЕ PROVENANCE И СОСТОЯНИЯ ФИЗИЧЕСКОГО ФАЙЛА (п.1 обзора)

### 1.1 Принцип (усиливает §2.1 Дизайна)

Provenance (происхождение записи) и file_state (доступность/целостность физического файла) — **две независимые оси**. Ни при каких условиях они не сводятся к одному ярлыку: SYNTHETIC_DEMO, FILE_MISSING и FILE_CORRUPTED — утверждения из разных осей и могут быть истинны одновременно. UI обязан показывать обе оси одновременно (два независимых бейджа), API — отдавать независимые поля.

### 1.2 Контракт полей версии (замена таблицы §2.2 Дизайна)

Поля `document_versions` (новые, nullable, по ADR-0001):

| Поле | Тип | Семантика |
|---|---|---|
| `provenance` | VARCHAR(32) NULL | `ORIGINAL` \| `SYNTHETIC_DEMO` \| `PLACEHOLDER_BACKFILL` \| `UNKNOWN`. NULL трактуется как UNKNOWN. Изменение значения — только через append-only аудит (§3) |
| `provenance_basis` | JSON NULL | **Структурированное основание классификации** (замена `provenance_note` из Дизайна — человекочитаемая строка переносится внутрь поля `summary`): `{summary: str, kind: SEED_DETECTION\|SHA_VERIFICATION\|RECONCILIATION\|UPLOAD_VERIFICATION\|OWNER_DECISION, evidence_refs: [...], decided_by, decided_at}`. Заполняется при каждой классификации/переходе |
| `file_state` | VARCHAR(24) NULL | `NOT_PROVIDED` \| `NOT_VERIFIED` \| `VERIFIED` \| `FILE_MISSING` \| `FILE_CORRUPTED` (см. §4 о NOT_PROVIDED) |
| `verified_at` | DATETIME NULL | Момент последней верификации (успешной или неуспешной) |
| `verified_sha256` | VARCHAR(64) NULL | Фактический SHA-256 содержимого при последней верификации |
| `verified_source` | VARCHAR(24) NULL | `UPLOAD` \| `DOWNLOAD` \| `RECONCILIATION` \| `ON_DEMAND` (см. §2 — правила присвоения) |

### 1.3 Контракт API (замена §4.1 Дизайна)

`GET /documents/{id}`, `GET /documents/{id}/versions` — на документе/каждой версии возвращаются **независимо** (плоско, без агрегации в один статус):

```
provenance                  — происхождение версии (ORIGINAL|SYNTHETIC_DEMO|PLACEHOLDER_BACKFILL|UNKNOWN)
file_state                  — состояние файла (NOT_PROVIDED|NOT_VERIFIED|VERIFIED|FILE_MISSING|FILE_CORRUPTED)
effective_classification    — единый детерминированный итоговый ярлык (маппинг §1.4)
provenance_basis            — структурированное основание (§1.2)
verified_sha256             — фактический SHA-256 последней верификации
verified_at                 — момент последней верификации
verified_source             — механизм последней верификации (UPLOAD|DOWNLOAD|RECONCILIATION|ON_DEMAND)
```

`effective_classification` — **производный** удобный ярлык, никогда не единственный источник истины и не замена паре независимых полей.

### 1.4 Маппинг effective_classification (обновление §2.2 Дизайна; учтён §4)

| Условие (по порядку) | effective_classification |
|---|---|
| `provenance = SYNTHETIC_DEMO` | **SYNTHETIC_DEMO** («Демо-документ, оригинал не предусматривался») |
| `provenance = PLACEHOLDER_BACKFILL` | **PLACEHOLDER_BACKFILL** |
| `file_state = FILE_CORRUPTED` | **FILE_CORRUPTED** |
| `file_state = FILE_MISSING` | **FILE_MISSING** |
| `file_state = NOT_PROVIDED` | **NOT_PROVIDED** («Файл не предусматривался») |
| `provenance = ORIGINAL` ∧ `file_state = VERIFIED` | **ORIGINAL** |
| иначе | **UNKNOWN** |

### 1.5 Frontend (уточнение §9.1)

`provenance-badge.tsx` обязан рендерить **две независимые карточки**: бейдж происхождения (ORIGINAL / SYNTHETIC_DEMO / PLACEHOLDER_BACKFILL / UNKNOWN) и бейдж файла (VERIFIED / NOT_VERIFIED / NOT_PROVIDED / FILE_MISSING / FILE_CORRUPTED). Запрещено скрывать одну ось при показе другой. Пример демо-документа: «Демо-документ» + «Файл не предусматривался» — НЕ «Файл отсутствует» (см. §4.3).

---

## 2. ЗАПРЕТ РЕТРОСПЕКТИВНОГО VERIFIED(UPLOAD) (п.2 обзора)

### 2.1 Правило присвоения `verified_source`

| Значение | Допустимо ТОЛЬКО когда |
|---|---|
| `UPLOAD` | Версия создана путём, который на момент создания **фактически вычислил и зафиксировал SHA-256 из байтов и подтвердил сохранение** (после W2 — путь с read_verified при ingest; до W2 — документированный путь `document_service.py` вычисления SHA из фактических байтов). Наличие физического файла само по себе НЕ является подтверждением |
| `DOWNLOAD` | Верификация выполнена при выдаче файла (read_verified в serve/download, post-W2) |
| `RECONCILIATION` | SHA-256 проверен автоматической/ремедиационной сверкой существующего файла против заявленного (фоновая сверка, remediation-скрипт) |
| `ON_DEMAND` | Явная проверка пользователем `POST /documents/{id}/verify` |

### 2.2 Исправление backfill-правил (замена строки §3.3 Дизайна)

Строка «seed-versions `org-…` демо-организации → provenance=ORIGINAL + file_state=VERIFIED(UPLOAD)» **заменяется**:

| Правило | Строк | Значение |
|---|---|---|
| 4 org-версии (txt договора/тестов; файлы физически существуют) | 4 | `provenance=ORIGINAL`, `file_state=NOT_VERIFIED`, `verified_source=NULL`. **UPLOAD задним числом НЕ присваивается.** При верификации SHA-256 во время remediation → `file_state=VERIFIED`, `verified_source=RECONCILIATION`, verified_at/verified_sha256 заполняются, переход — через аудит §3 |
| 7-й демо-документ 7da8cc49 (§8.1 примечание Дизайна) | 1 | Аналогично: ORIGINAL + NOT_VERIFIED до первой проверки; после проверки — RECONCILIATION/ON_DEMAND, не UPLOAD |

### 2.3 Новые загрузки (уточнение §4.3 Дизайна)

`POST /documents/upload`, `POST /documents/{id}/versions` (после W2): `verified_source=UPLOAD` допустим, т.к. путь создания подтверждает SHA из фактических байтов и сохранение. До ввода hardened-пути (в изолированном контуре до W2) новые версии создаются с `file_state=NOT_VERIFIED` — UPLOAD им не присваивается.

### 2.4 Следствия

- В отчётах/инвентаризациях класс «VERIFIED» для исторических данных возникает только через RECONCILIATION/DOWNLOAD/ON_DEMAND — каждая такая строка прослеживается до аудит-записи §3.
- «Наличие записи о файле» ≠ «файл проверен» — инвариант честности §12 Дизайна усилен.

---

## 3. APPEND-ONLY ИСТОРИЯ PROVENANCE (п.3 обзора)

### 3.1 Принцип

Неизменяемость provenance не препятствует уточнению UNKNOWN: **уточнение — легальный переход**, фиксируемый в append-only аудите. Исторические значения не удаляются и не переписываются; колонка `provenance`/`file_state` хранит *актуальную* классификацию, история — в аудите решений.

### 3.2 Аудит решений о происхождении (уточнение §3.1 Дизайна в части «отдельная таблица не нужна»)

Единственная точка записи — `app/services/provenance.py::record_transition()` (W1). Хранилище: существующая append-only таблица `audit_logs` (VERIFIED по коду: поля entity_type/entity_id/action/old_value/new_value/actor_type/user_id/source/created_at) со строгим контрактом записи:

```
action       = PROVENANCE_TRANSITION
entity_type  = DOCUMENT_VERSION | DOCUMENT_PAGE | ...
entity_id    = <version_id>
old_value    = {provenance, file_state, verified_source}            // классификация ДО
new_value    = {provenance, file_state, verified_source,
                basis: {kind, summary, evidence_refs[]},            // основание решения
                actor: {type: SEED|SYSTEM|REMEDIATION|USER, user_id|null}}
source       = SEED | WORKER | SCRIPT | WEB_UI | API
```

Обязательные составляющие каждой записи (по требованию обзора): прежняя классификация, новая классификация, основание, актор, время, ссылки на подтверждающие данные (evidence_refs: id проверки SHA, id решения владельца, путь/хэш артefакта).

Альтернатива (отдельная таблица `provenance_decisions`) — отклонена по умолчанию, сохраняется как опция D-A1 для владельца (§10.1): дала бы SQL-запросимость по полям, но требует миграцию M4 и вторую точку записи.

### 3.3 Граф допустимых переходов

| Переход | Допустимость | Кто |
|---|---|---|
| UNKNOWN (NULL) → любое конкретное значение | ✅ штатное уточнение (remediation/верификация/решение владельца) | remediation/скрипт/verify |
| конкретное → UNKNOWN | ❌ запрещён (это перезапись истории) | — |
| SYNTHETIC_DEMO → ORIGINAL | ❌ запрещён (ORIGINAL возникает только новой версией) | — |
| NOT_PROVIDED → FILE_MISSING / FILE_CORRUPTED | ❌ для seed-версий (файл не предусматривался; потеря невозможна) | — |
| NOT_VERIFIED → VERIFIED / FILE_MISSING / FILE_CORRUPTED | ✅ результат верификации | verify/reconciliation/serve |
| VERIFIED → FILE_MISSING / FILE_CORRUPTED | ✅ честная деградация при последующей проверке (см. T2/T3 §9) | verify/reconciliation/serve |
| ORIGINAL → PLACEHOLDER_BACKFILL и обратные | ❌ только явное решение владельца через remediation с аудитом | owner-remediation |

Каждый разрешённый переход создаёт запись §3.2. Запрещённые переходы отклоняются на уровне `record_transition()` (fail-closed) — классификация не может быть «тихо» переписана.

### 3.4 Чтение истории

`GET /documents/{id}/provenance-history` (W1, право `documents.read`) — выборка `audit_logs` по entity → полная хронология классификаций с основаниями. Историческое значение восстанавливается из old_value без интерполяции.

---

## 4. NOT_PROVIDED: ШТАТНОЕ ОТСУТСТВИЕ ФАЙЛА У SEED-ДОКУМЕНТА (п.4 обзора)

### 4.1 Постановка

Шесть SYNTHETIC_DEMO-документов созданы seed'ом **без файла как такового** — отсутствие файла штатно (файл не предусматривался), а не потеря оригинала. FILE_MISSING для них вводит в заблуждение («оригинал был и утерян»).

### 4.2 Решение: значение `file_state=NOT_PROVIDED` (рассмотрены оба варианта обзора)

Рассмотрено: (A) `file_expected=false` — отдельный boolean-атрибут; (B) пятое значение `file_state=NOT_PROVIDED`. **Рекомендация — B**, по принципу разделения осей §2.1 Дизайна (ожидаемость — не третья сущность, а частный случай состояния «файла нет и не было»):

- `NOT_PROVIDED` — файла нет, и он **не предусматривался** при создании версии (seed/demo-генерация, программные записи без файла);
- `FILE_MISSING` — файл **предусматривался** (создавался/загружался), но сейчас недоступен (реальная потеря).

`file_expected=false` сохраняется как **вычислимое** поле API (`file_state=NOT_PROVIDED ⇒ file_expected=false`) — без новой колонки. Если владелец предпочтёт вариант A (boolean-колонка) — это опция D-A2 (§10.1), механика отображения идентична.

### 4.3 Правила

1. Backfill (W8): 6 seed-версий → `provenance=SYNTHETIC_DEMO`, `file_state=NOT_PROVIDED` (замена FILE_MISSING из §3.3 Дизайна), basis kind=SEED_DETECTION.
2. Маппинг Truth (§6.2 Дизайна): SYNTHETIC_DEMO/NOT_PROVIDED → **DEMO_COVERAGE** (не MISSING и не RECORD_ONLY). Числа по демо-проекту не меняются: verified=0, demo=3, missing=1.
3. Storage-regression (stage6): записи с `storage_key LIKE 'seed/%'` при отсутствии файла классифицируются как expected-absent (не считаются утерей в сводках).
4. Реальные документы с отсутствующими файлами **продолжают получать FILE_MISSING** (инвариант сохранён).
5. PLACEHOLDER_BACKFILL остаётся зарезервированным для явного сценария восстановления заглушек владельцем (не активируется автоматически).
6. Восстановление физических 638-байтных заглушек запрещено без явного решения; подмена блокируется read_verified (SHA заглушки ≠ SHA в БД) — без изменений к §3.3 Дизайна.

---

## 5. LINEAGE AI (п.5 обзора)

### 5.1 Смешанные источники — поуровневая оценка (уточнение правил 1–2, 6 §5.1 Дизайна)

1. Уровень `DIRECT` присваивается **персонально каждому evidence** по его собственному источнику: DIRECT допустим только при `provenance=ORIGINAL` ∧ `file_state=VERIFIED` ∧ `text_origin ∈ {TEXT_NATIVE, OCR_ENGINE, REVIEW_MANUAL}` у документа-источника этого evidence. Правило «DIRECT запрещён во всём finding, если хотя бы один источник синтетический» **заменяется** поуровневым.
2. На уровне finding: `source_provenance.documents[]` перечисляет ВСЕ источники; `synthetic_used=true` при наличии хотя бы одного синтетического/непроверенного; **смешанный анализ не маркируется как «полностью синтетический»** — флаг `mixed_sources=true` и limitation формулируются дифференцированно («вывод опирается на проверенные источники: [список]; часть источников — синтетические/непроверенные: [список]»).
3. Consequence-каскад: сущности, порождённые finding'ом (issues, tasks, risks), наследуют снапшот с той же семантикой (без усреднения).

### 5.2 Provider attribution (формализация §5.3, §13.3 Дизайна)

- Авторитетный источник provider — **только строка `ai_runs`**.
- Задачи без записи `ai_runs` → `provider=UNKNOWN`; вывод по настройкам («по умолчанию mock») запрещён в любых статусах/отчётах/UI. Для 16 из 17 исторических ai_tasks — UNKNOWN (подтверждено Дизайном).

### 5.3 Транзитивная связь findings ↔ синтетические requirements и документы (новая §5.4 Дизайна)

- В `source_provenance` добавляется блок `transitive`: `{chain: [{entity_type, entity_id, link_kind, document_id|null, version_id|null, provenance, text_origin|null}], synthetic_transitive: bool}`.
- Для RFQ-анализов: finding → requirement → `requirements.source_document_id` → версия документа (SEED_SYNTHETIC ТЗ f129f118) → `synthetic_transitive=true` с limitation «требование извлечено из синтетического документа».
- Находки без документных источников вообще (группа `efd423fe`/`730388ba`/`c77bb721`) не относятся к «синтетическим» — это группа **«вывод без документной опоры»** (limitation отдельного вида). Группировка §5.3 Дизайна сохраняется с этим уточнением.
- Транзитивная цепочка full-chain (requirements → quote_items → specification_items → PO → delivery) — обязательный тест T11 (§9).

### 5.4 Точки встраивания — без изменений к §5.2 Дизайна, дополнение: расчёт `transitive` в RFQ_ANALYZER (runners.py:85-93) и в извлечении requirements.

---

## 6. ФИНАНСОВОЕ ПОКРЫТИЕ (п.6 обзора)

### 6.1 coverage_basis обязателен для DEMO по косвенной цепочке (усиление §7.1 Дизайна)

Для каждой финансовой записи с `documentation_coverage=DEMO`, выведенным не по прямому document_id, а по косвенной цепочке, `coverage_basis` обязателен и содержит **конкретные upstream-источники**:

```
coverage_basis = {
  source_kind, source_id,
  direct: {document_id, version_id, provenance, file_state} | null,
  chain: [ {entity_type, entity_id, link_kind: FK|TEXT_REF|DOCUMENT_LINK|RULE,
            document_id|null, version_id|null, provenance, file_state, text_origin|null} ],
  rule: "<применённое правило вывода>"
}
```

### 6.2 Связь между сущностями ≠ доказательство документального подтверждения (новый инвариант)

- Наличие FK/текстовой ссылки/DOCUMENT_LINK само по себе **не** делает покрытие DEMO и тем более VERIFIED.
- DEMO по косвенной цепочке присваивается только когда цепочка **завершается документом с известным происхождением** (например ТЗ f129f118 SYNTHETIC_DEMO); каждая остановка цепочки несёт собственный документный статус.
- Цепочка, не приводящая ни к какому документу (например PO с document_id=NULL и без трассируемой документной ветки) → **MISSING** («документальной опоры нет»), а не DEMO.
- link_kind различает силу связи: FK (прямой ключ), DOCUMENT_LINK (document_links), TEXT_REF (строковая ссылка вида «ТТН 4421, поз. N»), RULE (вывод правилом). TEXT_REF слабее FK и помечается в UI соответствующим значком.

### 6.3 Неприкосновенность финансов (подтверждение п.12 обзора)

Суммы, валюты, статусы (COMMITTED/ACTUAL), финансовые бакеты, правила признания и warnings канона (REVENUE_UNPROVEN и др.) — **без изменений**. `documentation_coverage`/`coverage_basis` — аддитивные описательные поля. SUM INVARIANT (T10, §9) — сквозной acceptance-критерий W6/W8.

---

## 7. СУДЬБА SEED-СТАТУСОВ (п.7 обзора)

### 7.1 Принципы

1. Операционные статусы, выставленные seed'ом (APPROVED/CONFIRMED/RESOLVED/CHECKED/SENT…), **не являются пользовательским подтверждением** и не признаются таковым.
2. Исторические статусы **не удаляются и не сбрасываются массово**. Массовый demote запрещён.
3. Каждая сущность классифицируется **пообъектно** — реестр §8 Дизайна (A–D классы) остаётся источником классификации.
4. Для повторной проверки вводится отдельное **отображаемое состояние** (не перезапись статуса).

### 7.2 Механика RECONFIRMATION_PENDING

- Состояние **вычислимое** (без DDL): seed-установленный статус ∧ отсутствие человеко-подтверждения в авторитетных записях (`ai_feedback` с реальным user_id, approval_events, ручные действия) ⇒ UI-бейдж «Статус выставлен системой (seed); подтверждение отсутствует — требует повторной проверки».
- Снимается **только явным действием человека** через существующие UI-механизмы (feedback по finding, пересогласование/подтверждение требований, повторное утверждение акта/спеки); каждое такое действие — append-only аудит. Снятие не переписывает историю.
- Охват (по реестру §8 Дизайна, пообъектно): finding 8183ba3e (CONFIRMED seed'ом), 6 requirements (APPROVED), spec v3/v5 (APPROVED пользователем 402cf064 — но «утверждена на основе синтетического ТЗ»), ACT 80a59b3e (APPROVED), as-built 1ff8e8c1 (CHECKED), ISS-2025-0091 (RESOLVED seed'ом). По каждой — своя строка в remediation-леджере с решением.
- Seed будущего (W8): не пишет CONFIRMED/RESOLVED от имени пользователя; f_price будущих seed-генераций → DETECTED. Историческая строка f_price (CONFIRMED) сохраняется с RECONFIRMATION_PENDING (demote не выполняется — история не переписывается).

### 7.3 Отличие от provenance

RECONFIRMATION_PENDING — ось «подтверждённость человеком», ортогональная provenance/file_state; три оси могут показываться вместе (например: «Демо-документ» + «Файл не предусматривался» + «Подтверждение отсутствует»).

---

## 8. DELIVERY AUDITS (п.8 обзора)

### 8.1 Исторические строки

Существующие 5 delivery_audits (630bea95, 73ce8207, e4037723, b1f94c56, 352ff3c0) **не переписываются** (байт-инвариант, тест в §9). Они остаются историей со старой методикой.

### 8.2 Новые прогоны (W4)

Константа `document_status='OK'` (delivery_audit_service.py:320,726) заменяется вычислением: `OK` — только при документе поставки с `provenance=ORIGINAL` ∧ `file_state=VERIFIED`; `UNKNOWN` — данных для вывода нет; синтетический/непроверенный документ OK не даёт.

### 8.3 Различение исторического статуса и новой оценки

- Без DDL: в существующее JSON-поле `summary` новых аудитов добавляются ключи `audit_method="v2"`, `document_coverage` (VERIFIED|DEMO|MISSING|PENDING_REVIEW), `document_provenance`, `document_file_state`.
- Дискриминатор: отсутствие `audit_method="v2"` в summary ⇒ строка рассчитана по прежней методике → UI помечает «рассчитано по прежней методике (запись = документ)» (по образцу пометки исторических handover_checks §8.9 Дизайна).
- `document_status` (старое поле) и `document_coverage` (новая оценка) показываются раздельно; старое значение не интерпретируется в новой шкале.

---

## 9. ОБЯЗАТЕЛЬНЫЕ ТЕСТЫ (п.9 обзора) — МАТРИЦА T1–T11

Все тесты — новые регресс-наборы/кейсы, выполняются в изолированном контуре на копии БД (решение 3 §10). Никакой прогон не затрагивает прод-БД.

| ID | Тест | Ожидаемый результат | Волна |
|---|---|---|---|
| T1 | **Provenance transition audit**: серия уточнений UNKNOWN→SYNTHETIC_DEMO→(запрещённые попытки) | Каждый разрешённый переход — запись audit_logs со строгим контрактом (прежняя/новая классификация, основание, актор, время, evidence_refs); запрещённые переходы отклонены fail-closed; история полная, без удалений/перезаписей; GET provenance-history восстанавливает хронологию | W1 |
| T2 | **ORIGINAL + VERIFIED + файл удалён после проверки** → повторная верификация | file_state: VERIFIED→FILE_MISSING (аудит перехода §3.3); provenance остаётся ORIGINAL; UI: «Оригинал» + «Файл отсутствует»; историческая верификация видна в provenance-history | W2 |
| T3 | **ORIGINAL + FILE_CORRUPTED** | serve/download → 409 DOCUMENT_FILE_CORRUPTED + security_event FILE_INTEGRITY_VIOLATION; file_state=FILE_CORRUPTED; provenance=ORIGINAL не меняется; контракт 409 §10 Дизайна не нарушен | W2 |
| T4 | **SYNTHETIC_DEMO + placeholder физически присутствует** | read_verified отклоняет подмену (SHA заглушки ≠ SHA в БД) → 409; provenance остаётся SYNTHETIC_DEMO; автоматического PLACEHOLDER_BACKFILL нет | W2 |
| T5 | **SYNTHETIC_DEMO + файл отсутствует** | file_state=NOT_PROVIDED (file_expected=false); effective=SYNTHETIC_DEMO; НЕ интерпретируется как утерянный оригинал (не FILE_MISSING); в Truth — DEMO_COVERAGE | W1 |
| T6 | **Смешанный AI-анализ (ORIGINAL+VERIFIED и SYNTHETIC)** | DIRECT только у evidence на проверенном оригинале; evidence на синтетике — DERIVED; source_provenance: оба источника перечислены, synthetic_used=true, mixed_sources=true; finding НЕ помечен полностью синтетическим; limitation дифференцирован | W4 |
| T7 | **Отсутствие ai_run → provider=UNKNOWN** | Задача без строки ai_runs: provider=UNKNOWN во всех ответах API/UI; вывод по настройкам отсутствует; наличие run-строки — единственный источник атрибуции | W4 |
| T8 | **RECORD_ONLY не закрывает Project Truth** | Документ с записью, но файлом NOT_VERIFIED: verification=RECORD_ONLY; DOCUMENTATION-скоринг НЕ увеличивается; handover не READY; замкнуть Truth записью невозможно | W5 |
| T9 | **PROJECT TRUTH old/new diff** | До переключения скоринга генерируется diff-отчёт «старый vs новый» по всем проектам (артефакт для владельца); исторические handover_checks байт-неизменны; демо-проект: DOCUMENTATION 75%→0% (verified=0/4, demo=3, missing=1) | W5 |
| T10 | **Финансовый SUM INVARIANT** | Golden-JSON канона (все суммы/бакеты/статусы) до и после включения coverage — побайтово идентичен; добавлены только documentation_coverage/coverage_basis | W6 |
| T11 | **Транзитивный lineage requirements → quote_items → specification_items → PO → delivery** | Полная цепочка от 6 синтетических требований до 6 delivery_items и 5 аудитов трассируется через ТЗ-документ (SEED_SYNTHETIC); на каждом узле — происхождение/бейдж; PO-связь (TEXT_REF, specification_item_id=NULL) различима от FK; coverage_basis.chain содержит конкретные upstream-источники | W8 |

Дополнительно к матрице (наследие §12 Дизайна, не отменяется): 424-batch, security-109, api-contract-121 — базлайн после каждой волны; down-миграции M1–M3 проверяются на копии.

---

## 10. МАТРИЦА РЕШЕНИЙ ВЛАДЕЛЬЦА (п.10 обзора)

12 организационных решений обзора закрывают 12 стоп-точек §13.2 Дизайна:

| # | Решение обзора | Пункт Дизайна §13.2 | Статус | Следствие для плана |
|---|---|---|---|---|
| 1 | Архитектура C одобрена как направление с учётом Addendum | 13.2.1 | **РЕШЕНО** | W1–W8 проектируются по Дизайну+Addendum; старт — отдельное разрешение |
| 2 | Storage/Auth hardening — перенос **только в изолированную реализационную ветку** | 13.2.2 | **ИЗМЕНЕНО** (в Дизайне — cherry-pick в main) | W2 выполняется в ветке реализации (например `integration/w9-provenance`, от main@8c8bed7); мерж в main — отдельное решение (гейт G-merge) |
| 3 | M1–M3 — разработка/тестирование **только на отдельной копии БД**; производственное выполнение запрещено | 13.2.3 | **СУЖЕНО** | Миграции применяются только к копии D25 в изолированном контуре; прод-миграция вне объёма W1–W8 (гейт G-prod — отдельное решение) |
| 4 | Шесть документов — **DEMO COVERAGE**; реальные документы только как **новые версии** при получении первичных файлов | 13.2.4 | **РЕШЕНО** (вариант B) | W8: SYNTHETIC_DEMO + NOT_PROVIDED; re-upload только новой версией (ORIGINAL) по циклу версий; заглушки не восстанавливаются |
| 5 | Seed-подтверждения findings — не человеческое подтверждение | 13.2.5/8 | **РЕШЕНО** | §7 Addendum: RECONFIRMATION_PENDING, без сброса; будущий seed пишет DETECTED |
| 6 | Для verify — **отдельное право documents.verify** | 13.2.6 | **РЕШЕНО** | POST /documents/{id}/verify под documents.verify (admin/PM); право в матрице прав |
| 7 | RECORD_ONLY — **не** VERIFIED DOCUMENTATION | 13.2.7 | **РЕШЕНО** (рекомендация Дизайна принята) | DOCUMENTATION-скоринг: RECORD_ONLY не покрывает; T8 |
| 8 | Старые delivery_audits не переписывать | 13.2.9 | **РЕШЕНО** | §8 Addendum: 5 строк — история; новые — v2 с дискриминатором |
| 9 | Success-path download audit **включить** | 13.2.10 | **РЕШЕНО** | W2: каждый успешный download → audit-строка |
| 10 | Связь finding 751907c1 ↔ ISS-2025-0103 **не создавать** без доказательства | 13.2.11 | **РЕШЕНО (нет data-fix)** | Оба объекта показываются раздельно с разными происхождениями (RULE vs AI); связь — только при новом доказательстве/явном решении пользователя |
| 11 | WRITE_LOCKDOWN сохранять; исключения — отдельное согласование | 13.2.12 | **РЕШЕНО** | Allowlist (ADR вариант A) не внедряется в W2; снятие lockdown — только по отдельному согласованию (G-prod) |
| 12 | Финансовые суммы не менять | инвариант §12 | **РЕШЕНО** | SUM INVARIANT T10 сквозной |

### 10.1 Открытые опции (внутри принятых решений; не блокируют W1)

| ID | Опция | Рекомендация |
|---|---|---|
| D-A1 | Аудит provenance: audit_logs со строгим JSON-контрактом (базово) vs отдельная таблица provenance_decisions (миграция M4) | audit_logs — достаточно и без DDL |
| D-A2 | NOT_PROVIDED как значение file_state (базово) vs boolean-колонка file_expected | NOT_PROVIDED |
| D-A3 | Порядок W3 и W4 (обе зависят от W1) | W3→W4 (text_origin нужен полноте source_provenance) |

---

## 11. ПЕРЕСМОТРЕННЫЙ ПЛАН W1–W8 (зависимости, acceptance)

### 11.0 Модель ветвления и гейты (по решениям 2, 3, 11)

- Все волны выполняются **в изолированной реализационной ветке** `integration/w9-provenance` (от main@8c8bed7). main не меняется до гейта G-merge.
- Миграции M1–M3 применяются **только к копии БД** изолированного контура. Прод-БД не мигрируется в объёме W1–W8.
- Гейты: **G0** — утверждение Addendum владельцем; **G1** — явное разрешение старта W1; **G-merge** — мерж ветки в main (отдельное решение); **G-prod** — прод-миграция/снятие lockdown (отдельное решение, вне W1–W8). WRITE_LOCKDOWN сохраняется во всех контурах, где он установлен.
- Каждая волна: свой откат (down-миграция на копии/фича-флаг), регресс-базлайн (424+109+121) зелёный до перехода к следующей.

### 11.1 Зависимости

```
W1 ──┬── W2 (hardening в ветке)
     ├── W3 (text_origin) ──┐
     ├── W5 (Truth/handover)│
     └── W6 (финансы)       ├── W4 (AI/evidence, требует W1+W3)
W1..W6 ── W7 (frontend сквозной)
W1..W7 ── W8 (remediation данных + seed-фикс)
```

### W1 — Происхождение и состояние версии (M1 — на копии БД)
- **Backend:** `services/provenance.py` (classify_version_provenance, effective_classification, record_transition — единственная точка переходов, fail-closed граф §3.3); `models/documents.py`: +provenance, +provenance_basis(JSON), +file_state(5 значений incl. NOT_PROVIDED), +verified_at, +verified_sha256, +verified_source; миграция **M1** на копии БД; запрет provenance в generic CRUD write_fields.
- **API:** независимые поля §1.3; `GET /documents/{id}/provenance-history`; `POST /documents/{id}/verify` под **documents.verify** (до W2 — через reconciliation-проверку, ON_DEMAND).
- **Frontend:** PROVENANCE_LABELS в mc-format.ts; provenance-badge.tsx с двумя независимыми бейджами (§1.5).
- **Тесты:** unit-классификатор (6 seed + 224 остальных + 4 org + 7da8cc49); маппинг §1.4; T1; T5; 403 без documents.verify; отказ generic-записи provenance; down-M1.
- **Acceptance:** у 6 seed-версий после backfill-подмножества provenance=SYNTHETIC_DEMO, file_state=NOT_PROVIDED (до W8 — NULL/UNKNOWN честно); API отдаёт 6 независимых полей; история переходов append-only; прод-БД не тронута (SHA-инвариант).

### W2 — Целостность выдачи/скачивания (hardening в изолированную ветку)
- **Backend:** перенос `final-rc-code-diff.patch` (90a648b/-x, 5 файлов) в ветку реализации — **НЕ в main**; verified_source=DOWNLOAD при serve; 404→FILE_MISSING; 409→FILE_CORRUPTED + security_event; success-path download audit (решение 9).
- **Frontend:** обработка 404/409; активация бейджей FILE_MISSING/FILE_CORRUPTED.
- **Тесты:** 29 hardening + 21 isolated; **T2; T3; T4**; новый тест download-audit success-path.
- **Acceptance:** S14 (6 seed→404), S15 (повреждён→409+audit), S16/S17 без регрессий; 221 файл верифицируется, 6 seed/NOT_PROVIDED не считаются утерей; мержа в main нет.

### W3 — Происхождение текста страниц (M2 — на копии БД)
- **Backend:** +text_origin (DocumentPage); pipeline проставляет TEXT_NATIVE/OCR_ENGINE; SEED/NOT_PROVIDED-версии не репроцессить (guard); chunks metadata.text_origin; backfill-критерий seed/ (13 страниц).
- **Тесты:** расширение master_spec_w5_documents_ocr; regression_text_origin_w9; guard reprocess.
- **Acceptance:** seed-страницы = SEED_SYNTHETIC; не-seed страницы — UNKNOWN честно; reprocess seed-версий отклонён без краха.

### W4 — AI, evidence, подтверждение (M3 — на копии БД)
- **Backend:** save_finding — поуровневый DIRECT (§5.1); source_provenance+transitive (§5.3); provider-атрибуция только из ai_runs (§5.2); delivery_audit_service document_status вычисляемый + summary.audit_method="v2"/document_coverage; feedback→issue_id-связка.
- **Тесты:** **T6; T7**; байт-инвариант 5 исторических delivery_audits; regression_ai_agents_c10 расширенный.
- **Acceptance:** RFQ_ANALYZER на демо-RFQ даёт synthetic_used=true + transitive-цепочку; DIRECT запрещён на синтетике поуровнево; исторические аудиты неизменны; новые аудиты различимы (audit_method=v2).

### W5 — Project Truth и handover
- **Backend:** _documentation_status (VERIFIED_ORIGINAL | DEMO_COVERAGE | RECORD_ONLY | MISSING); RECORD_ONLY не покрывает (решение 7); NOT_PROVIDED → DEMO_COVERAGE; handover_scores на verified/demo/missing; attention/closure — потребители.
- **Тесты:** **T8; T9** (diff-отчёт — артефакт /home/sync для владельца); байт-инвариант исторических handover_checks.
- **Acceptance:** демо-проект: verified=0, demo=3, missing=1, DOCUMENTATION 0% (прогноз, подтверждается T9); READY только при demo=0 ∧ missing=0; история не тронута.

### W6 — Финансовое документальное покрытие
- **Backend:** finance_canon: documentation_coverage + coverage_basis с chain/link_kind (§6); правило худшего статуса; связь≠доказательство (§6.2); finance_api прокидывает.
- **Frontend:** бейджи покрытия (VERIFIED/DEMO/MISSING/PENDING_REVIEW) + сводка; суммы не меняются.
- **Тесты:** **T10** (golden-JSON); regression_finance_coverage_w9 (f5a4f0ac→DEMO, b77ec4a2→DEMO, 5bb72932→DEMO с полной chain, MANUAL→MISSING).
- **Acceptance:** суммы/бакеты/статусы канона байт-идентичны; coverage_basis с конкретными upstream для всех DEMO-строк.

### W7 — Frontend сквозной
- Все точки §9.2 Дизайна + двухосевые бейджи (§1.5) + RECONFIRMATION_PENDING-бейджи (§7) + пометка исторических delivery_audits/handover_checks + фильтр по provenance в реестре.
- **Acceptance:** 12+ экранов показывают обе оси независимо; статусы происхождения не смешаны с бизнес-статусами; mobile 390 без поломок; lint/tsc чисто.

### W8 — Remediation исторических сущностей и seed-фикс (изолированный контур)
- **Скрипт:** scripts/remediate_provenance_w9.py (dry-run по умолчанию; apply — по явному флагу владельца; каждая мутация — record_transition + audit; SHA-сверка таблиц вне охвата).
- **Данные:** 6 документов → SYNTHETIC_DEMO + NOT_PROVIDED + basis SEED_DETECTION (замена FILE_MISSING из Дизайна); 4 org-версии → NOT_VERIFIED, верификация при remediation → RECONCILIATION (не UPLOAD); 3 seed-evidence → DERIVED + снапшот; f_price — статус сохраняется, RECONFIRMATION_PENDING (§7.2); seed-код: make_doc с provenance-полями, DeliveryAudit future document_status=UNKNOWN, будущие findings без CONFIRMED от seed.
- **Тесты:** **T11**; regression_demo_seed_canon обновлённый; dry-run отчёт = реестр §8 Дизайна с поправками Addendum; SUM INVARIANT повторно.
- **Acceptance:** пообъектный отчёт совпадает с реестром; после apply — 6×(SYNTHETIC_DEMO+NOT_PROVIDED), ai_feedback пуст, суммы канона неизменны; старые БД — только backfill, не reseed.

---

## 12. СКВОЗНЫЕ ИНВАРИАНТЫ (дополнение §12 Дизайна)

1. **SUM INVARIANT** — ни одна сумма/бакет/статус канона не меняется (T10 сквозной).
2. **APPEND-ONLY** — handover_checks, delivery_audits (5 строк), ai_feedback, audit_logs, provenance-история не перезаписываются.
3. **ДВЕ ОСИ** — provenance и file_state никогда не агрегируются в один статус на уровне хранения/API; effective_classification — производный ярлык.
4. **НЕ ПРОВИДИРОВАТЬ** — UPLOAD задним числом запрещён; provider без run-строки = UNKNOWN; неотличимое = UNKNOWN.
5. **NOT_PROVIDED ≠ ПОТЕРЯ** — штатное отсутствие файла у seed не интерпретируется как FILE_MISSING; реальные потери — FILE_MISSING.
6. **БЕЗ МАССОВЫХ СБРОСОВ** — seed-статусы сохраняются; повторная проверка — отдельное состояние пообъектно.
7. **LOCKDOWN/КОПИИ** — все записи/миграции/скрипты — только в изолированном контуре на копиях БД до G-prod.

---

## 13. ОГРАНИЧЕНИЯ И СТОП-ТОЧКА

Настоящий Addendum — этап корректировки архитектурного документа. Подтверждается: backend/frontend не изменялись; миграции в проекте не создавались; БД не менялась; ветки/HEAD не менялись; коммитов нет; hardening не переносился; production/runtime не менялся; seed/workers не запускались; WRITE_LOCKDOWN не отключался; remediation не выполнялся.

**ОСТАНОВКА.** Реализация не начинается. Следующие шаги — только по явной воле владельца:
1. Утверждение Addendum (или возврат на доработку с замечаниями).
2. Опции D-A1/D-A2/D-A3 — при желании зафиксировать до старта.
3. G1 — разрешение старта W1 в изолированной ветке (G-merge/G-prod — последующие отдельные решения).

---

### Приложение. Артефакты и проверенные факты этой сессии

- Базовый дизайн: `/home/sync/modulcontrol-provenance-design-20261101T1810Z/MODULCONTROL-PROVENANCE-ARCHITECTURE-DESIGN-20261101.md` (SHA-256 `a54796e73f801e7063ea4e14a59e18fae4e9940a13e076c45fd0fc85b2adfaeb`); lineage_dump.json (SHA `eab00133…3a7c49`).
- Код проверен READ-ONLY: `models/documents.py` (DocumentVersion — provenance-полей нет, W1-база подтверждена), `models/system.py:154` (AuditLog: old_value/new_value JSON, actor_type, source — контракт §3.2 реализуем без DDL), `models/supply.py:56` (DeliveryAudit.summary JSON — дискриминатор audit_method реализуем без DDL).
- Git: HEAD main@8c8bed7 (не менялся); статус репозитория — без новых коммитов; прод-БД и storage не затронуты.

**КОНЕЦ ADDENDUM. Реализация не начинается — ожидание утверждения владельцем.**
