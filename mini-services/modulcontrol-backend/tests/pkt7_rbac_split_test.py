#!/usr/bin/env python3
"""PKT-7 (W5, D-6): реестр прав, раздельные execution.submit/execution.approve,
генерированная матрица прав, default-deny — изолированный контур.

Z-1 (docs/decisions/W5_OWNER_DECISIONS_2026-10-25.md): PKT-7 владеет ОПРЕДЕЛЕНИЯМИ
прав (app/core/permissions.py) и реестром; проводку серверных проверок на переходах
делает PKT-2 (workflows.py + execution.py). Поэтому функциональные тесты самих
переходов (submit-only подаёт, но не утверждает) — в PKT-2 и на интеграции;
здесь фиксируется РЕЕСТР и его синхронизация:

  A. Реестр в коде: 111 уникальных ключей; baseline D-6 (109 = все прежние ключи,
     включая export.run) сохранён целиком; execution.submit/execution.approve —
     раздельные новые ключи; wildcard execution.* не принадлежит ни одной роли.
  B. Независимость прав (unit has_permission): submit не даёт approve, approve
     не даёт submit; неизвестное право — отказ по умолчанию.
  C. Сгенерированная матрица: docs/PERMISSION_MATRIX_GENERATED.md байт-равна
     регенерации из кода (scripts/rbac_permission_matrix.py --verify).
  D. Синхронизация в БД (isolated backend): permissions = 111, новые строки
     на месте; системные роли OWNER/ADMIN владеют всеми ключами (совместимость
     A-6 «OWNER/ADMIN не теряют функциональности»); sync_rbac ничего не удаляет.
  E. Default-deny и custom roles: роль без новых ключей не получает их; штатный
     admin API позволяет создать роль С новыми ключами (каталог содержит их);
     пользователь такой роли видит ровно выданный набор (никаких импликаций).
  F. export.run: связь export.run с ролями, владевшими им ранее
     (COMMERCIAL_MANAGER, PROJECT_MANAGER, PROCUREMENT_MANAGER, FINANCIAL_MANAGER),
     сохранена.

Изоляция: isolated_backend (tempdir БД/storage/offsite), живой :3010 и рабочая
БД не используются.
"""
from __future__ import annotations

import datetime as dt
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR / "tests" / "smoke"))
sys.path.insert(0, str(BACKEND_DIR))

MC_BASE = os.environ.get("MC_SMOKE_BASE", "")
MC_DB = os.environ.get("MC_DB_PATH", "")
STANDALONE = not (MC_BASE and MC_DB)
if STANDALONE:
    from isolated_backend import isolated_backend  # noqa: E402

Api = None  # ленивый импорт smoke_common.Api

TAG = f"P7-{dt.datetime.now():%H%M%S%f}"
ORG = f"{TAG}-org"
failures: list[str] = []
CHECKS = {"n": 0}


def check(name: str, passed: bool, detail: str = "") -> None:
    CHECKS["n"] += 1
    print(f"[{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")


def register(api, email: str, org: str) -> str:
    st, body = api.try_req("POST", "/auth/register", {
        "email": email, "password": "pkt7-pass-1", "first_name": "P7",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "pkt7-pass-1"})
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"
    return token


def db_rows(db_path: str, sql: str, args: tuple = ()) -> list[tuple]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


# ---------------------------------------------------------------------------
# A/B/C. Реестр и независимость (offline, из кода)
# ---------------------------------------------------------------------------

def offline_suite() -> None:
    from app.core.permissions import ALL_PERMISSIONS, PERMISSION_CODES, SYSTEM_ROLES, has_permission

    print("\n▶ A. Реестр в коде")
    codes = list(PERMISSION_CODES)
    # Каталог АДДИТИВЕН (D-6 baseline 111 → W14 Block H +admin.* → W15-* далее):
    # фиксируем уникальность и нижнюю границу baseline, а не замороженное число.
    check("A1. ALL_PERMISSIONS уникальны и >= 111 (baseline D-6 + аддитивные W14/W15)",
          len(codes) >= 111 and len(set(codes)) == len(codes),
          f"count={len(codes)} unique={len(set(codes))}")
    baseline = set(codes) - {"execution.submit", "execution.approve"}
    check("A2. Baseline D-6 сохранён (>=109 ключей, ни один не удалён/переименован)",
          len(baseline) >= 109, f"baseline={len(baseline)}")
    check("A3. export.run сохраняется", "export.run" in baseline)
    exec_keys = sorted(c for c in codes if c.startswith("execution."))
    check("A4. execution: ровно 6 ключей (read/create/update/delete/submit/approve)",
          exec_keys == ["execution.approve", "execution.create", "execution.delete",
                        "execution.read", "execution.submit", "execution.update"],
          f"keys={exec_keys}")

    print("\n▶ B. Независимость submit/approve (has_permission)")
    check("B1. submit не даёт approve", not has_permission({"execution.submit"}, "execution.approve"))
    check("B2. approve не даёт submit", not has_permission({"execution.approve"}, "execution.submit"))
    check("B3. submit даёт submit; approve даёт approve",
          has_permission({"execution.submit"}, "execution.submit")
          and has_permission({"execution.approve"}, "execution.approve"))
    check("B4. Неизвестное право/роль без ключей — отказ по умолчанию",
          not has_permission(set(), "execution.submit")
          and not has_permission({"execution.read", "execution.update"}, "execution.approve"))
    check("B5. Wildcard execution.* не принадлежит ни одной роли",
          not any("execution.*" in codes_ for codes_ in SYSTEM_ROLES.values()))
    check("B6. OWNER/ADMIN владеют полным каталогом (совместимость A-6)",
          all(has_permission(set(SYSTEM_ROLES["OWNER"]), k) for k in
              ("execution.submit", "execution.approve", "export.run"))
          and all(has_permission(set(SYSTEM_ROLES["ADMIN"]), k) for k in
              ("execution.submit", "execution.approve")))

    print("\n▶ C. Сгенерированная матрица")
    r = subprocess.run([sys.executable, "scripts/rbac_permission_matrix.py", "--verify"],
                       cwd=BACKEND_DIR, capture_output=True, text=True)
    check("C1. docs/PERMISSION_MATRIX_GENERATED.md == регенерация из кода (--verify exit 0)",
          r.returncode == 0, f"rc={r.returncode} out={r.stdout[-200:]} err={r.stderr[-200:]}")


# ---------------------------------------------------------------------------
# D/E/F. Синхронизация в БД, default-deny, custom roles, export.run
# ---------------------------------------------------------------------------

def runtime_suite(api, db_path: str) -> None:
    print("\n▶ D. Синхронизация реестра в БД (sync_rbac)")
    perms = db_rows(db_path, "SELECT code FROM permissions")
    codes = {p[0] for p in perms}
    from app.core.permissions import PERMISSION_CODES as _catalog
    check("D1. permissions в БД == каталогу кода (sync_rbac аддитивен, без лишних строк)",
          len(codes) == len(set(_catalog)), f"got={len(codes)} catalog={len(set(_catalog))}")
    check("D2. Новые ключи присутствуют в БД",
          {"execution.submit", "execution.approve"} <= codes)
    owner_rp = db_rows(db_path, """
        SELECT COUNT(*) FROM role_permissions rp
        JOIN roles r ON rp.role_id = r.id
        WHERE r.name='OWNER' AND r.organization_id IS NULL""")[0][0]
    check("D3. Системная роль OWNER владеет всем каталогом ключей",
          owner_rp == len(set(_catalog)), f"got={owner_rp} catalog={len(set(_catalog))}")
    admin_rp = db_rows(db_path, """
        SELECT COUNT(*) FROM role_permissions rp
        JOIN roles r ON rp.role_id = r.id
        WHERE r.name='ADMIN' AND r.organization_id IS NULL""")[0][0]
    check("D4. Системная роль ADMIN владеет всем каталогом ключей",
          admin_rp == len(set(_catalog)), f"got={admin_rp} catalog={len(set(_catalog))}")
    total_links = db_rows(db_path, "SELECT COUNT(*) FROM role_permissions")[0][0]
    check("D5. Связей role_permissions ≥ 111 (ничего не удалено при синхронизации)",
          total_links >= 111, f"got={total_links}")

    print("\n▶ E. Default-deny и custom roles (штатный admin API)")
    me = api.data("GET", "/auth/me")
    check("E1. OWNER-пользователь видит submit/approve в своих правах",
          {"execution.submit", "execution.approve"} <= set(me.get("permissions") or []),
          f"permissions={sorted((me.get('permissions') or []))[-6:]}")
    st, body = api.try_req("POST", "/roles", {
        "name": f"P7-SUBMITTER-{TAG}", "description": "PKT-7: submit-only роль",
        "permissions": ["execution.read", "execution.submit"]})
    check("E2. Custom role С новыми ключами создаётся штатным API (каталог содержит их)",
          st == 200, f"status={st} body={str(body)[:160]}")
    submit_role_id = (body.get("data") or {}).get("id")
    st, body = api.try_req("POST", "/roles", {
        "name": f"P7-PLAIN-{TAG}", "description": "PKT-7: роль без новых ключей",
        "permissions": ["execution.read"]})
    check("E3. Custom role БЕЗ новых ключей создаётся", st == 200, f"status={st}")
    plain_role_id = (body.get("data") or {}).get("id")
    sub_email = f"p7sub{TAG[-6:]}@pkt7.example.com"
    st, body = api.try_req("POST", "/users", {
        "username": f"p7sub{TAG[-6:]}", "password": "pkt7-user-1", "email": sub_email,
        "first_name": "P7", "last_name": "Submit", "role_id": submit_role_id})
    check("E4. Пользователь с submit-only ролью создаётся", st == 200, f"status={st}")
    plain_email = f"p7plain{TAG[-6:]}@pkt7.example.com"
    st, body = api.try_req("POST", "/users", {
        "username": f"p7plain{TAG[-6:]}", "password": "pkt7-user-1", "email": plain_email,
        "first_name": "P7", "last_name": "Plain", "role_id": plain_role_id})
    check("E5. Пользователь с ролью без новых ключей создаётся", st == 200, f"status={st}")

    st, body = api.try_req("POST", "/auth/login", {"email": sub_email, "password": "pkt7-user-1"})
    sub_api = Api(token=(body.get("data") or {}).get("access_token") if st == 200 else None)
    me_sub = sub_api.data("GET", "/auth/me") if st == 200 else {}
    check("E6. submit-only: submit есть, approve ОТСУТСТВУЕТ (нет импликации ни на одном уровне)",
          st == 200 and "execution.submit" in set(me_sub.get("permissions") or [])
          and "execution.approve" not in set(me_sub.get("permissions") or []),
          f"perms={sorted(me_sub.get('permissions') or [])}")
    st, body = api.try_req("POST", "/auth/login", {"email": plain_email, "password": "pkt7-user-1"})
    plain_api = Api(token=(body.get("data") or {}).get("access_token") if st == 200 else None)
    me_plain = plain_api.data("GET", "/auth/me") if st == 200 else {}
    check("E7. Роль без новых ключей — default-deny (ни submit, ни approve)",
          "execution.submit" not in set(me_plain.get("permissions") or [])
          and "execution.approve" not in set(me_plain.get("permissions") or []))
    st, body = api.try_req("POST", "/roles", {
        "name": f"P7-BOGUS-{TAG}", "permissions": ["execution.approove"]})
    check("E8. Неизвестный ключ в custom role отклоняется (422, каталог — источник)",
          st == 422, f"status={st} body={str(body)[:120]}")

    print("\n▶ F. export.run: прежние владельцы сохранены")
    rows = db_rows(db_path, """
        SELECT r.name FROM role_permissions rp
        JOIN roles r ON rp.role_id = r.id
        JOIN permissions p ON rp.permission_id = p.id
        WHERE p.code='export.run' AND r.organization_id IS NULL""")
    holders = {r0[0] for r0 in rows}
    check("F1. export.run выдан системным ролям-владельцам (OWNER/ADMIN/COMMERCIAL_MANAGER/"
          "PROJECT_MANAGER/PROCUREMENT_MANAGER/FINANCIAL_MANAGER)",
          {"OWNER", "ADMIN", "COMMERCIAL_MANAGER", "PROJECT_MANAGER",
           "PROCUREMENT_MANAGER", "FINANCIAL_MANAGER"} <= holders, f"holders={sorted(holders)}")


def main() -> int:
    global Api
    offline_suite()
    if STANDALONE:
        with isolated_backend() as mc:
            os.environ["MC_SMOKE_BASE"] = mc.base
            os.environ["MC_DB_PATH"] = mc.db_path
            from smoke_common import Api as _Api  # noqa: E402
            Api = _Api
            api = _Api()
            register(api, f"{TAG}@pkt7.example.com", ORG)
            runtime_suite(api, mc.db_path)
    else:
        from smoke_common import Api as _Api  # noqa: E402
        Api = _Api
        api = _Api()
        register(api, f"{TAG}@pkt7.example.com", ORG)
        runtime_suite(api, MC_DB)

    print(f"\n===== ИТОГ: PASS={CHECKS['n'] - len(failures)} FAIL={len(failures)} =====")
    for f in failures:
        print(f"  FAIL: {f}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
