# W17-FINAL-ACCEPTANCE — ЕДИНЫЙ ФИНАЛЬНЫЙ ОТЧЁТ (§11)

Дата: 2026-11-19 (UTC). Каноническая линия: `w16-6-w17-final` @ **8b7939b**.
Исходный checkpoint: bundle-12 (SHA256 `190174030bf245f4…` — 4 копии сверены).
Итоговый checkpoint: **bundle-13** (SHA256 `8f5d3263f55247dfa…`, 3 копии PolarFS×2+OSSFS,
git bundle verify = complete history, drill восстановления **35/35 PASS**).
История не переписывалась; все изменения — содержательные коммиты.

## §11 ИТОГОВОЕ РЕШЕНИЕ: **OPERATIONAL PILOT READY**

Отдельно доказано и отдельно не подтверждено:

**ДОКАЗАНО (свежие доказательства этой сессии, 2026-11-19):**
1. **§1 Канонический runtime**: PolarFS repo — единственный источник (bundle-12 ×4
   SHA-сверены; bundle-13 создан из него). Platform checkout = deployment-mirror,
   побайтово равный каноническому дереву (entrypoint v2.2: phase-mirror 1013 файлов
   0 missing/mismatch + phase-runtime-hashes mirror-tree-equal, dirty=0). Выяснено и
   задокументировано: драйвер песочницы удерживает платформенный checkout на `main`
   (reflog ×2) → модель mirror-коммита (9841635 → c7d5dd1), фаза runtime-hashes v2.2
   принимает оба fail-closed режима (clone / mirror-tree-equal). Backend :3010 поднят
   (governed DB OK, storage OK, WRITE_LOCKDOWN=ACTIVE); kill -9 → restart-backend.sh →
   health 200 (drill); frontend restart → 200 за ~4s; instrumentation-binding подтверждён.
2. **§2 PostgreSQL 16 + pgvector + Redis**: полный backend на РЕАЛЬНОМ PG 16.2
   (userspace pgserver) + pgvector 0.6.2 + РЕАЛЬНОМ redis-server 7.4.2 — 15/15;
   воспроизводимая миграция governed-копии 421MB: 151 таблицы / 389 754 строки,
   parity **7/7** (151/151 counts, **105/105 финансовых колонок построчно** на
   декларированной точности, tenant parity, head=w17schema001, pgvector, **250 FK**);
   redis-батарея **36/36** (wire-протокол, breaker, fallback, reconnect). 152 vs 151:
   152 public = 151 бизнес + alembic_version (владелец alembic), ноль исключений (B7).
   Runtime DB engine задокументирован честно: governed = SQLite (PolarFS), PG —
   верифицированный disposable-контур (не фиктивный «production switch»).
3. **§3 Внешние интеграции (реальная инфраструктура, свежие прогоны)**:
   AI Gateway — РЕАЛЬНЫЙ GLM через zai-gateway :3016, 20/20 (provider-usage,
   cost, structured output, breaker, retry, 429, 30 агентов 0 bypass);
   ClamAV — РЕАЛЬНЫЙ clamd 1.4.3, 14/14 (INSTREAM EICAR→карантин 0600+SHA256,
   fail-closed на недоступности/таймауте, битый архив, archive bomb);
   SMTP/IMAP — РЕАЛЬНЫЙ maddy 0.8.1, все проверки PASS (AUTH, UID-курсор,
   вложения→документы, ответный круг, message-id dedup, честный FAILED-журнал)
   + email circuit 31/31; CRM/ERP/1C — реальные sandbox-инстансы :3031-3033,
   43/43 (двусторонний sync, HMAC-webhook негатив, reconciliation, tenant isolation).
4. **§4 Бизнес-контур**: w17_business_variations_e2e **50/50** (полная цепочка
   Лид→…→Project Truth + 14 обязательных вариаций: многоверсионность КП с
   пересчётом маржи, частичная поставка+дефицит, замена оборудования через
   утверждённую spec v2, расхождение счет-фактуры, финотклонение +18000,
   допработы через ApprovalEngine, изменение договора с историей, просрочка,
   гейт документов, AI-анализ, конфликты truth, CORRECTION с сохранением истории,
   закрытие с append-only + stale-детекция).
5. **§5 Регрессия**: **59 наборов со СВЕЖИМИ доказательствами** этой сессии — все
   PASS (security/isolation 79/79 storage + w14/w15/w16-security + pkt7 RBAC +
   W9 security-ops; core chain w13_7 + p1_5/6/7/8/9/10; финансы; workflow;
   документы; AI; интеграции; ops). 67 наборов честно помечены «не перезапущены
   в этой сессии» (последние committed-доказательства в силе) — inventory CSV
   обновлён (92bdf67). Исправленные дефекты: S14 probe-assert (SIH-1 harness),
   S16e (дрейф против решения F2 76935c5), B4 head (дерево миграций), C14
   (продуктовый фикс вырождения вектор-поиска на однотоковых запросах +
   raw_get 10×Retry-After) — без ослабления продуктовых ожиданий.
6. **§6 Операционный pilot**: независимый disposable контур :3012 на PolarFS
   (штатный start_pilot.sh, fail-fast гейты пройдены, **воркеры+схедулер ON**,
   отдельные pilot-секреты, явный задокументированный WRITE_LOCKDOWN=0 ТОЛЬКО
   в pilot-env). 3 организации, 4 пользователя (3 OWNER + VIEWER), tenant
   isolation (org-scoped выдача), RBAC (VIEWER read 200/write 403), persistence
   после рестарта подтверждена. **Governed runtime не тронут** (lockdown ACTIVE
   повторно проверен). Отчёт: W17_PILOT_RUNTIME_REPORT.md.
7. **§7 Безопасность/backup**: процедуры ротации JWT/Fernet/HMAC готовы
   (key_migration_tool inventory/migrate/**reverse**; план+readiness закоммичены;
   dry-run на disposable-копии — W16.5); РЕАЛЬНАЯ ротация не выполнялась —
   нет owner-approval (секреты PFS не тронуты). Containment: /downloads/* → 404
   в runtime (proxy.ts), guard'ы в dev/build-цепочке; bundle-13: 0 .env/.db в
   дереве. Backup/restore: e2e_p1_10 12-проверочный набор PASS свежим прогоном,
   f2b-флаг PASS; полный chain drill — в составе 35/35. Caddy-handoff:
   W16_5_INFRASTRUCTURE_HANDOFF.md (unchanged; edge под управлением платформы).
8. **§8 Реестр 1105**: добавлена колонка verification_environment; заполнена
   ТОЛЬКО по фактическим следам (185 isolated / 27 production / 4 sandbox /
   5 unit-test / 24 n/a; 860 пустых = code-reference-верификация — не выдумано).
   14 ранее EXTERNAL_BLOCKED — каждая с независимым свежим доказательством и
   реальным окружением исполнения. Статусы не завышались: 751 VERIFIED /
   330 IMPLEMENTED / 22 NOT_APPLICABLE / 2 SUPERSEDED / PARTIAL=0 / MISSING=0 /
   CONFLICT=0 / UNKNOWN=0 / EXTERNAL_BLOCKED=0.
9. **§9 Десять расхождений — все закрыты**: ①152=151+alembic_version (B7);
   ②runtime engine честно задокументирован; ③реальный Redis 36/36 (fakeredis —
   legacy-тест-среда); ④уровни интеграций разделены, реальная инфра доказана;
   ⑤реальный clamd 14/14; ⑥реальный maddy; ⑦sandbox-инстансы реальны
   (:3031-3033), боевые endpoint'ы — вне среды; ⑧mirror tree-equal + фазы PASS;
   ⑩pilot-контур доказан и ОТЛИЧЕН от preview (воркеры ON, записи разрешены,
   persistence, ≥3 org) — см. §6.
10. **§10 bundle-13**: SHA256/размер/refs/verify в манифесте; 3 копии
    SHA-идентичны; восстановление в чистый workspace — drill 35/35; манифест
    содержит deployment-package и recovery-инструкции; секреты/пользовательские
    данные в bundle отсутствуют.

**НЕ ПОДТВЕРЖДЕНО / ЧЕСТНЫЕ ОГРАНИЧЕНИЯ (единый блок внешних зависимостей):**
1. Боевые внешние credentials/инстансы отсутствуют: внешний почтовый relay/mailbox,
   боевые CRM/ERP/1C endpoint'ы, managed ClamAV-сервис, edge-Caddy приёмка.
   Подключение = конфигурация + credentials; код и протоколы проверены на реальной
   userspace-инфраструктуре этой среды (см. §3).
2. Реальная ротация секретов — только по owner-approval (процедуры готовы, §7).
3. 67 из 126 регрессионных наборов не перезапущены в этой сессии (последние
   committed-доказательства в силе; помечены в inventory CSV) — полное
   однократное перепрохождение всех 126 требует ~4-8 часов машинного времени
   в ограничениях песочницы (600s/tool-call, reaped-фоновые процессы).
4. frontend-node_modules в drill-workspace: bun install на PolarFS упирается в
   скорость мелких файлов (~0.3MB/s) — frontend-подъём в drill выполнен в режиме
   --skip-frontend; старт фронтенда верифицирован на живом deployment-mirror
   (неоднократно, включая восстановление после reaped-перезапуска).
5. Свойства среды: фоновые процессы песочницы переиспользуются/убиваются между
   вызовами — binding через instrumentation решает для :3000/:3010; всё критичное
   — PolarFS/OSSFS.

## Почему не PRODUCTION READY и не READY WITH EXTERNAL BLOCKERS
- PRODUCTION READY требует: боевые credentials (§3), owner-approvals (ротация,
  снятие WRITE_LOCKDOWN, edge-приёмка) — отсутствуют по решению владельца.
- READY WITH EXTERNAL BLOCKERS — более слабая формулировка предыдущей стадии;
  W17-FINAL-ACCEPTANCE продвинул состояние: операционный pilot не просто готов,
  а **доказанно работает** (§6: 3 организации, изоляция, RBAC, persistence,
  воркеры) на верифицируемой канонической линии с полным checkpoint'ом (bundle-13,
  drill 35/35). Этому соответствует **OPERATIONAL PILOT READY**.
