# MODULCONTROL — W1+W2 ACCEPTANCE REPORT (G1, 2026-11-02)
## Document Provenance Core & Storage Integrity — ветка integration/w9-provenance

**Статус: W1+W2 = COMPLETE. 47/47 тестов PASS. Браузерный E2E PASS. Канонические данные побайтно неизменны.**

## 1. Реализованные функции (Addendum R2 как норматив)

W1 — Document Provenance Core:
- двойная модель document_versions.provenance × document_versions.file_state (миграция e7f8a9b0c1d2, additive, batch mode, SQLite);
- проверочные поля verified_at / verified_sha256 / verified_source / provenance_basis (JSON);
- effective_classification — вычислимое значение (R2 §2.3), НЕ замена осям; file_expected — вычислимое (R2 D-A2(a));
- единый классификатор app/services/provenance.py::classify_version_provenance() — детерминированная матрица случаев A–F (R2 §2.2);
- единственная точка записи record_transition(): fail-closed граф переходов (§3.3/§3.4), no-op skip (§3.5.1), оптимистическая конкуренция (§3.5.2), атомарные UPDATE+аудит (§3.6), полный rollback при сбое аудита (§3.7), org-сущности в аудите (§3.10);
- строгий JSON-контракт события PROVENANCE_TRANSITION (§3.1) + append-only SQLite-триггеры audit_logs_no_update/no_delete (§3.8);
- API: GET /documents/provenance-summary (RBAC+tenant), GET /documents/{id}/provenance-history, POST /documents/{id}/verify (отдельное право document.verify, default OWNER/ADMIN, verified_source=ON_DEMAND);
- RBAC: document.verify в каталоге прав; не-административные роли — default-deny;
- CRUD: provenance_enrich для GET /documents (список+карточка), provenance-поля в GET /documents/{id}/versions.

W2 — Storage Integrity & Secure Download:
- read_verified(key, expected_sha256, expected_size): потоковый SHA-256 (чанки 64KiB), сверка размера, read-only путь БЕЗ mkdir (GET-download не создаёт каталоги), StorageFileNotFound/StorageIntegrityError/StorageReadError;
- serve_file hardening: SYNTHETIC_DEMO → 409 DOCUMENT_FILE_CORRUPTED + security_event FILE_INTEGRITY_VIOLATION (R2 случай B); UNKNOWN → 403 DOCUMENT_PROVENANCE_UNKNOWN (решение владельца, ужесточение против R2 случая F — зафиксировано); FILE_MISSING → 404 (без traceback; первая потеря фиксируется переходом, случай C); SHA/size mismatch → 409 + переход FILE_CORRUPTED + FILE_INTEGRITY_VIOLATION (случай E); NOT_VERIFIED + успех → 200 + переход VERIFIED (verified_source=DOWNLOAD); успех → аудит FILE_SERVED;
- download_document: те же ворота ДО выдачи подписанной ссылки; signed URL с TTL и org/uid-привязкой (существующий механизм сохранён);
- scripts/classify_provenance_w9.py: W2-классификация, dry-run по умолчанию, --apply только на изолированной БД (гард канонического пути).

## 2. Классификация 221/6 (изолированный контур, применена через record_transition)

| Класс | Кол-во | provenance | file_state | verified_source |
|---|---|---|---|---|
| Обычные версии | 221 | ORIGINAL | VERIFIED | RECONCILIATION (verified_sha256 = фактический SHA) |
| Seed-заглушки | 6 | SYNTHETIC_DEMO | FILE_CORRUPTED | NULL (SHA заглушки — forensic-свидетельство в provenance_basis.physical_stub_sha256, НЕ в verified_sha256) |

- 227 событий PROVENANCE_TRANSITION (audit_logs: 32962 → 33189);
- исторические document_versions.sha256 (в т.ч. хеш-имени-файла у seed) НЕ изменялись (T19: 227/227 match с каноном);
- UUID внутри каждой заглушки == document_id; физический SHA каждой заглушки == архивной контрольной сумме манифеста (PHASE 0B).

## 3. Тесты (tests/w9_provenance_w1w2.py) — 47/47 PASS

T1 tenant-isolation (кросс-org 404) · T2 разрешённые переходы (3 ветки) · T3 fail-closed (→UNKNOWN, конкретное→конкретное без OWNER, NOT_PROVIDED→FILE_MISSING, →NOT_PROVIDED; owner_decision-исключение в графе) · T4 идемпотентность (no-op) · T5 append-only (триггеры UPDATE/DELETE ABORT + grep-отсутствие UPDATE/DELETE AuditLog) · T5b сбой аудита → rollback состояния (§3.7) · T6 221 ORIGINAL+VERIFIED · T7 6× SYNTHETIC_DEMO+FILE_CORRUPTED + SHA заглушки в basis · T8–T11 read_verified (success/missing/SHA/size) · T12 signed URL (403/410/403/404 cross-org) · T13 serve синтетики → 409 · T14 GET-download без side effects FS · T15 RBAC document.verify (OWNER/ADMIN — да, 5 ролей — default-deny) · T16 строгий JSON-контракт аудита · T17 миграция downgrade/upgrade · T18 SUM INVARIANT (PO-2025-0192: header 753340, позиции 763340, committed 753340; АКТ-2025-0044 502250; revenue 502250) · T19 исторические SHA сохранены · T20 фронтенд-контракт · H1–H7 живой контур :3020 под WRITE_LOCKDOWN=1 (summary 216/org-iso, 401, 409 seed, 404 cross-org, 403 WRITE_LOCKDOWN_ACTIVE на POST verify и GET files, history, enrichment реестра).

## 4. Браузерный E2E (изолированный контур: backend :3020 + Next dev :3100 → MC_BACKEND_URL)

- реестр документов: 7 строк с бейджами (1× «Оригинал/Проверен», 6× «DEMO-заглушка/Целостность нарушена»), колонка «Происхождение», баннер DEMO_PLACEHOLDER;
- карточка ORIGINAL: секция «Происхождение и целостность» — бейджи + полный подтверждённый SHA-256 + «источник проверки: RECONCILIATION»;
- карточка seed: предупреждение DEMO_PLACEHOLDER с объяснением дефекта seed-SHA;
- скачивание seed-документа → toast «Скачивание запрещено (409) / DOCUMENT_FILE_CORRUPTED» — ошибка НЕ маскируется под успех;
- скриншоты: /home/sync/modulcontrol-w9-w1w2-e2e-20261102/ (registry, 409-toast, demo-viewer).

## 5. Инварианты и неизменность

- каноническая БД: SHA-256 91bf2557efec83e2e0c8a429e32ebf526ee91f77ad9209ffe781b0009e5b49cd — НЕ изменился;
- канонический storage: 227 файлов, combined c1b660a8b271b6626e6f59b76262ac06eecd191a3eee84423b10790d9dd15981 — НЕ изменился;
- main: e4d0b6b — без W1/W2-коммитов (инцидент: авто-коммит драйвера временно поставил e44617d на main — восстановлено: main сброшен к e4d0b6b, коммит принадлежит ветке);
- финансовые суммы: значение-в-значение (T18);
- WRITE_LOCKDOWN не снимался (изолированный контур: MODULCONTROL_WRITE_LOCKDOWN=1, LIVE_MODE=0, MC_KIT_AUTO_ENABLED=0); исторический /home/sync/modulcontrol-live-runtime.env не изменялся; workers/scheduler не запускались; боевые секреты pfs не использовались в тестах (тестовый JWT-секрет изолированного контура).

## 6. Известные ограничения

1. GET /documents/files/* в реестре MUTATING_GET_PATHS → под WRITE_LOCKDOWN=1 выдача файлов блокируется кодом WRITE_LOCKDOWN_ACTIVE (403) — фиксируется как документированное поведение lockdown-контура; успешные выдачи read_verified протестированы на сервисном уровне.
2. Запрет скачивания UNKNOWN (403) — осознанное ужесточение владельца против R2 случая F (200 после сверки); в восстановленных данных UNKNOWN с файлом нет (221/6 покрывают всё).
3. RBAC-строки document.verify появятся в БД после sync_rbac (в lockdown startup не выполняется) — HTTP-RBAC проверен матрично (T15), runtime-проверка возможна после G-merge/LIVE_MODE.
4. record_transition в verify/download-путях выполняет commit внутри запроса — согласовано с R2 §3.6 (та же транзакция операции).
5. W3–W8 вне скоупа (AI lineage, Project Truth, финансы-coverage, remediation — не начинались).

## 7. Коммиты ветки

- e44617d W9 W1+W2: document provenance core + storage integrity (isolated G1) — 15 файлов: миграция M1, provenance.py, storage.py (read_verified), documents.py (3 endpoint'а + hardening download/serve), crud/resources (enrich), permissions (document.verify), models, classify-скрипт, launcher изолированного контура, тест-сьют 47/47, фронтенд (ProvenanceBadge, реестр, viewer, обработка 409/403/404/410/lockdown).

G-merge и G-prod остаются ЗАКРЫТЫМИ.
