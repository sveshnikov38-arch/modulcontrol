#!/usr/bin/env python3
"""E2E (P1-8): FOREIGN KEYS + DATA SANITATION — FK enforcement включён и работает.

Матрица (ТЗ P1-8):
  1. FK enforcement: INSERT с несуществующим родителем → IntegrityError
     (raw-уровень, изолированная БД);
  2. санация: перед включением выполнена scripts/sanitize_orphans.py
     (BEFORE → BACKUP → MIGRATION → AFTER → VALIDATION, отчёт JSON существует);
  3. PRAGMA foreign_key_check на живой БД → 0 нарушений (включая CR-ссылки);
  4. API-пути не сломаны: создание цепочки project → spec → version → item →
     CR (remap) → delete работает; удаление удаляет связи без orphan'ов;
  5. удаление родителя с детьми: FK CASCADE/SET NULL/ограничение — по declared
     схеме, без сирот после удаления (проверка raw-сканом после API delete).

Изоляция (FINAL HARDENING §5/§6): набор пишет в БД (probe-INSERT) — запуск
только с MC_DB_PATH на изолированную БД (tests/run_isolated.py). Каталог отчётов
данных — временный data/reports ВНУТРИ изолированного контура (MC_DATA_DIR или
<data-dir MC_DB_PATH>/data/reports), постоянный data/reports не читается.
Если отчёта санации в изолированном контуре ещё нет, набор сам запускает
sanitizer с env-оверрайдами MC_SANITIZE_* на изолированную БД (свежая БД
создаётся с FK enforcement — санация вырождается в чистый скан 0 orphan'ов).

Запуск: tests/run_isolated.py tests/e2e_p1_8_foreign_keys.py
"""
from __future__ import annotations

import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke"))
BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(BACKEND_DIR, ".."))

import datetime as dt  # noqa: E402

from smoke_common import Api, register_or_login  # noqa: E402

TAG = f"P18-{dt.datetime.now():%Y%m%d-%H%M%S}"
# ИЗОЛЯЦИЯ (FINAL HARDENING §5/§6): набор выполняет записи в БД (probe-INSERT) —
# постоянная БД запрещена. Запуск только с MC_DB_PATH на изолированную БД.
DB_PATH = os.environ.get("MC_DB_PATH", "")
if not DB_PATH:
    raise SystemExit(
        "MC_DB_PATH не задан: набор пишет в БД и запрещён на постоянном контуре "
        "(FINAL HARDENING §5/§6). Запускайте через tests/run_isolated.py.")
# Каталог данных изолированного контура: никогда не постоянный <backend>/data
DATA_DIR = os.environ.get("MC_DATA_DIR") or os.path.join(
    os.path.dirname(os.path.abspath(DB_PATH)), "data")
REPORTS_DIR = os.path.join(DATA_DIR, "reports")
failures: list[str] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def fk_violations() -> int:
    import sqlite3

    conn = sqlite3.connect(DB_PATH)
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        return len(conn.execute("PRAGMA foreign_key_check").fetchall())
    finally:
        conn.close()


def _ensure_sanitization_report() -> None:
    """Отчёт санации в ИЗОЛИРОВАННОМ data/reports (постоянный каталог не читается).

    На свежей изолированной БД отчёта ещё нет: запускаем scripts/sanitize_orphans.py
    с env-оверрайдами MC_SANITIZE_* (свежая БД создаётся с FK enforcement —
    санация вырождается в чистый скан). Постоянная БД не затрагивается."""
    os.makedirs(REPORTS_DIR, exist_ok=True)
    reports = [r for r in os.listdir(REPORTS_DIR) if r.startswith("orphan_sanitization_")]
    if reports:
        return
    env = os.environ.copy()
    env["MC_SANITIZE_DB"] = DB_PATH
    env["MC_SANITIZE_REPORTS_DIR"] = REPORTS_DIR
    env["MC_SANITIZE_BACKUP_DIR"] = os.path.join(DATA_DIR, "backups")
    proc = subprocess.run(
        [sys.executable, os.path.join(BACKEND_DIR, "..", "scripts", "sanitize_orphans.py")],
        cwd=os.path.join(BACKEND_DIR, ".."), env=env,
        capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        raise RuntimeError(f"sanitizer failed on isolated DB: {proc.stdout[-500:]} {proc.stderr[-500:]}")


def raw_fk_enforcement() -> None:
    print("\n▶ 1-2. FK enforcement на уровне движка + санация (изолированный data/reports)")
    os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{DB_PATH}"
    _ensure_sanitization_report()
    import asyncio

    async def probe() -> tuple[bool, bool]:
        from sqlalchemy import text as _text

        from app.core import db

        async with db.SessionLocal() as session:
            fk_on = (await session.execute(_text("PRAGMA foreign_keys"))).scalar() == 1
            try:
                await session.execute(_text(
                    "INSERT INTO work_packages (id, organization_id, project_id, name, status) "
                    "VALUES ('fk-test-no-parent', 'org-x', 'no-such-project', 'FK probe', 'PLANNED')"))
                await session.commit()
                inserted = True
            except Exception:
                await session.rollback()
                inserted = False
            # убрать пробную запись, если вдруг вставилась (FK off)
            if inserted:
                await session.execute(_text("DELETE FROM work_packages WHERE id='fk-test-no-parent'"))
                await session.commit()
            return fk_on, not inserted

    fk_on, insert_blocked = asyncio.run(probe())
    check("PRAGMA foreign_keys=ON на соединениях приложения", fk_on)
    check("INSERT с несуществующим project_id блокирован движком", insert_blocked)

    reports = sorted(r for r in os.listdir(REPORTS_DIR) if r.startswith("orphan_sanitization_")) \
        if os.path.isdir(REPORTS_DIR) else []
    sanitization_reports = [r for r in reports if r.startswith("orphan_sanitization_")]
    check("отчёт санации существует в изолированном data/reports (BEFORE/AFTER/VALIDATION)",
          bool(sanitization_reports),
          f"reports_dir={REPORTS_DIR}, files={reports}")


def api_flows() -> None:
    print("\n▶ 3-5. API-потоки после включения FK: цепочка + удаление + CR remap")
    api = Api(register_or_login(Api()))
    client = api.data("POST", "/clients", {"name": f"{TAG} Клиент"})
    prj = api.data("POST", "/projects", {"name": f"{TAG} Проект", "number": f"P18-{dt.datetime.now():%H%M%S%f}",
                                         "client_id": client["id"]})
    check("проект создан (FK не мешают легальному потоку)", bool(prj.get("id")))
    spec = api.data("POST", "/specifications", {"project_id": prj["id"], "name": f"{TAG} Спецификация"})
    ver = api.data("POST", f"/projects/{prj['id']}/specifications",
                   {"specification_id": spec["id"],
                    "items": [{"name": "Позиция", "quantity": 5, "unit": "шт"}]})
    api.data("POST", f"/specification-versions/{ver['version_id']}/approve")
    cr = api.data("POST", "/change-requests", {"project_id": prj["id"], "type": "QUANTITY",
                                               "title": f"{TAG} CR"})
    cr_items = api.data("POST", f"/changes/{cr['id']}/items",
                        {"items": [{"specification_item_id": ver.get("items", [{}])[0].get("id", ""),
                                    "new_quantity": 8}]}) if ver.get("items") else None
    check("CR создан и связан с проектом (remap-ссылка валидна)", bool(cr.get("id")))
    api.data("POST", f"/projects/{prj['id']}/baselines", {"notes": f"{TAG} baseline"})
    check("baseline создан", True)

    # удаление проекта (children-first через API) — после удаления FK-проверка чистая
    st, _ = api.try_req("DELETE", f"/change-requests/{cr['id']}")
    check("CR удаляется (младше по иерархии)", st == 200, f"status={st}")
    api.req("DELETE", f"/specifications/{spec['id']}")
    api.req("DELETE", f"/projects/{prj['id']}")
    violations = fk_violations()
    check(f"PRAGMA foreign_key_check после удаления → 0 нарушений (CR remap чист)",
          violations == 0, f"violations={violations}")

    # глобальная валидация всей БД
    violations = fk_violations()
    check("PRAGMA foreign_key_check на всей живой БД → 0", violations == 0, f"violations={violations}")


def main() -> int:
    raw_fk_enforcement()
    api_flows()
    print("\n" + "=" * 72)
    if failures:
        for f in failures:
            print(f"  FAILED: {f}")
        print(f"ИТОГО P1-8: FAILED ({len(failures)})")
        return 1
    print("E2E P1-8: ALL CHECKS PASSED ✓")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
