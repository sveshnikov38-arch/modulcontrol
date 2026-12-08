#!/usr/bin/env python3
"""Изолированный запуск API-e2e/smoke-наборов MODULCONTROL (FINAL HARDENING §5).

Каждый набор выполняется на СВОЁМ полностью изолированном контуре:
отдельный uvicorn-инстанс (случайный порт), временная SQLite-БД, временные
storage/offsite. Постоянная БД, живой backend :3010 и SMOKE-организация
org 6bc26831 не используются ни для чтения, ни для записи.

Фактический вывод каждой команды сохраняется в каталог артефактов
(вне рабочей БД): tests/artifacts/<stamp>/<nn>_<name>.out + _uvicorn.log,
итог — summary.json. Результаты отчёта верифицируемы по этим файлам.

Запуск:
    /home/z/.venv/bin/python3 tests/run_isolated.py \
        tests/e2e_p1_5_quote_approval_version.py [tests/... ...]
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

from isolated_backend import isolated_backend  # noqa: E402
from storage_isolation import conformance_violation  # noqa: E402 — SIH-2 скан

TESTS_DIR = BACKEND_DIR / "tests"
# SIH-1 (15.10.2026): канонический маркер изоляции storage, инъектируемый
# каждому дочернему тесту до запуска (безусловно, вместе с MC_STORAGE_DIR /
# MC_BACKUP_OFFSITE_DIR — дефолты от корня изолированного контура).
TEST_STORAGE_ROOT_ENV = "MODULCONTROL_TEST_STORAGE_ROOT"


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: run_isolated.py <tests/x.py> [...]")
        return 2
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%SZ")
    artifacts = TESTS_DIR / "artifacts" / f"{stamp}-isolated"
    artifacts.mkdir(parents=True, exist_ok=True)
    print(f"Изолированный прогон; артефакты: {artifacts}")
    print(f"Рабочая БД и живой backend :3010 не используются (изоляция FINAL HARDENING §5)")
    print(f"Изоляция storage: маркер {TEST_STORAGE_ROOT_ENV} + изолированные пути инъектируются каждому ребёнку (SIH-1/SIH-2)")
    results = []
    for idx, arg in enumerate(argv, 1):
        script = Path(arg)
        if not script.is_absolute():
            script = BACKEND_DIR / arg
        if not script.exists():
            print(f"[SKIP] {arg}: файл не найден")
            results.append({"script": arg, "status": "MISSING"})
            continue
        name = script.stem.replace("/", "_")[:60]
        out_path = artifacts / f"{idx:02d}_{name}.out"
        t0 = time.monotonic()
        status = "FAILED"
        detail = ""
        # SIH-2 (15.10.2026): pre-dispatch fail-closed скан — тестовый файл с
        # backup/maintenance-поверхностями без обязательной изоляции (гард в
        # исходнике или маркер доверенного launcher'а) НЕ диспетчеризуется:
        # subprocess/uvicorn/tempdir не создаются, фиксируется [REFUSED].
        if conformance_violation(script):
            print(f"[REFUSED] {arg}: файл затрагивает backup/maintenance-поверхности "
                  f"без обязательной изоляции (require_isolated_storage/маркер) — "
                  f"запуск не выполнялся (fail-closed, SIH-2)")
            results.append({"script": arg, "status": "REFUSED",
                            "detail": "conformance violation (SIH-2 pre-dispatch)",
                            "output": str(out_path),
                            "seconds": round(time.monotonic() - t0, 1)})
            continue
        try:
            with isolated_backend() as mc:
                env = os.environ.copy()
                # SIH-1: безусловная инъекция маркера + дефолтных изолированных
                # storage-путей каждому дочернему тесту (внутри корня контура);
                # G-1: live-разрешение MODULCONTROL_LIVE_MODE не транслируется
                # тестовым детям — переменная удаляется из env ребёнка.
                env.pop("MODULCONTROL_LIVE_MODE", None)
                # W16.5 (P1-7 env-leak guard): SSRF-обход MC_ALLOW_LOCAL_OUTBOUND
                # не наследуется из родительской оболочки — harness по умолчанию
                # ведёт себя как боевой контур (SSRF fail-closed). Тест, которому
                # обход нужен, выставляет его явно сам (w15_block_integrations.py).
                env.pop("MC_ALLOW_LOCAL_OUTBOUND", None)
                env[TEST_STORAGE_ROOT_ENV] = mc.root
                env.setdefault("MC_STORAGE_DIR", os.path.join(mc.root, "storage"))
                env.setdefault("MC_BACKUP_OFFSITE_DIR", os.path.join(mc.root, "offsite"))
                # PERSISTENCE R2 (Этап 2): durable-fallback тоже изолируется —
                # дочерние тесты, вычисляющие резолюцию через get_settings(),
                # не должны касаться production-носителя /home/sync.
                env.setdefault("MC_DURABLE_OFFSITE_DIR", os.path.join(mc.root, "durable-offsite"))
                env["MC_SMOKE_BASE"] = mc.base
                env["MC_SMOKE_HEALTH"] = mc.health
                env["MC_SMOKE_REPORT"] = str(artifacts / f"{idx:02d}_{name}_report.json")
                # Прямые чтения журналов (events/audit/снимки) — только изолированная БД
                env["MC_DB_PATH"] = mc.db_path
                with open(out_path, "w", encoding="utf-8") as out:
                    out.write(f"# isolated run: {script}\n"
                              f"# backend: {mc.base} (port {mc.port})\n"
                              f"# isolated db: {mc.db_path}\n"
                              f"# started: {datetime.now(timezone.utc).isoformat()}\n\n")
                    out.flush()
                    child = subprocess.run(
                        [sys.executable, str(script)], cwd=str(BACKEND_DIR), env=env,
                        stdout=out, stderr=subprocess.STDOUT, timeout=900)
                dur = time.monotonic() - t0
                status = "PASSED" if child.returncode == 0 else "FAILED"
                detail = f"exit={child.returncode}, {dur:.1f}s, backend log: {mc.log_path}"
        except subprocess.TimeoutExpired:
            detail = "timeout 900s"
        except Exception as exc:  # noqa: BLE001
            detail = f"harness error: {exc}"
        print(f"[{status}] {arg} — {detail}")
        print(f"        вывод: {out_path}")
        results.append({"script": arg, "status": status, "detail": detail,
                        "output": str(out_path), "seconds": round(time.monotonic() - t0, 1)})

    failed = [r for r in results if r["status"] not in ("PASSED",)]
    summary = {
        "stamp": stamp, "mode": "isolated (FINAL HARDENING §5)",
        "permanent_db_used": False,
        "artifacts_dir": str(artifacts),
        "results": results,
        "total": len(results), "passed": len(results) - len(failed), "failed": len(failed),
    }
    with open(artifacts / "summary.json", "w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=2)
    print("\n" + "=" * 72)
    print(f"ИТОГО изолированных наборов: {summary['passed']}/{summary['total']} PASSED, "
          f"failed={summary['failed']}; артефакты: {artifacts}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
