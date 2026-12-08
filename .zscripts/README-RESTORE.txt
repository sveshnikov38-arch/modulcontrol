MODULCONTROL — ПОЛНЫЙ АРХИВ ПРОЕКТА (2026-11-12, ветка W16 pilot)
==================================================================

Состав архива (члены tar лежат ПЛОСКО, извлекать в отдельную пустую папку):

1) my-project/                        — главное рабочее дерево (main worktree, ветка main @ 8b26ae8).
   • Исключены: .git, node_modules, .next, dev.log, public/downloads/*.bundle
     (крупные артефакты перенесены в этот же архив отдельно, см. ниже).
   • Каталоги-заглушки с README-LOCATION.txt: offsite-backups/, download/,
     log-archive/, mini-services/modulcontrol-backend/DATA-W12-LOCATION.txt —
     исходные данные вынесены с rootfs и включены в архив отдельно (п.4).

2) candidate/                         — рабочее дерево ПИЛОТНОЙ ЛИНИИ
                                        (worktree ветки integration/w16-pilot-candidate @ 845762f).
   • candidate/mini-services/modulcontrol-backend/data-pilot/ — восстановленная
     изолированная среда пилота (W15 DB + storage).
   • Исключены: .git (указатель worktree), node_modules, .next, дубликаты
     offsite-backups/download/log-archive/data-w12 (есть в п.1/п.4).

3) bundle-08-full-project.bundle      — ПОЛНАЯ git-история ВСЕХ веток (git bundle, 722 МБ):
                                        main, integration/w16-pilot-candidate,
                                        w16-acceptance-final (ff7d48d), w16-acceptance-fix,
                                        w5-*, bundle-c14/*, witness/* и др.
                                        Проверка: git bundle verify (records a complete history).

4) Исторические данные (перенесены с rootfs на /home/sync 2026-11-12, включены целиком):
   • offsite-backups/   — 2 копии БД от 2026-10-22 (286M + 290M) + manifests
   • data-w12/          — замороженные данные W12 (modulcontrol-w12.db + storage, 388M)
   • download/          — recovery-архивы 2026-10-09, презентация pptx, слайды
   • log-archive/       — архив логов

5) MODULCONTROL_FULL_20261110_w15.tar.gz — полный архив W15 (БД + storage),
   SHA256 = 5b53f422d3091cb266e6cd25b510c1622855a535d92bc1222d2dabac8d07010e (проверен).
   Рядом манифест: MODULCONTROL_FULL_20261110_w15.tar.gz.manifest.txt

6) SHA256SUMS.txt — контрольные суммы ключевых файлов; README-RESTORE.txt — этот файл.

КАК ВОССТАНОВИТЬ КОД (после распаковки архива в папку restore/):

   cd restore
   git clone bundle-08-full-project.bundle my-project
   cd my-project
   # рекомендованная пилотная версия:
   git checkout integration/w16-pilot-candidate
   # либо основная линия:
   # git checkout main
   bun install

   # (опционально) готовые данные изолированного рантайма пилота:
   cp -a ../candidate/mini-services/modulcontrol-backend/data-pilot \
         mini-services/modulcontrol-backend/data

   # (опционально) история W15: распаковать MODULCONTROL_FULL_20261110_w15.tar.gz
   # и восстановить БД/storage согласно его манифесту.

ПРИМЕЧАНИЯ:
   • git worktree-метаданные в bundle ссылаются на пути песочницы; на новой машине
     выполните при необходимости: git worktree prune (влияния на данные нет).
   • backend mini-service (порт 3010) запускается fail-closed: требует существующий
     data/modulcontrol.db (см. bootstrap.sh) — используйте data-pilot или W15-архив.
   • Файлы отдаются также по HTTP (см. страницу /downloads/index.html приложения).
   • bundle-07-acceptance-final.bundle (артефакт приёмки W16, раздел 6) доступен
     отдельно по ссылке /downloads/bundle-07-acceptance-final.bundle и сохранён в
     /home/sync/w16-work/; его содержимое полностью входит в bundle-08.
