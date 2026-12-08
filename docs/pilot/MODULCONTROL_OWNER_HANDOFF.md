# MODULCONTROL — OWNER HANDOFF (пилотная версия)

Дата: 2026-11-12. Статус: **READY FOR RESTRICTED PILOT** (не production-ready).

## 1. Что передаётся

- Пилотная ветка: **`integration/w16-pilot-candidate`**
  - базис: принятый приёмкой commit `ff7d48dc828ca427a5347569266b2e14a8cc86f5`
    (w16-acceptance-final, Master Specification sign-off);
  - поверх — один пилотный commit (docs/pilot/*, worklog, .gitignore data-pilot/).
  - Рекомендуемая пилотная версия: HEAD этой ветки (см. «Коммит» ниже в отчёте сессии).
- Изолированный worktree: `/home/z/worktrees-pilot/candidate`.
- Runtime-данные пилота: `mini-services/modulcontrol-backend/data-pilot/`
  (БД = W15-снимок + миграции до `l4m5n6o7p8q0`; storage = 232 файла).
- Основная линия `main` (`a3e88f0`) не изменялась; merge НЕ выполнялся.

## 2. Как запустить пилот (кратко)

```bash
cd /home/z/worktrees-pilot/candidate/mini-services/modulcontrol-backend
DATABASE_URL=sqlite+aiosqlite:///$PWD/data-pilot/modulcontrol.db \
STORAGE_DIR=$PWD/data-pilot/storage \
MODULCONTROL_WRITE_LOCKDOWN=0 MC_KIT_AUTO_ENABLED=0 \
MODULCONTROL_SEED_DEMO_ON_START=false \
nohup bash bootstrap.sh --host 127.0.0.1 --port 3110 > /tmp/pilot-backend.log 2>&1 &
cd /home/z/worktrees-pilot/candidate
MC_BACKEND_URL=http://127.0.0.1:3110 MC_BACKEND_AUTOSTART=0 \
nohup ./node_modules/.bin/next dev -p 3100 > /tmp/pilot-frontend.log 2>&1 &
# вход: admin@modulcontrol.ru / admin12345 (демо-организация)
```
Внешний доступ: `/?XTransformPort=3100` (gateway). ВНИМАНИЕ: RAM 4 ГБ — не держите
pilot-контур и Chrome постоянно; подробности и полный runbook восстановления —
`docs/pilot/MODULCONTROL_RUNTIME_RESTORE_REPORT.md` §8.

## 3. Проверенные резервные артефакты (для независимого сохранения владельцем)

| Артефакт | Где | SHA256 |
|---|---|---|
| bundle-07 (полная история, 22 refs, пилотная линия включена) | `/home/z/my-project/public/downloads/bundle-07-acceptance-final.bundle` (HTTP 200, Content-Length 378 740 530); источник `/home/sync/w16-work/` | `6a46b4e5f35288244575bb095ff9dd5a1a60960784e1fd69d342ad54a4610cd3` |
| Манифест bundle-07 | `public/downloads/bundle-07-acceptance-final.bundle.manifest.txt` | — |
| W15 full archive (БД+storage снимок 10.11) | `/home/sync/MODULCONTROL_FULL_20261110_w15.tar.gz` | `5b53f422d3091cb266e6cd25b510c1622855a535d92bc1222d2dabac8d07010e` |
| Реестр 1105 требований | `docs/w14/MODULCONTROL_MASTER_REQUIREMENTS_REGISTRY.csv` (в репо) | — |

Recovery Drill: восстановление БД+storage из W15-архива выполнено фактически в этой
сессии (integrity ok, alembic→head, DB↔storage 221/221 ORIGINAL) — см.
`docs/pilot/MODULCONTROL_RUNTIME_RESTORE_REPORT.md`. Восстановление истории —
disposable clone из bundle-07 (приёмка 2026-11-12).

**ВАЖНО**: `/home/sync` — НЕ независимое долговременное хранилище (OSS-маунт той же
инфраструктуры; были сбросы среды #5/#6). Сохраните оба артефакта на внешний носитель.

## 4. Что работает в пилоте (проверено)

Единая линия W15+W16: все разделы UI на реальных данных W15; W16-вкладки «Холдинг»
(структура, эффективные настройки root→org) и «Отрасль» (профили, типы документов);
документы с provenance (SHA-сверка); закупки (planned_price, place-order, price_source);
поставки (приёмка, авто-приход, явный stock-in идемпотентен); склад (остатки);
финансы (канонический расчёт); Project Truth; tenant isolation (новая организация не
видит чужих данных; 401/404/403/409 fail-closed); живой сценарий проект→закупка→заказ→
поставка→stock-in→остаток. Тесты: W16 86/86, D-SI-500 14/14, регрессия w5/w8/w14e/p1_10,
w13_7 E2E 54/54 ×3 (см. `docs/pilot/MODULCONTROL_PILOT_TEST_REPORT.md`).

## 5. Что осталось заблокировано / ограничения

1. **14 EXTERNAL_BLOCKED** (runbooks: docs/w15/W15_EXTERNAL_BLOCKERS.md): Graph/Gmail/
   WebDAV/SharePoint/GDrive/OneDrive client-credentials, PostgreSQL RLS-трек, дисковая
   шифровка — требуется владелец (credentials/инфраструктура).
2. PostgreSQL-трек и независимое долговременное хранение — отдельные решения владельца.
3. security_w12 drift 9/5 — pre-existing, вне батареи; требуется отдельное решение
   (не чинился по ограничению).
4. SYNTHETIC_DEMO seed-файлы (6, демо-орг): SHA ≠ файлу, скачивание 409 — по дизайну.
5. Мобильный горизонтальный скролл на некоторых разделах (косметика).
6. RAM 4 ГБ: не запускать pilot-контур постоянно вместе с Chrome.
7. Отдельный production-воркер/scheduler не запускались в проверках (ограничения задачи).

## 6. Действия владельца для следующего этапа

1. Сохранить bundle-07 и W15-архив на внешнем носителе (см. §3) — приоритет №1.
2. Принять решение по пилоту: список пользователей/организаций, срок, допустимые данные.
3. Предоставить внешние credentials для закрытия EXTERNAL_BLOCKED (по runbooks) —
   по отдельному разрешению, на изолированном контуре.
4. Решить PostgreSQL-трек (RLS) и независимое хранение — отдельными задачами.
5. По итогам ограниченного пилота — решение о переводе реестра IMPLEMENTED→VERIFIED
   на основе новых доказательств (автоматически не выполнялось).

## 7. Документы этой сессии

- `docs/pilot/MODULCONTROL_PILOT_READINESS.md` — сводный отчёт готовности (A/B/C).
- `docs/pilot/MODULCONTROL_RUNTIME_RESTORE_REPORT.md` — восстановление БД/storage + runbook.
- `docs/pilot/MODULCONTROL_DSI500_FIX_REPORT.md` — фикс и верификация D-SI-500.
- `docs/pilot/MODULCONTROL_PILOT_TEST_REPORT.md` — реальные прогоны с exit codes и артефактами.
- `worklog.md` — запись сессии.
