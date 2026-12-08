#!/usr/bin/env python3
"""CLI reconciliation storage-сирот (REBUILD W2-12D Этап C; RECREATED, аудит F2-1).

РЕЖИМ ПО УМОЛЧАНИЮ — DRY-RUN: только сканирование и отчёт, файлы не удаляются.

Удаляющий режим (--apply):
- отказывает в рабочем контуре ДО удаления файлов (F2-1): удаление разрешено
  только в технически верифицированном изолированном тестовом контуре
  (MODULCONTROL_TEST_STORAGE_ROOT; каталог storage и файл БД — строго внутри
  корня; проверка фактических путей при каждом запуске);
- декларативные флаги («обслуживание», «offline», «тихое окно», проверка
  портов) ОТСУТСТВУЮТ ПОЛНОСТЬЮ — TCP-порты/тихое окно/отсутствие RUNNING
  jobs не доказывают остановку всех писателей, потому не используются ни как
  условие разрешения, ни как обход; обнаружение RUNNING jobs при --apply —
  дополнительный ЗАПРЕТ (сомнительные условия → отказ);
- ошибки удаления и все кандидаты попадают в отчёт (stdout и/или --report JSON).

Exit codes: 0 — успех; 1 — завершено с ошибками удаления; 2 — отказ/fail-closed
(до удаления чего-либо); 3 — ошибка использования CLI.

Примеры:
    python3 scripts/reconcile_storage_orphans.py                        # dry-run
    python3 scripts/reconcile_storage_orphans.py --report r.json       # dry-run + JSON
    python3 scripts/reconcile_storage_orphans.py --apply               # только изолированный контур
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.services.storage_reconciliation import (  # noqa: E402
    ReconciliationRefused,
    run_reconciliation,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="reconcile_storage_orphans",
        description="Reconciliation storage-сирот. Dry-run по умолчанию; --apply только "
                    "в технически верифицированном изолированном контуре (F2-1). "
                    "Декларативные флаги offline/maintenance отсутствуют намеренно.")
    parser.add_argument("--apply", action="store_true",
                        help="удаляющий режим (по умолчанию ВЫКЛЮЧЕН — dry-run); "
                             "в рабочем контуре отказывает до удаления")
    parser.add_argument("--organization-id", default=None,
                        help="ограничить область организацией (без него — вся БД)")
    parser.add_argument("--report", default=None, help="путь к JSON-отчёту")
    args = parser.parse_args()

    async def _run() -> int:
        try:
            report = await run_reconciliation(
                apply=args.apply, organization_id=args.organization_id,
                report_path=args.report)
        except ReconciliationRefused as refused:
            print(f"[REFUSED] --apply отклонён ДО удаления: {refused}", file=sys.stderr)
            if args.report:
                Path(args.report).write_text(json.dumps({
                    "mode": "REFUSED", "reason": str(refused)}), encoding="utf-8")
            return 2
        except Exception as scan_exc:  # noqa: BLE001 — fail-closed: сбой сканирования/БД не удаляет файлы
            print(f"[REFUSED] сбой выполнения (fail-closed, ничего не удалено): "
                  f"{type(scan_exc).__name__}: {scan_exc}", file=sys.stderr)
            return 2
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=1))
        if args.report:
            print(f"[REPORT] {args.report}")
        return 1 if report.errors else 0

    try:
        return asyncio.run(_run())
    except KeyboardInterrupt:
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
