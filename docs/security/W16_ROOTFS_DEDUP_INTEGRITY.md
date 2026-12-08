# W16 ROOTFS DEDUP INTEGRITY

Дата: 2026-11-16. Полная пофайловая проверка целостности 7 директорий, удалённых
из rootfs при восстановлении места (копии остались на PolarFS `/tmp/my-project`).

## 1. Метод

Для каждой директории построен полный per-file манифест PolarFS-копии:
`путь | размер | SHA256 | тип | права` + симлинки. Сверка с внутренними
манифестами (`*.db.manifest.json`, `SHA256SUMS.txt`) и с OSSFS-эквивалентами.
Артефакты: `/home/z/security-evidence-w16/s5-dedup-verification/`
(включены в preservation-пакет).

## 2. Результаты по директориям

| Директория | Файлов PolarFS | Сверка | Статус |
|---|---|---|---|
| `offsite-backups` | 291 | 29 DB-файлов против их `.db.manifest.json` (SHA256) | **29/29 OK** |
| `mc-final-hardened-rc-20261031T0309Z` | 56 | против `SHA256SUMS.txt` + OSSFS-копия (56 файлов) | **55/56 OK; 1 расхождение** (см. §3) |
| `mc-full-recovery-20261030T1730Z` | 820 | 2 DB-манифеста в `rc-tree-extract/offsite-backups/` | **2/2 OK** |
| `archive-staging` | 239 | манифестов нет; зафиксирован self-consistent baseline | baseline |
| `mc-recovery-20261029` | 199 | манифестов нет; baseline | baseline |
| `download` | 20 | манифестов нет; baseline | baseline |
| `log-archive` | 2 | манифестов нет; baseline | baseline |

Дополнительно: удалённые rootfs-копии были строгими подмножествами PolarFS
(0 уникальных файлов; проверка comm по path+size) и/или байт-идентичны
(4 директории: полный per-file diff + SHA256 двух крупнейших файлов) —
предыдущая верификация подтверждена. Полярные копии НЕ изменялись и НЕ удалялись.

## 3. Обнаруженное расхождение и восстановление

`mc-final-hardened-rc-20261031T0309Z/final-hardened-rc.bundle`:
- **PolarFS: 67 108 864 B (ровно 64 MiB — артефакт обрыва записи), SHA256
  `509a2e33…` — НЕ совпадает с авторитарным манифестом.**
- **OSSFS: 109 655 513 B, SHA256 `28dc5c7d…` — совпадает с манифестом.**
- `SHA256SUMS.txt` идентичен в обоих хранилищах и задаёт для
  `final-hardened-rc.bundle` ожидаемый SHA256 `28dc5c7d…` (замечание: по
  манифесту этот бандл байт-идентичен `final-hardened-rc-with-history.bundle` —
  так записано владельцем).
- Действие: корректная версия восстановлена из OSSFS в ОТДЕЛЬНУЮ
  recovery-директорию `/home/z/w16-recovery-restore-20261116/
  mc-final-hardened-rc-20261116/` (700): SHA подтверждён `28dc5c7d…`,
  `git bundle verify` = «records a complete history». Действующие файлы не
  перезаписывались, PolarFS-источник обрыва НЕ удалялся и НЕ изменялся.

## 4. Рекомендации владельцу

- Переписать PolarFS-копию `final-hardened-rc.bundle` с корректной версии
  (или пометить как битую) — операция владельца, вне скоупа.
- Для директорий без внутренних манифестов (archive-staging, mc-recovery,
  download, log-archive) — canonical baseline теперь: полный per-file SHA256 в
  evidence (s5-dedup-verification/*.polarfs-manifest.txt) + preservation-пакет.
