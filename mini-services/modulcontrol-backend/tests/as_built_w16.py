#!/usr/bin/env python3
"""W1-6 / GAP-047+036 (DEF-025) — approved_by/at as-built + защита пути утверждения.

Проверяет (изолированный контур):
1. CHECKED→APPROVED через /as-built/{id}/transition: approved_by/approved_at
   заполняются СЕРВЕРОМ (клиентский payload не влияет);
2. APPROVED без атрибуции невозможен (миграция c3d4e5f6a7b8 + модель);
3. утверждение API-ключом → 403 (атрибуция требует пользователя);
4. generic PATCH статуса → 409 (ENDPOINT_ONLY сохранён, не ослаблен);
5. прямой переход RECEIVED→APPROVED → 422 (машина AS_BUILT);
6. REVOKE/аннулирование APPROVED → 422 (безопасный дефолт Wave 1: APPROVED
   терминален; карта аннулирования — отдельное решение владельца, GAP-047);
7. UI-патч operations.tsx содержит кнопку утверждения (структурная проверка).

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/as_built_w16.py
"""
from __future__ import annotations

import os
import sqlite3
import sys
import time

BACKEND_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, BACKEND_DIR)
os.environ["MC_DATABASE_URL"] = "sqlite+aiosqlite:///" + os.path.join(
    BACKEND_DIR, "data", "modulcontrol.db")
sys.path.insert(0, os.path.join(BACKEND_DIR, "tests", "smoke"))

from smoke_common import Api, register_or_login  # noqa: E402

DB_PATH = os.environ.get("MC_DB_PATH", "")
BASE = os.environ.get("MC_SMOKE_BASE", "")
if not BASE or not DB_PATH:
    raise SystemExit("запуск только через tests/run_isolated.py")

TAG = f"W16-{int(time.time())}"
failures: list[str] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def db_rows(sql: str, params: tuple = ()) -> list:
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


def main() -> int:
    api = Api()
    token = register_or_login(api)
    api.http.headers["Authorization"] = f"Bearer {token}"
    # PKT-2/D-6 (Z-1): утверждение as-built CHECKED→APPROVED теперь требует
    # execution.approve; на ветке PKT-2 ключ выдаётся роли OWNER изолированной БД.
    from pkt_grants import grant
    grant(os.environ["MC_DB_PATH"], "OWNER", "execution.submit", "execution.approve")
    user_id = db_rows("SELECT id FROM users ORDER BY created_at LIMIT 1")[0][0]

    # --- 1. модель/БД: колонки утверждении существуют
    cols = {r[1] for r in db_rows("PRAGMA table_info(as_built_documents)")}
    check("колонки approved_by/approved_at в as_built_documents",
          {"approved_by", "approved_at"}.issubset(cols), str(cols))

    # --- 2. создание as-built (RECEIVED) → CHECKED (check) → APPROVED (transition)
    project = api.data("POST", "/projects", {"name": f"Проект W16 {TAG}"})
    ab = api.data("POST", "/as-built-documents", {"project_id": project["id"]})
    check("as-built создан в RECEIVED", ab.get("status") == "RECEIVED", str(ab)[:120])

    # прямой переход RECEIVED→APPROVED машиной запрещён
    st, body = api.try_req("POST", f"/as-built/{ab['id']}/transition", {"to_status": "APPROVED"})
    check("RECEIVED→APPROVED напрямую → 422 (машина AS_BUILT)", st == 422, f"{st} {str(body)[:120]}")

    st, _ = api.try_req("POST", f"/as-built/{ab['id']}/check", {"items": []})
    check("check → CHECKED", st == 200, f"st={st}")

    # клиентский payload не может подменить атрибуцию
    st, _ = api.try_req("POST", f"/as-built/{ab['id']}/transition",
                        {"to_status": "APPROVED", "approved_by": "fake-user", "approved_at": "1999-01-01"})
    check("CHECKED→APPROVED → 200", st == 200, f"st={st}")
    row = db_rows("SELECT approved_by, approved_at, status FROM as_built_documents WHERE id=?",
                  (ab["id"],))[0]
    check("approved_by = сервер (id пользователя, не client payload)",
          row[0] == user_id, f"approved_by={row[0]}, user={user_id}")
    check("approved_at заполнен сервером", bool(row[1]), str(row))
    check("статус APPROVED", row[2] == "APPROVED", str(row))

    # --- 3. аннулирование APPROVED — безопасный дефолт Wave 1: терминален
    st, body = api.try_req("POST", f"/as-built/{ab['id']}/transition", {"to_status": "RECEIVED"})
    check("аннулирование APPROVED → 422 (безопасный дефолт, решение владельца — GAP-047)",
          st == 422, f"{st} {str(body)[:120]}")

    # --- 4. generic PATCH статуса → 409 (ENDPOINT_ONLY не ослаблен)
    st, body = api.try_req("PATCH", f"/as-built-documents/{ab['id']}", {"status": "CHECKED"})
    check("generic PATCH статуса as-built → 409", st == 409, f"{st} {str(body)[:120]}")

    # --- 5. утверждение API-ключом → 403
    st, body = api.try_req("POST", "/api-keys", {"name": f"w16-key {TAG}", "scopes": ["execution.update"]})
    check("ключ с execution.update создан", st == 200, f"{st} {str(body)[:100]}")
    key_plain = (body.get("data") or {}).get("key", "")
    ab2 = api.data("POST", "/as-built-documents", {"project_id": project["id"]})
    api.try_req("POST", f"/as-built/{ab2['id']}/check", {"items": []})
    key_api = Api(token=None)
    key_api.http.headers["X-API-Key"] = key_plain
    st, body = key_api.try_req("POST", f"/as-built/{ab2['id']}/transition", {"to_status": "APPROVED"})
    check("утверждение API-ключом → 403", st == 403, f"{st} {str(body)[:140]}")
    st2, _ = key_api.try_req("POST", f"/as-built/{ab2['id']}/check", {"items": []})
    check("не-утверждающий переход API-ключом (check→CHECKED) работает (право execution.update)",
          st2 == 200, f"st={st2}")
    key_api.http.close()

    # --- 6. аудит перехода содержит атрибуцию
    arows = db_rows("SELECT count(*) FROM audit_logs WHERE entity_type='as_built' AND entity_id=? "
                    "AND action='TRANSITION'", (ab["id"],))
    check("переход аудируется", arows and arows[0][0] >= 1, str(arows))

    # --- 7. UI: кнопка утверждения в operations.tsx
    # C-7 (23.10): путь W1-эпохи frontend-patch/ исчез после интеграции патчей
    # в живое дерево (W3-UI) — структурная проверка переведена на ЖИВОЙ файл
    # src/components/mc/views/operations.tsx (тот же якорь, актуальная цель);
    # исторический путь сохранен вторичным вариантом для старых раскладок WC.
    live_path = os.path.join(BACKEND_DIR, "..", "..", "src",
                             "components", "mc", "views", "operations.tsx")
    patch_path = os.path.join(BACKEND_DIR, "..", "..", "frontend-patch",
                              "src", "components", "mc", "views", "operations.tsx")
    target = live_path if os.path.exists(live_path) else patch_path
    if os.path.exists(target):
        src = open(target, encoding="utf-8").read()
        check("UI: кнопка «Утвердить» для as-built (operations.tsx, живое дерево)",
              'asBuiltApprove' in src and 'to_status: "APPROVED"' in src)
        check("UI: 403/409-обработка показывается честно",
              "Переход не выполнен" in src or "destructive" in src)
    else:
        check("UI operations.tsx присутствует в WC", False, target)

    api.http.close()
    print()
    if failures:
        print(f"ИТОГО W1-6: FAIL ({len(failures)}): {failures}")
        return 1
    print("ИТОГО W1-6: PASS — as-built APPROVED с аудируемой атрибуцией + UI-путь (GAP-047/036)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
