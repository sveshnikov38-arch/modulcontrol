# MODULCONTROL — TRACEABILITY МАТРИЦА СООТВЕТСТВИЯ ТЗ (СВОДНАЯ)

**Дата:** 2026-10-17 · **trace:** 1a149bb5e527a2b1 · **Статус:** финальный артефакт мастер-аудита · **Режим:** read-only (код/БД не изменялись, тесты не запускались)

## 1. Назначение

Настоящий документ — сводная точка входа к полной матрице соответствия MODULCONTROL первоначальному ТЗ «VERNO» и согласованным дополнениям. Полные записи матрицы (14 полей на REQ, форматы из задания владельца §3) находятся в секторных файлах `docs/audit-work/`; здесь — консолидация статусов всех 345 требований и навигация.

## 2. Корпус требований

| Источник | Файл | REQ | Категория |
|---|---|---|---|
| ТЗ «VERNO», Части 1–9 (строки 1–19189) | `upload/TZ_MODULCONTROL.txt` | REQ-001…REQ-184 | ORIG (первоначальное ТЗ) |
| ТЗ «VERNO», Части 10–14 (строки 19192–29177) | `upload/TZ_MODULCONTROL.txt` | REQ-185…REQ-264 | ORIG |
| Продукт-контракт + пилотный пакет + ROADMAP_RECONCILIATION §12–19 | `docs/MODULCONTROL_PRODUCT_CONTRACT.md`, `docs/PILOT_*.md`, `docs/ROADMAP_RECONCILIATION.md` | REQ-A001…REQ-A051 | ADD (согласованные дополнения) |
| MASTER RECOVERY задание 16.10 + G1-отчёты + P0 hardening | `upload/Pasted Content_…txt`, `docs/MODULCONTROL_G1_*`, `docs/P0_INTEGRITY_HARDENING_2026-10-15.md` | REQ-T001…REQ-T030 | TECH (защитные/технические) |

Каталоги формулировок: `docs/audit-work/01_requirements_catalog.md` (REQ-001…184), `01b_requirements_catalog_part2.md` (185…264), `01c_requirements_addendum.md` (A/T + противоречия версий). Реконструкции помечены в каталогах отдельно от оригиналов.

## 3. Консолидированная статистика (345 REQ, состояние 17.10.2026)

| Статус | Кол-во | Доля | Смысл |
|---|---|---|---|
| IMPLEMENTED | **145** | 42,0% | Есть достаточные доказательства работоспособности (связка UI→API→логика→БД или чисто backend-природа REQ) |
| PARTIAL | **188** | 54,5% | Реализована часть функции/сценария/критериев; конкретный недостаток — в записи матрицы и backlog |
| CONFLICT | **2** | 0,6% | REQ-084 (PostgreSQL vs SQLite — зафиксированное PILOT RESTRICTED), REQ-A021 («запрет нового кода» vs практика решений владельца) |
| NOT VERIFIED | **10** | 2,9% | Доказательств недостаточно (пилотные/процессные правила, проверяемые только эксплуатацией) |
| MISSING | **0** | 0% | Полностью отсутствующих требований нет |
| **Итого** | **345** | 100% | |

**Метод консолидации:** статусы собраны скриптом из полных записей и сводных таблиц секторов в порядке приоритета 04 → 05 → 06 → 09 → 10 (первый найденный статус фиксируется); межматричные расхождения по одному REQ разрешены по более строгой оценке (зафиксировано в backlog §6.2). Тестовые статусы — только по зафиксированным источникам (прогоны в аудите запрещены).

## 4. Секторные матрицы (полные записи)

| Файл | Сектор | Записей | Итог сектора |
|---|---|---|---|
| `docs/audit-work/04_traceability_commercial_finance.md` | CRM, RFQ/КП, финансы/маржа | 48 | 28 IMP / 20 PARTIAL |
| `docs/audit-work/05_traceability_execution_procurement.md` | Проекты, договоры, закупки, поставки | 55 | 30 IMP / 24 PARTIAL / 1 NV |
| `docs/audit-work/06_traceability_truth_ai_platform.md` | Truth, закрытие, AI, UI, платформа | 142 | 65 IMP / 74 PARTIAL / 1 CONFLICT / 2 NV |
| `docs/audit-work/09_traceability_platform_delta.md` | Дельта: Части 3–14 ТЗ + перекрытия | 187 | 68 IMP / 108 PARTIAL / 2 CONFLICT / 9 NV |
| `docs/audit-work/10_traceability_addendum_delta.md` | Дельта ADD/TECH | 53 | 36 IMP / 8 PARTIAL / 9 NV |

Дополнительные материалы: `02_backend_architecture.md` (128 моделей = 128 таблиц БД, ≈393 маршрута API, 36 сервисов, 18 AI-агентов), `03_frontend_architecture.md` (SPA, 15 разделов, ~190 API-вызовов), `07_end_to_end_processes.md` (5 цепочек), `08_tests_and_defects.md` (32 набора тестов, DEF-001…DEF-031).

## 5. Сводная таблица статусов (345 REQ)

Обозначения: IMP = IMPLEMENTED, PART = PARTIAL, MISS = MISSING, CONFL = CONFLICT, NV = NOT VERIFIED.

**ADD 0–24:** REQ-A001 IMP · REQ-A002 PART · REQ-A003 IMP · REQ-A004 PART · REQ-A005 IMP · REQ-A006 IMP · REQ-A007 IMP · REQ-A008 IMP · REQ-A009 PART · REQ-A010 PART · REQ-A011 IMP · REQ-A012 IMP · REQ-A013 IMP · REQ-A014 NV · REQ-A015 PART · REQ-A016 PART · REQ-A017 IMP · REQ-A018 IMP · REQ-A019 IMP · REQ-A020 IMP · REQ-A021 CONFL · REQ-A022 NV · REQ-A023 PART · REQ-A024 NV

**ADD 25–49:** REQ-A025 NV · REQ-A026 NV · REQ-A027 NV · REQ-A028 PART · REQ-A029 PART · REQ-A030 IMP · REQ-A031 NV · REQ-A032 PART · REQ-A033 PART · REQ-A034 NV · REQ-A035 PART · REQ-A036 PART · REQ-A037 NV · REQ-A038 IMP · REQ-A039 IMP · REQ-A040 IMP · REQ-A041 IMP · REQ-A042 IMP · REQ-A043 IMP · REQ-A044 IMP · REQ-A045 IMP · REQ-A046 PART · REQ-A047 IMP · REQ-A048 IMP · REQ-A049 IMP

**ADD 50–74:** REQ-A050 IMP · REQ-A051 IMP

**ТЗ 0–24:** REQ-001 PART · REQ-002 IMP · REQ-003 PART · REQ-004 PART · REQ-005 PART · REQ-006 IMP · REQ-007 PART · REQ-008 PART · REQ-009 PART · REQ-010 IMP · REQ-011 IMP · REQ-012 IMP · REQ-013 IMP · REQ-014 PART · REQ-015 IMP · REQ-016 IMP · REQ-017 IMP · REQ-018 PART · REQ-019 PART · REQ-020 PART · REQ-021 IMP · REQ-022 PART · REQ-023 PART · REQ-024 PART

**ТЗ 25–49:** REQ-025 IMP · REQ-026 IMP · REQ-027 PART · REQ-028 PART · REQ-029 PART · REQ-030 PART · REQ-031 PART · REQ-032 PART · REQ-033 IMP · REQ-034 IMP · REQ-035 PART · REQ-036 IMP · REQ-037 IMP · REQ-038 PART · REQ-039 IMP · REQ-040 PART · REQ-041 IMP · REQ-042 PART · REQ-043 PART · REQ-044 IMP · REQ-045 IMP · REQ-046 IMP · REQ-047 PART · REQ-048 PART · REQ-049 PART

**ТЗ 50–74:** REQ-050 PART · REQ-051 IMP · REQ-052 IMP · REQ-053 IMP · REQ-054 IMP · REQ-055 PART · REQ-056 PART · REQ-057 PART · REQ-058 **VERIFIED** · REQ-059 IMP · REQ-060 IMP · REQ-061 PART · REQ-062 PART · REQ-063 IMP · REQ-064 PART · REQ-065 PART · REQ-066 IMP · REQ-067 PART · REQ-068 PART · REQ-069 PART · REQ-070 PART · REQ-071 PART · REQ-072 PART · REQ-073 PART · REQ-074 PART

**ТЗ 75–99:** REQ-075 PART · REQ-076 PART · REQ-077 PART · REQ-078 PART · REQ-079 PART · REQ-080 PART · REQ-081 IMP · REQ-082 PART · REQ-083 PART · REQ-084 CONFL · REQ-085 PART · REQ-086 IMP · REQ-087 IMP · REQ-088 IMP · REQ-089 IMP · REQ-090 PART · REQ-091 IMP · REQ-092 PART · REQ-093 PART · REQ-094 IMP · REQ-095 IMP · REQ-096 IMP · REQ-097 PART · REQ-098 PART · REQ-099 PART

**ТЗ 100–124:** REQ-100 PART · REQ-101 PART · REQ-102 PART · REQ-103 PART · REQ-104 PART · REQ-105 PART · REQ-106 IMP · REQ-107 PART · REQ-108 PART · REQ-109 PART · REQ-110 NV · REQ-111 PART · REQ-112 IMP · REQ-113 IMP · REQ-114 IMP · REQ-115 IMP · REQ-116 IMP · REQ-117 IMP · REQ-118 IMP · REQ-119 IMP · REQ-120 PART · REQ-121 IMP · REQ-122 IMP · REQ-123 IMP · REQ-124 IMP

**ТЗ 125–149:** REQ-125 IMP · REQ-126 PART · REQ-127 PART · REQ-128 IMP · REQ-129 IMP · REQ-130 IMP · REQ-131 IMP · REQ-132 IMP · REQ-133 IMP · REQ-134 PART · REQ-135 IMP · REQ-136 IMP · REQ-137 IMP · REQ-138 IMP · REQ-139 PART · REQ-140 PART · REQ-141 IMP · REQ-142 PART · REQ-143 PART · REQ-144 IMP · REQ-145 PART · REQ-146 IMP · REQ-147 IMP · REQ-148 IMP · REQ-149 PART

**ТЗ 150–174:** REQ-150 PART · REQ-151 PART · REQ-152 PART · REQ-153 PART · REQ-154 PART · REQ-155 IMP · REQ-156 IMP · REQ-157 PART · REQ-158 PART · REQ-159 PART · REQ-160 PART · REQ-161 PART · REQ-162 PART · REQ-163 PART · REQ-164 PART · REQ-165 PART · REQ-166 PART · REQ-167 PART · REQ-168 PART · REQ-169 PART · REQ-170 PART · REQ-171 PART · REQ-172 PART · REQ-173 PART · REQ-174 PART

**ТЗ 175–199:** REQ-175 PART · REQ-176 PART · REQ-177 IMP · REQ-178 PART · REQ-179 PART · REQ-180 PART · REQ-181 IMP · REQ-182 PART · REQ-183 PART · REQ-184 PART · REQ-185 IMP · REQ-186 IMP · REQ-187 PART · REQ-188 PART · REQ-189 IMP · REQ-190 PART · REQ-191 IMP · REQ-192 PART · REQ-193 IMP · REQ-194 PART · REQ-195 PART · REQ-196 **VERIFIED** · REQ-197 **VERIFIED** · REQ-198 IMP · REQ-199 PART

**ТЗ 200–224:** REQ-200 IMP · REQ-201 PART · REQ-202 IMP · REQ-203 PART · REQ-204 IMP · REQ-205 **VERIFIED** · REQ-206 PART · REQ-207 IMP · REQ-208 PART · REQ-209 IMP · REQ-210 PART · REQ-211 PART · REQ-212 PART · REQ-213 PART · REQ-214 PART · REQ-215 IMP · REQ-216 PART · REQ-217 PART · REQ-218 PART · REQ-219 PART · REQ-220 PART · REQ-221 PART · REQ-222 IMP · REQ-223 PART · REQ-224 IMP

**ТЗ 225–249:** REQ-225 PART · REQ-226 PART · REQ-227 PART · REQ-228 PART · REQ-229 PART · REQ-230 PART · REQ-231 PART · REQ-232 PART · REQ-233 PART · REQ-234 IMP · REQ-235 PART · REQ-236 PART · REQ-237 PART · REQ-238 PART · REQ-239 PART · REQ-240 PART · REQ-241 PART · REQ-242 PART · REQ-243 PART · REQ-244 PART · REQ-245 PART · REQ-246 IMP · REQ-247 PART · REQ-248 PART · REQ-249 PART

**ТЗ 250–274:** REQ-250 PART · REQ-251 PART · REQ-252 PART · REQ-253 PART · REQ-254 PART · REQ-255 PART · REQ-256 PART · REQ-257 PART · REQ-258 PART · REQ-259 PART · REQ-260 PART · REQ-261 PART · REQ-262 PART · REQ-263 PART · REQ-264 PART

**TECH 0–24:** REQ-T001 IMP · REQ-T002 IMP · REQ-T003 IMP · REQ-T004 IMP · REQ-T005 IMP · REQ-T006 IMP · REQ-T007 IMP · REQ-T008 IMP · REQ-T009 IMP · REQ-T010 IMP · REQ-T011 IMP · REQ-T012 IMP · REQ-T013 IMP · REQ-T014 IMP · REQ-T015 IMP · REQ-T016 IMP · REQ-T017 IMP · REQ-T018 IMP · REQ-T019 IMP · REQ-T020 IMP · REQ-T021 IMP · REQ-T022 IMP · REQ-T023 IMP · REQ-T024 IMP

**TECH 25–49:** REQ-T025 IMP · REQ-T026 IMP · REQ-T027 IMP · REQ-T028 IMP · REQ-T029 IMP · REQ-T030 IMP


## 6. Требования со статусами, требующими решения владельца

- **REQ-084 CONFLICT** — ТЗ: «PostgreSQL — главный источник истины»; продукт-контракт/пилот: SQLite, «PostgreSQL NOT SUPPORTED» (согласованное сужение). Требуется: подтвердить сужение или поставить PostgreSQL-трек в план (roadmap: этап E, срез DR+PostgreSQL-трек).
- **REQ-A021 CONFLICT** — продукт-контракт: «запрет нового кода»; фактически действует режим «изменения по явному решению владельца». Требуется формализация режима разработки.
- **NOT VERIFIED (10):** REQ-A014, REQ-A022, REQ-A024, REQ-A025, REQ-A026, REQ-A027, REQ-A034, REQ-A035(?), REQ-110, REQ-A016 — пилотные и процессные правила (контрольный прогон ролей, базлайн M1–M17, «4 вопроса», Feature Gate и т.п.), проверяемые только эксплуатацией. Минимальные безопасные проверки — в `07_end_to_end_processes.md` (6 ro-GET-тестов) и backlog GAP-056.
- **Противоречия версий ТЗ/документов (7)** — каталогизированы в `01c_requirements_addendum.md` §4 (IN_TRANSIT vs EXPECTED, as-built approval-поля, 114 vs 108 прав, open_shortages-семантика, сумма акта и др.).

## 7. Связь с другими финальными документами

- `docs/MODULCONTROL_MASTER_PRODUCT_AUDIT_2026-10-17.md` — сводный отчёт (12 разделов).
- `docs/MODULCONTROL_MISSING_FUNCTIONALITY_BACKLOG_2026-10-17.md` — 80 позиций GAP (категории А–Ж), полное покрытие 188 PARTIAL + 2 CONFLICT + 10 NV + DEF + техдолг + НФТ.
- `docs/MODULCONTROL_IMPLEMENTATION_ROADMAP_2026-10-17.md` — 45 срезов по этапам A–F, критический путь, план отладки, 19 вопросов владельцу.

## 8. Оговорки

1. Статусы фиксируют состояние дерева кода и БД на 17.10.2026 (после G-1 реактивации, checkpoint 634585cb…).
2. «PASS (reported)» — результаты из worklog/docs; самостоятельные прогоны запрещены режимом аудита.
3. Реконструированные формулировки (не оригинал ТЗ) помечены в каталоге 01c.
4. Полный аудит достоверности — по ссылкам в каждой записи секторных матриц (путь:строки).

## 9. Ревизия R2 (17.10.2026, Wave 1, trace 1a14a8adbdd41619) — исправление пробелов покрытия

Decision gate (trace 1a14a6df9aead4a9, §2–3) установил: REQ-042 не покрыт нигде, ещё 7 не-IMP REQ отсутствовали в сводной таблице backlog §4.1 при фактическом покрытии телами GAP/roadmap. Исправления внесены в backlog (ревизия R2: §4.1, §4.2, §4.3, GAP-081); настоящая матрица дополняется следующим (статусы в §5 не менялись — изменений оценки реализации нет, только фиксация связей):

| REQ | Статус | Связь (явная, R2) | Основание |
|---|---|---|---|
| REQ-099 | PART | GAP-077 (+GAP-076) | «Daily backup + PITR + версионирование» — тело GAP-077 |
| REQ-160 | PART | GAP-059 | аналитические агенты — тело GAP-059 |
| REQ-161 | PART | GAP-059 | интегральные агенты — тело GAP-059 |
| REQ-163 | PART | GAP-061 (+roadmap C-10) | в REQ-списке C-10 и теле GAP-061 [в части] |
| REQ-174 | PART | roadmap C-11 | «External API Gateway» — roadmap строки 215/515 |
| REQ-227 | PART | GAP-061 | «evaluation» — тело GAP-061 |
| REQ-A002 | PART | roadmap D-1 | «P1 „цепочка без разрывов"» — roadmap строки 263/522; из §4.2 backlog удалён (PARTIAL ≠ IMP) |
| REQ-042 | PART | **GAP-081 (техническое открытие)** | формулировка не восстановима (каталог 01/01b утрачен при пересоздании 17.10; схема нумерации из якорей однозначно не реконструируется — попытки задокументированы в GAP-081); формулировка НЕ выдумывалась; покрытие 345/345 без восстановления формулировки не декларируется |

Действие для REQ-042 (GAP-081): реконструкция фрагмента каталога REQ-025…049 перечтением Части 2 ТЗ (`upload/TZ_MODULCONTROL.txt`, SHA-256 3953304d…, цел) методом аудита либо предоставление владельцем сохранившейся копии каталога; затем — определение покрытия. Срезы Wave 1 от REQ-042 не зависят.

---

## Корректировки статусов после мастер-аудита (доказательные, по срезам)

Формат: REQ · прежний статус → новый статус · срез · доказательства. Статусы — только из словаря IMPLEMENTED (IMP) / PARTIAL (PART) / MISSING / CONFLICT / VERIFIED.

### Срез C-4 (2026-10-23, отчёт docs/MODULCONTROL_C4_APPROVAL_SLA_REPORT_2026-10-23.md)

| REQ | Прежний → новый | Доказательства (проверяемые) |
|---|---|---|
| REQ-196 (полосы согласования) | PART → **VERIFIED** | Набор `regression_approval_lanes_w24` 73/73 (полосы 25/18/10 ТЗ 10.26, журнал margin_checks.band, Guard не ослаблен); очередь «Мои согласования» в UI (W3-UI, патч 0003) с полосой/due_at/кнопками+причиной; E2E read-only C-4 (артефакты tests/artifacts/c4-e2e-20261023/); изолированный прогон 20261023-121911Z |
| REQ-205 (Approval Engine: очередь, заявки, шаги, решения) | PART → **VERIFIED** | W2-4: CR привязан к движку (submit → ApprovalRequest/Steps); сцены 7–8 набора w24 (решение → CR APPROVED/REJECTED + approved_by + событие + audit; обход прямым /approve → 409; PARALLEL/SEQUENTIAL по настройке ТЗ 10.55/25 ч.2); набор C-4 `regression_approvals_sla_c4` 53/53 (S1–S10); уведомления APPROVAL_REQUESTED/DECIDED — `approval_events_w13` 15/15 |
| REQ-058 (последовательное/параллельное согласование CR) | PART → **VERIFIED** | Та же доказательная база: сцена 8 w24 (PARALLEL: все шаги CURRENT, одно одобрение не завершает, один REJECT отклоняет; SEQUENTIAL возврат) + S1/S6 набора C-4 (due_at из approval_sla_hours) |
| REQ-197 (Contract Workflow) | IMP → **VERIFIED** | Повторный прогон набора C-3 91/91 в изоляции (артефакт 20261023-121911Z: T1–T3 переходы по машине CONTRACT, T14 allowed_transitions UI-контракт) + E2E C-3 (диалоги переходов строго из машины backend). Исправлена запись гибридного статуса «IMP (VERIFIED)» из отчёта C-3 |

Осталось вне VERIFIED по согласованиям (не входит в критерии приёмки C-4, решения владельца):
- **REQ-A029 (карта особых прав)** — остаётся PART: решение владельца В15/Q13 (ревизия матрицы прав «114 vs 108») не принято; без него карта не фиксируется (не угадывается).
- **REQ-A030 / REQ-211 (политика хвостов SLA / Business Calendar)** — остаются PART: планировщик эскалаций работает по фактическому due_at (набор C-4 S7: эскалация + дедуп 24 ч + повторное уведомление после окна), но календарь рабочих дней и data-fix 404 legacy-PENDING («хвосты», Q8) — решения владельца, вне C-4.
