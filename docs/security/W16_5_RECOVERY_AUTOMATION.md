# W16.5 RECOVERY AUTOMATION (§4)

Дата: 2026-11-17 (UTC). Направление 4 W16.5-OWNER-GATE: единый идемпотентный
recovery entrypoint, устраняющий риск потери работоспособности после сброса
среды песочницы.
Коммит направления: `862e7b0` (ветка `w16-5-owner-gate` от recovery tip `a92f429`).

## 1. Что сделано

`scripts/recovery/w16_5_recovery_entrypoint.py` (Python 3 stdlib, без внешних
зависимостей). Все пути/порты параметризованы (CLI + env: MC_EXPECTED_BUNDLE_SHA,
MC_EXPECTED_DB_SHA, MC_RECOVERY_COMMIT). Фазы:

| Фаза | Содержание | Требование задачи |
|---|---|---|
| 0 preflight | пути; классификация ФС (rootfs/PolarFS/OSSFS/tmpfs) по `df --output=fstype` (statfs-магия; /proc/mounts ненадёжен в песочнице — FUSE-маунты вне namespace); оценка необходимого места (bundle+DB+WAL+storage ×1.5) и СТОП ДО копирования при недостатке; отказ: /tmp на rootfs, workspace на rootfs (без --allow-rootfs), пересечение с build tree (`--repo`), маркеры build tree в workspace; проверка портов | пп. 4,5,6,7,8 |
| 1 sources | SHA256 bundle (сверка с манифестом/явным ожиданием) + `git bundle verify`; SHA256 исходной БД (сверка с ожиданием); счёт storage-объектов; SHA256 storage-манифеста; опционально полный SHA-проход storage (`--verify-storage-full`) | п. 3 |
| 2 git | `git clone` из bundle в `<workspace>/repo` + fetch refs + checkout `--branch` от `--git-ref` (по умолчанию `recovery/w16-runtime-20261116`); проверка HEAD против `--recovery-commit` (по умолчанию a92f429) | п. 4 (Git) |
| 3 data | копия БД (+WAL/SHM) и storage в `<workspace>/data` — согласованное пары восстановление; source-SHA фиксируется в workspace-manifest | п. 4 (DB+Storage) |
| 4 integrity | PRAGMA integrity_check, foreign_key_check, alembic_version, счётчики orgs/users/projects/documents, наличие storage | п. 4 (integrity) |
| 5 guards | `guard:public` из восстановленного дерева (fail-closed, RC=0) | п. 4 (startup guards) |
| 6 runtime | backend uvicorn (секреты из `--secrets-file`, fail-closed: без ключей запуск невозможен, значения не выводятся) + frontend (`--frontend-mode dev|standalone`; dev поднимает bun install идемпотентно; `--skip-frontend` для backend-only) + health endpoints + управляемая остановка (`--keep-runtime`) | п. 4 (backend+frontend+health) |
| 7 report | текстовый лог + `recovery-report.json` + workspace-manifest (mode 600) | п. 4 (отчёт) |

Идемпотентность: workspace-manifest фиксирует source-SHA; повторный запуск
пропускает фазы 2/3 («уже восстановлено из того же источника»), ничего не
перезаписывает; `--fresh` — явное пересоздание.

Dry-run: `--dry-run` выполняет фазы 0,1,4 (integrity — на ИСХОДНИКЕ read-only).

## 2. Результаты тестов (disposable, PolarFS)

| Тест | Результат |
|---|---|
| Dry-run: workspace `/tmp/my-project/w16-5-recovery-ws-dryrun` | **20/20 PASS** (bundle SHA `8b3d994b…` manifest-match; DB SHA `632160348d…`; storage 232; integrity ok / FK 0 / alembic l4m5n6o7p8q0; entities 9/17/1398/227) |
| Полный прогон (backend-only): workspace `/tmp/my-project/w16-5-recovery-ws` | **29/29 PASS** (git w16-5-owner-gate@a92f429; пара БД+storage восстановлена; guard RC=0; backend health 200) |
| Идемпотентность: повторный полный прогон | **29/29 PASS**, git/data = SKIP (без повторного копирования), backend health 200 повторно |
| Frontend из workspace-repo | root 200 (10-14s) + батарея **17/17 PASS** |
| Негатив: workspace `/tmp/...` (rootfs) | **FAIL workspace-not-rootfs-tmp** (отказ до копирования) |
| Негатив: workspace внутри build tree | **FAIL workspace-not-in-build-tree** (отказ до копирования) |

## 3. Ограничения (честно)

1. Sandbox-лимит времени вызова (~600s): фаза frontend dev-режима с холодным
   `bun install` (~10 мин на fuse) не влезает в один вызов — в проверках
   использовался warm-cache/symlink node_modules; сам путь install в
   entrypoint реализован и параметризован (`--bun-cache-dir`), но
   end-to-end-холодный прогон в песочнице не уложился в лимит (свойство
   среды, не продукта).
2. `--keep-runtime` в песочнице ненадёжен: фоновые процессы переживаются
   между вызовами (свойство среды); контур поднимается/останавливается
   внутри одного вызова.
3. Классификация ФС опирается на `df --output=fstype`; в средах с другой
   номенклатурой типов новые имена будут проходить как есть (fail-open
   на НЕИЗВЕСТНЫЙ тип только для информационных полей; защитные правила
   (rootfs/tmp-запреты) применяются к известным типам).
4. /tmpmy-project (PolarFS-маунт) разрешён как workspace — это отдельная ФС,
   подтверждаемая statfs; plain /tmp (rootfs) запрещён.
