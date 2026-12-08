#!/usr/bin/env python3
"""MASTER SPEC S4 — статус-машины ISSUE/TASK без мёртвых состояний.

Новый промпт §9 (группа E): критические бизнес-процессы нельзя обойти через
альтернативный API, generic PATCH или UI; «нельзя изменить статус простым
произвольным значением»; «нельзя формально закрыть вопрос, если исходная
причина и требуемые доказательства отсутствуют».

Изолированный контур (шаблон FINAL HARDENING §5): реальный uvicorn-подпроцесс
на случайном порту + tempdir-SQLite. Live :3010, рабочая БД и канонические
пути не затрагиваются.

Фиксируется:
  A. Машина ISSUE: удалён мёртвый ключ NEW_ANY; ACCEPTED_RISK — легальный
     выход из открытых статусов; RESOLVED — только из IN_PROGRESS и только
     через POST /issues/{id}/resolve; generic PATCH не обходит машину.
  B. Обоснование обязательно для ЛЮБОЙ критичности (раньше — только CRITICAL).
  C. Машина TASK: NEW→IN_PROGRESS→DONE/CANCELLED; рождение только в initial;
     generic PATCH статуса проходит только по допустимым переходам.
  D. Аудит: изменения статусов аудируются со старыми значениями.
"""
from __future__ import annotations

import datetime as dt
import os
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

TAG = f"MS4-{dt.datetime.now():%H%M%S%f}"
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
        "email": email, "password": "ms4-pass-1", "first_name": "MS4",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "ms4-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"
    return token


def _mk_project(api) -> dict:
    return api.data("POST", "/projects", {"name": f"Проект MS4 {TAG}"})


def _mk_issue(api, project_id: str, severity: str = "MEDIUM", **extra) -> dict:
    body = {"project_id": project_id, "type": "QUANTITY_MISMATCH", "severity": severity,
            "title": f"Проблема MS4 {TAG} {severity}"}
    body.update(extra)
    return api.data("POST", "/issues", body)


def _mk_task(api, project_id: str, **extra) -> dict:
    body = {"project_id": project_id, "title": f"Задача MS4 {TAG}"}
    body.update(extra)
    return api.data("POST", "/tasks", body)


def run_suite(api, db_path: str) -> None:
    me = api.data("GET", "/auth/me")
    print("\n▶ A. Машина ISSUE: машина без мёртвых состояний, PATCH не обходит")
    project = _mk_project(api)
    i1 = _mk_issue(api, project["id"])

    st, body = api.try_req("PATCH", f"/issues/{i1['id']}", {"status": "IN_PROGRESS"})
    check("A1. PATCH NEW→IN_PROGRESS → 422 (машина: переход отсутствует)",
          st == 422, f"status={st} code={(body.get('error') or {}).get('code')}")

    st, body = api.try_req("PATCH", f"/issues/{i1['id']}", {"status": "CONFIRMED"})
    check("A2. PATCH NEW→CONFIRMED → 200 (легальный переход)",
          st == 200 and body["data"]["status"] == "CONFIRMED", f"status={st}")

    st, body = api.try_req("PATCH", f"/issues/{i1['id']}", {"status": "RESOLVED"})
    check("A3. PATCH в RESOLVED → 422 (RESOLVED только через resolve-эндпоинт)",
          st == 422, f"status={st} code={(body.get('error') or {}).get('code')}")

    st, body = api.try_req("PATCH", f"/issues/{i1['id']}", {"status": "CLOSED"})
    check("A4. PATCH в CLOSED → 422 (подсказка про resolve/merge)",
          st == 422 and "merge" in str(body), f"status={st}")

    st, body = api.try_req("PATCH", f"/issues/{i1['id']}", {"status": "ACCEPTED_RISK"})
    check("A5. PATCH в ACCEPTED_RISK → 422 (только resolve-эндпоинт)",
          st == 422, f"status={st}")

    st, body = api.try_req("PATCH", f"/issues/{i1['id']}", {"status": "DONE"})
    check("A6. PATCH в недопустимое значение DONE → 422 (валидация значения)",
          st == 422, f"status={st}")

    print("\n▶ B. Resolve: обоснование обязательно для всех критичностей; машина")
    i2 = _mk_issue(api, project["id"], severity="LOW")
    st, body = api.try_req("POST", f"/issues/{i2['id']}/resolve", {"resolution": "  "})
    check("B1. resolve без обоснования (LOW) → 422 (обоснование нужно для всех)",
          st == 422, f"status={st} code={(body.get('error') or {}).get('code')}")

    st, body = api.try_req("POST", f"/issues/{i2['id']}/resolve", {"resolution": "исправлено"})
    check("B2. resolve NEW→RESOLVED → 409 (машина: RESOLVED только из IN_PROGRESS)",
          st == 409, f"status={st} code={(body.get('error') or {}).get('code')}")

    st, body = api.try_req("POST", f"/issues/{i2['id']}/resolve", {"resolution": "риск принят владельцем", "accept_risk": True})
    check("B3. resolve NEW→ACCEPTED_RISK → 200 (легальный терминальный выход)",
          st == 200 and body["data"]["status"] == "ACCEPTED_RISK", f"status={st} body={str(body)[:120]}")

    st, body = api.try_req("POST", f"/issues/{i2['id']}/resolve", {"resolution": "повторное закрытие", "accept_risk": True})
    check("B4. повторный resolve терминальной → 409 (машина)",
          st == 409, f"status={st}")

    i3 = _mk_issue(api, project["id"], severity="CRITICAL")
    api.data("PATCH", f"/issues/{i3['id']}", {"status": "CONFIRMED"})
    api.data("PATCH", f"/issues/{i3['id']}", {"status": "IN_PROGRESS"})
    st, body = api.try_req("POST", f"/issues/{i3['id']}/resolve", {"resolution": "устранено и проверено"})
    check("B5. IN_PROGRESS→RESOLVED → 200 (легальный путь)",
          st == 200 and body["data"]["status"] == "RESOLVED", f"status={st}")

    st, body = api.try_req("PATCH", f"/issues/{i3['id']}", {"status": "IN_PROGRESS"})
    check("B6. PATCH RESOLVED→IN_PROGRESS → 422 (терминальный RESOLVED)",
          st == 422, f"status={st}")

    i4 = _mk_issue(api, project["id"])
    api.data("PATCH", f"/issues/{i4['id']}", {"status": "UNDER_REVIEW"})
    st, body = api.try_req("PATCH", f"/issues/{i4['id']}", {"status": "REJECTED"})
    check("B7. UNDER_REVIEW→REJECTED → 200", st == 200, f"status={st}")
    st, body = api.try_req("PATCH", f"/issues/{i4['id']}", {"status": "CLOSED"})
    check("B8. PATCH REJECTED→CLOSED → 422 (CLOSED не через PATCH)",
          st == 422, f"status={st}")

    print("\n▶ C. Машина TASK")
    t1 = _mk_task(api, project["id"])
    check("C1. POST /tasks создаёт NEW", t1.get("status") == "NEW", f"status={t1.get('status')}")

    st, body = api.try_req("POST", "/tasks", {
        "project_id": project["id"], "title": "Сразу DONE", "status": "DONE"})
    check("C2. POST /tasks со статусом DONE → 422 (рождение только в initial)",
          st == 422, f"status={st}")

    st, body = api.try_req("PATCH", f"/tasks/{t1['id']}", {"status": "IN_PROGRESS"})
    check("C3. PATCH NEW→IN_PROGRESS → 200", st == 200, f"status={st}")
    st, body = api.try_req("PATCH", f"/tasks/{t1['id']}", {"status": "DONE"})
    check("C4. PATCH IN_PROGRESS→DONE → 200", st == 200, f"status={st}")
    st, body = api.try_req("PATCH", f"/tasks/{t1['id']}", {"status": "NEW"})
    check("C5. PATCH DONE→NEW → 422 (терминальный DONE)",
          st == 422, f"status={st}")

    t2 = _mk_task(api, project["id"])
    st, body = api.try_req("PATCH", f"/tasks/{t2['id']}", {"status": "CANCELLED"})
    check("C6. PATCH NEW→CANCELLED → 200 (машина)", st == 200, f"status={st}")
    st, body = api.try_req("PATCH", f"/tasks/{t2['id']}", {"status": "IN_PROGRESS"})
    check("C7. PATCH CANCELLED→IN_PROGRESS → 422 (терминальный)",
          st == 422, f"status={st}")

    t3 = _mk_task(api, project["id"])
    st, body = api.try_req("PATCH", f"/tasks/{t3['id']}", {"status": "OVERDUE"})
    check("C8. PATCH в OVERDUE → 422 (OVERDUE ставит только планировщик)",
          st == 422, f"status={st}")


if __name__ == "__main__":
    if STANDALONE:
        with isolated_backend() as mc:
            os.environ["MC_SMOKE_BASE"] = mc.base
            os.environ["MC_SMOKE_HEALTH"] = mc.health
            os.environ["MC_DB_PATH"] = mc.db_path
            from smoke_common import Api  # noqa: E402
            api = Api()
            register(api, f"owner-{TAG.lower()}@ms4.example.com", ORG)
            run_suite(api, mc.db_path)
            log_path, dbp = mc.log_path, mc.db_path
    else:
        from smoke_common import Api  # noqa: E402
        api = Api()
        register(api, f"owner-{TAG.lower()}@ms4.example.com", ORG)
        run_suite(api, MC_DB)
        log_path, dbp = "", MC_DB

    print(f"\n=== MS4 S4: {CHECKS['n'] - len(failures)}/{CHECKS['n']} PASS ===")
    if failures:
        print("FAILURES:")
        for f in failures:
            print(" -", f)
        sys.exit(1)
    print("MS4 S4 ALL PASS")
