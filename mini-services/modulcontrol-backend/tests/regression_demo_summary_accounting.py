#!/usr/bin/env python3
"""W2-10B: регрессия механизма учёта проверок demo_reference_d5 (исправление №3).

Проверяет, что единый реестр LEDGER и build_summary корректно считают
фактически выполненные проверки: PASS, FAIL, SKIP, информационные сообщения,
попытки повторного создания и exit code. Набор специально включает FAIL и
SKIP — сводка обязана их показывать, а не складывать в общий зелёный счёт.

Запуск: /home/z/.venv/bin/python3 tests/regression_demo_summary_accounting.py
Изоляция: не требует backend и БД (чистый unit-уровень, запись — только stdout).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR / "tests"))
sys.path.insert(0, str(BACKEND_DIR))

import demo_reference_d5 as d5  # noqa: E402

failures: list[str] = []


def check(name: str, passed: bool, detail: str = "") -> None:
    print(f"    [{'PASS' if passed else 'FAIL'}] {name}"
          + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(name)


def main() -> int:
    print("W2-10B: регрессия учёта проверок demo_reference_d5 (LEDGER/build_summary)")

    # --- Сценарий 1: смешанный прогон с PASS/FAIL/SKIP/INFO и попыткой повтора ---
    d5.ledger_reset()
    d5.check("успешная проверка 1", True)
    d5.check("успешная проверка 2", True, "деталь не печатается")
    d5.check("неудачная проверка", False, "ожидаемый провал (тест реестра)")
    d5.skip("набор уже существует — создание пропущено",
            "доказательство отсутствия записей — счётчики")
    d5.info("информационное сообщение")
    d5.LEDGER["recreate_attempts"] += 1

    s = d5.build_summary("unit", 1)
    check("executed = 3 (ровно фактически выполненные проверки)",
          s["checks"]["executed"] == 3, str(s["checks"]))
    check("pass = 2", s["checks"]["pass"] == 2, str(s["checks"]))
    check("fail = 1 (FAIL не растворён в общем счёте)",
          s["checks"]["fail"] == 1, str(s["checks"]))
    check("skip = 1 (SKIP фиксируется отдельной категорией, а не PASS)",
          s["checks"]["skip"] == 1, str(s["checks"]))
    check("info = 1", s["checks"]["info"] == 1, str(s["checks"]))
    check("recreate_attempts = 1", s["recreate_attempts"] == 1,
          str(s["recreate_attempts"]))
    check("failures содержит текст провалившейся проверки",
          any("неудачная проверка" in f for f in s["failures"]), str(s["failures"]))
    check("exit_code = 1 при наличии FAIL", s["exit_code"] == 1, str(s["exit_code"]))
    check("pass + fail = executed (executed — только фактически выполненные; "
          "SKIP учтён отдельной категорией)",
          s["checks"]["pass"] + s["checks"]["fail"] == s["checks"]["executed"],
          str(s["checks"]))
    check("executed + skip = всего учтённых записей реестра (4)",
          s["checks"]["executed"] + s["checks"]["skip"] == 4, str(s["checks"]))

    # Машинность: сводка сериализуется в JSON без потерь
    restored = json.loads(json.dumps(s, ensure_ascii=False))
    check("сводка машинно сериализуема (summary.json)",
          restored["checks"] == s["checks"], "")

    # --- Сценарий 2: зелёный прогон без FAIL/SKIP → exit code 0 ---
    d5.ledger_reset()
    d5.check("успешная проверка", True)
    s2 = d5.build_summary("unit", 0)
    check("зелёный прогон: fail=0, skip=0, exit_code=0",
          s2["checks"]["fail"] == 0 and s2["checks"]["skip"] == 0
          and s2["exit_code"] == 0, str(s2["checks"]))

    # --- Сценарий 3: «набор уже существует» — SKIP, а не успешная проверка ---
    # Прямой контракт: строка «создание пропущено» не может учитываться как PASS.
    d5.ledger_reset()
    d5.skip("эталонный набор D5-REF уже существует — создание пропущено",
            "набор опознан как полный")
    s3 = d5.build_summary("unit", 0)
    check("skip-запись не увеличивает ни pass, ни executed",
          s3["checks"]["pass"] == 0 and s3["checks"]["executed"] == 0
          and s3["checks"]["skip"] == 1, str(s3["checks"]))

    # --- Сценарий 4: реестр сбрасывается между прогонами ---
    d5.ledger_reset()
    s4 = d5.build_summary("unit", 0)
    check("ledger_reset обнуляет все счётчики",
          all(v == 0 for v in s4["checks"].values())
          and s4["recreate_attempts"] == 0, str(s4))

    print("\n" + "=" * 76)
    if failures:
        print(f"ИТОГО: FAILED ({len(failures)} провалов):")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("ИТОГО: ВСЕ ПРОВЕРКИ PASSED — учёт проверок demo_reference_d5 точен "
          "(PASS/FAIL/SKIP/INFO/повторы/exit code)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
