#!/usr/bin/env python3
"""Генератор permission-матрицы E-1 ИЗ КОДА (PKT-7, D-6, W5 25.10.2026).

Источники истины (только код, никаких ручных таблиц):
  - app/core/permissions.py::ALL_PERMISSIONS   — каталог прав;
  - app/core/permissions.py::SYSTEM_ROLES      — роль → ключи/wildcard;
  - app/core/permissions.py::has_permission    — семантика проверки (wildcard).

Скрипт детерминирован: повторный запуск на том же коде даёт байт-идентичный
вывод (режим --verify сверяет существующий документ с regenerated-выводом и
отличается ненулевым кодом выхода при расхождении). Документ docs/
PERMISSION_MATRIX_GENERATED.md коммитится рядом с кодом; «114»/«109» в
исторических документах не редактируются задним числом — живая матрица одна,
и она здесь (историю контрактных документов сохраняем, правку делаем
датированной правкой, не переписыванием).

Использование:
    python3 scripts/rbac_permission_matrix.py            # печать в stdout
    python3 scripts/rbac_permission_matrix.py --write    # записать документ
    python3 scripts/rbac_permission_matrix.py --verify   # сверить с записанным
"""
from __future__ import annotations

import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.core.permissions import ALL_PERMISSIONS, PERMISSION_CODES, SYSTEM_ROLES, has_permission  # noqa: E402

DOC_PATH = BACKEND_DIR / "docs" / "PERMISSION_MATRIX_GENERATED.md"
BASELINE_109 = 109  # D-6 baseline (108 канонических + export.run от C-14)


def _expand_role(codes: list[str]) -> set[str]:
    """Разворачивает роль в фактический набор прав по семантике has_permission."""
    held = set(codes)
    out: set[str] = set()
    for code in PERMISSION_CODES:
        if has_permission(held, code):
            out.add(code)
    return out


def render() -> str:
    by_resource: dict[str, list[str]] = {}
    for code, _desc in ALL_PERMISSIONS:
        by_resource.setdefault(code.split(".", 1)[0], []).append(code)
    lines: list[str] = []
    lines.append("# PERMISSION MATRIX (GENERATED FROM CODE)")
    lines.append("")
    lines.append("**Внимание:** файл генерируется `scripts/rbac_permission_matrix.py` "
                 "из `app/core/permissions.py` (ALL_PERMISSIONS + SYSTEM_ROLES + "
                 "has_permission). Ручные правки недопустимы: расхождение код > документ "
                 "= код прав (PILOT_ROLE_MATRIX, прецедент). Регенерация: "
                 "`python3 scripts/rbac_permission_matrix.py --write`.")
    lines.append("")
    lines.append(f"Всего прав: **{len(PERMISSION_CODES)}** уникальных ключей.")
    lines.append(f"D-6 baseline (2026-10-25): 109 (108 канонических + export.run от C-14); "
                 f"утверждено добавление execution.submit/execution.approve → "
                 f"фактическое число в этом коде: **{len(PERMISSION_CODES)}**.")
    lines.append("")
    lines.append("## 1. Каталог прав по ресурсам")
    lines.append("")
    lines.append("| Ресурс | Права |")
    lines.append("|---|---|")
    for res in sorted(by_resource):
        lines.append(f"| `{res}` | {', '.join(f'`{c}`' for c in by_resource[res])} |")
    lines.append("")
    lines.append("## 2. Матрица роль → права (SYSTEM_ROLES, wildcard развёрнут по has_permission)")
    lines.append("")
    lines.append("| Роль | Прав (факт) | Права |")
    lines.append("|---|---|---|")
    for role in SYSTEM_ROLES:
        expanded = _expand_role(SYSTEM_ROLES[role])
        lines.append(f"| `{role}` | {len(expanded)} | "
                     f"{', '.join(f'`{c}`' for c in sorted(expanded))} |")
    lines.append("")
    lines.append("## 3. Инварианты D-6")
    lines.append("")
    baseline = {c for c, _ in ALL_PERMISSIONS}
    exec_keys = sorted(c for c in baseline if c.startswith("execution."))
    lines.append(f"- `export.run` присутствует: **{'да' if 'export.run' in baseline else 'НЕТ'}**")
    lines.append(f"- `execution.submit` и `execution.approve` раздельные ключи: "
                 f"**{'да' if {'execution.submit', 'execution.approve'} <= baseline else 'НЕТ'}**")
    lines.append(f"- wildcard `execution.*` не принадлежит ни одной роли: "
                 f"**{'да' if not any('execution.*' in codes for codes in SYSTEM_ROLES.values()) else 'НЕТ'}**")
    lines.append(f"- исполнение: {', '.join(f'`{c}`' for c in exec_keys)}")
    lines.append("")
    lines.append("## 4. История чисел (сохранение истории, без переписывания)")
    lines.append("")
    lines.append("- Контракт пилота: «114 прав» (устарело дважды; документировано в "
                 "PILOT_ROLE_MATRIX/PILOT_PRODUCT_CONTRACT с примечанием).")
    lines.append(f"- 24.10.2026 (C-14): {BASELINE_109} прав (108 канонических + export.run) — "
                 "подтверждено как D-6 baseline.")
    lines.append("- 25.10.2026 (D-6): + execution.submit, + execution.approve → число по факту кода.")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    if "--verify" in sys.argv:
        if not DOC_PATH.exists():
            print(f"MISSING: {DOC_PATH}", file=sys.stderr)
            return 1
        expected = render()
        actual = DOC_PATH.read_text(encoding="utf-8")
        if expected != actual:
            print("MISMATCH: docs/PERMISSION_MATRIX_GENERATED.md не соответствует коду "
                  "(регенерируйте: python3 scripts/rbac_permission_matrix.py --write)",
                  file=sys.stderr)
            return 1
        print(f"OK: матрица соответствует коду ({len(PERMISSION_CODES)} прав)")
        return 0
    if "--write" in sys.argv:
        DOC_PATH.parent.mkdir(parents=True, exist_ok=True)
        DOC_PATH.write_text(render(), encoding="utf-8")
        print(f"written: {DOC_PATH}")
        return 0
    print(render(), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
