#!/usr/bin/env python3
"""PKT-2/D-1 версионирование коррекции акта (W5 интеграционная приёмка, 25.10.2026).

Корректирующее доказательство к отчёту PKT-2: аудит версии D-1 показал, что
«новая версия» реализовывалась статусной машиной ТОЙ ЖЕ записи
(APPROVED→REJECTED→DRAFT→правка→SUBMITTED→APPROVED) — отдельная запись-версия
не создавалась, исходная утверждённая запись не сохранялась. Исправление
(аддитивное, в рамках утверждённого scope D-1):
  POST /acts/{id}/correct (execution.approve, причина обязательна) →
  исходная запись аннулируется и СОХРАНЯЕТСЯ неизменной (сумма/номер/дата/
  approved_by), создаётся версия N+1 (DRAFT, сумма-перенос, supersedes_act_id,
  correction_reason), повторное согласование — штатная машина ACT с воротами
  D-1. Заморозка суммы необратима (маркер approved_by); замещённая запись
  терминальна (переходы/удаление → ACT_SUPERSEDED).

Обязательные проверки (ТЗ интеграционной приёмки, часть B):
  V. ворота D-1: pass при (CHECKED|APPROVED as-built) ∧ ACCEPTED WP;
     каждый критерий, нарушенный по отдельности, блокирует.
  C. коррекция: новая версия создаётся, исходная не меняется; Revenue исходной
     снята, у новой версии выручки нет до повторного утверждения.
  R. новая версия не становится APPROVED без повторного согласования:
     generic PATCH статуса → 409; без ворота → 409; без права approve → 403.
  H. история/аудит: TRANSITION аннулирования с причиной, CORRECT новой версии,
     ACT_CORRECTED, approved_by исходной сохранён.
  F. обходы закрыты: PATCH суммы исходной (REJECTED, «был утверждён») → 409;
     переходы/удаление замещённой → 409 ACT_SUPERSEDED; обычное аннулирование
     (без коррекции) тоже замораживает сумму; цепочка версий V2→V3 работает.
  T. tenant isolation и RBAC: чужая org → 404; /correct без execution.approve →
     403; отказ ворота не создаёт финансовых записей.

Изоляция: isolated_backend (tempdir БД/storage/offsite), живой :3010 не
используется, рабочая БД не затрагивается.
"""
from __future__ import annotations

import datetime as dt
import os
import sqlite3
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

TAG = f"AV-{dt.datetime.now():%H%M%S%f}"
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
        "email": email, "password": "av-pass-1", "first_name": "AV",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "av-pass-1"})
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


def grant(db_path: str, role_name: str, *codes: str) -> None:
    from pkt_grants import grant as _grant
    _grant(db_path, role_name, *codes)


def _mk_project(api) -> dict:
    return api.data("POST", "/projects", {"name": f"AV-проект {TAG}-{api.http.headers.get('Authorization', '')[-6:]}"})


def _mk_wp(api, project_id: str, name: str = "Монтаж AV") -> dict:
    # W17-FINAL: execution gate (W16) — документ проекта + permit до WP-переходов
    for _dt, _fn in (("CONTRACT", f"{name}-contract.txt"), ("PERMIT", f"{name}-permit.txt")):
        api.http.post("/documents/upload",
                      files={"file": (_fn, f"gate doc {_dt}".encode(), "text/plain")},
                      data={"document_type": _dt, "entity_type": "PROJECT",
                            "entity_id": project_id})
    return api.data("POST", "/work-packages", {"project_id": project_id, "name": name})


def _wp_to_accepted(api, wp_id: str) -> None:
    for st_t in ("READY", "IN_PROGRESS", "COMPLETED", "ACCEPTED"):
        api.data("POST", f"/work-packages/{wp_id}/transition", {"to_status": st_t})


def _mk_asbuilt(api, project_id: str) -> dict:
    return api.data("POST", "/as-built-documents", {"project_id": project_id})


def _asbuilt_check(api, ab_id: str, items: list[dict]) -> tuple[int, dict]:
    return api.try_req("POST", f"/as-built/{ab_id}/check", {"items": items})


def _mk_act(api, project_id: str, wp_id: str | None = None, amount: float | None = 1000.0) -> dict:
    payload: dict = {"project_id": project_id, "type": "WORKS"}
    if amount is not None:
        payload["amount"] = amount
    if wp_id:
        payload["work_package_id"] = wp_id
    return api.data("POST", "/acts", payload)


def _transition(api, act_id: str, to_status: str, expect: int | None = None):
    st, body = api.try_req("POST", f"/acts/{act_id}/transition", {"to_status": to_status})
    if expect is not None:
        assert st == expect, f"transition {to_status}: {st} {str(body)[:200]}"
    return st, body


def _act_revenue_count(api, act_id: str) -> int:
    # фильтр source_id на списке revenues НЕ поддерживается сервером
    # (filter_fields=[project_id, status]) — фильтруем на стороне клиента
    rows = api.data("GET", "/revenues?page_size=100")
    items = rows if isinstance(rows, list) else rows.get("items") or rows.get("data") or []
    return len([r for r in items if r.get("source_type") == "ACT" and r.get("source_id") == act_id])


def _err(body: dict) -> tuple[int, str]:
    err = body.get("error") or {}
    return (err.get("status") or 0), (err.get("code") or "")


def run_suite(api, db_path: str) -> None:
    grant(db_path, "OWNER", "execution.submit", "execution.approve")

    print("\n▶ V. Ворота D-1 (контекст коррекции)")
    project = _mk_project(api)
    wp = _mk_wp(api, project["id"])
    ab = _mk_asbuilt(api, project["id"])
    st, _ = _asbuilt_check(api, ab["id"], [])  # пустой проект: 0 конфликтов → CHECKED
    check("V0. Сверка as-built (пустой снимок) → CHECKED", st == 200, f"st={st}")
    _wp_to_accepted(api, wp["id"])
    act = _mk_act(api, project["id"], wp_id=wp["id"], amount=12000.0)
    act_date = dt.date(2026, 10, 20).isoformat()
    api.data("PATCH", f"/acts/{act['id']}", {"act_date": act_date})
    _transition(api, act["id"], "SUBMITTED")
    st, body = _transition(api, act["id"], "APPROVED")
    check("V1. CHECKED + ACCEPTED → ворота пройдены (APPROVED)",
          st == 200 and (body.get("data") or {}).get("status") == "APPROVED", f"st={st}")
    check("V1b. Revenue исходной версии создана утверждением",
          _act_revenue_count(api, act["id"]) == 1)
    approver = (body.get("data") or {}).get("approved_by")

    # каждый критерий, нарушенный по отдельности, блокирует утверждение НОВОЙ версии
    projectA = _mk_project(api)
    wpA = _mk_wp(api, projectA["id"])
    _wp_to_accepted(api, wpA["id"])  # WP ACCEPTED, as-built НЕТ
    actA = _mk_act(api, projectA["id"], wp_id=wpA["id"], amount=500.0)
    _transition(api, actA["id"], "SUBMITTED")
    st, body = _transition(api, actA["id"], "APPROVED")
    check("V2. Критерий as-build нарушен (нет as-built) → отказ 409 BUSINESS_RULE_BLOCKED",
          st == 409 and _err(body)[1] == "BUSINESS_RULE_BLOCKED", f"st={st} code={_err(body)[1]}")

    projectB = _mk_project(api)
    wpB = _mk_wp(api, projectB["id"])
    abB = _mk_asbuilt(api, projectB["id"])
    _asbuilt_check(api, abB["id"], [])
    for t in ("READY", "IN_PROGRESS", "COMPLETED"):  # WP COMPLETED, НЕ ACCEPTED
        api.data("POST", f"/work-packages/{wpB['id']}/transition", {"to_status": t})
    actB = _mk_act(api, projectB["id"], wp_id=wpB["id"], amount=400.0)
    _transition(api, actB["id"], "SUBMITTED")
    st, body = _transition(api, actB["id"], "APPROVED")
    check("V3. Критерий WP нарушен (COMPLETED ≠ ACCEPTED) → отказ 409",
          st == 409 and _err(body)[1] == "BUSINESS_RULE_BLOCKED", f"st={st} code={_err(body)[1]}")

    st, body = api.try_req("PATCH", f"/acts/{act['id']}", {"amount": 99999.0})
    check("V4. PATCH суммы APPROVED-исходной → 409 ACT_AMOUNT_FROZEN",
          st == 409 and _err(body)[1] == "ACT_AMOUNT_FROZEN", f"st={st} code={_err(body)[1]}")

    print("\n▶ C. Коррекция создаёт новую версию, исходная не меняется")
    st, body = api.try_req("POST", f"/acts/{act['id']}/correct", {})
    check("C0. Коррекция без причины → 422 (причина обязательна, D-1)",
          st == 422, f"st={st} body={str(body)[:140]}")
    st, body = api.try_req("POST", f"/acts/{act['id']}/correct",
                           {"reason": "ошибка суммы: забыт монтаж кабельных трасс"})
    check("C1. POST /acts/{id}/correct → 200, пара исходная+новая версия",
          st == 200 and "new_version" in (body.get("data") or body), f"st={st} body={str(body)[:200]}")
    data = body.get("data") or body
    orig, ver2 = data.get("original") or {}, data.get("new_version") or {}
    v2_id = ver2.get("id")
    fresh = api.data("GET", f"/acts/{act['id']}")
    check("C2. Исходная: номер/сумма/дата/approved_by СОХРАНЕНЫ (доказательство D-1)",
          fresh.get("number") == act["number"]
          and abs(float(fresh.get("amount") or 0) - 12000.0) < 0.01
          and fresh.get("act_date") == act_date
          and fresh.get("approved_by") == approver,
          f"fresh={str(fresh)[:220]}")
    check("C3. Исходная: REJECTED + superseded_by_act_id → новая версия",
          fresh.get("status") == "REJECTED" and fresh.get("superseded_by_act_id") == v2_id,
          f"status={fresh.get('status')} sup={fresh.get('superseded_by_act_id')} v2={v2_id}")
    v2 = api.data("GET", f"/acts/{v2_id}")
    check("C4. Новая версия: номер «{исходный}-V2», version_number=2, DRAFT",
          v2.get("number") == f"{act['number']}-V2" and int(v2.get("version_number") or 0) == 2
          and v2.get("status") == "DRAFT",
          f"number={v2.get('number')} ver={v2.get('version_number')} status={v2.get('status')}")
    check("C5. Новая версия: связь с исходной (supersedes_act_id) и причина коррекции",
          v2.get("supersedes_act_id") == act["id"]
          and "кабельных трасс" in str(v2.get("correction_reason") or ""),
          f"sup={v2.get('supersedes_act_id')} reason={str(v2.get('correction_reason'))[:80]}")
    check("C6. Новая версия: сумма-перенос от исходной (12000)",
          abs(float(v2.get("amount") or 0) - 12000.0) < 0.01, f"amount={v2.get('amount')}")
    check("C7. Revenue исходной снята; у новой версии выручки НЕТ (нет двойного счёта)",
          _act_revenue_count(api, act["id"]) == 0 and _act_revenue_count(api, v2_id) == 0,
          f"orig={_act_revenue_count(api, act['id'])} v2={_act_revenue_count(api, v2_id)}")
    st, body = api.try_req("POST", f"/acts/{act['id']}/correct", {"reason": "повторная попытка"})
    check("C8. Повторная коррекция замещённой исходной → 409 ACT_SUPERSEDED",
          st == 409 and _err(body)[1] == "ACT_SUPERSEDED", f"st={st} code={_err(body)[1]}")
    st, body = api.try_req("POST", f"/acts/{actA['id']}/correct", {"reason": "не утверждён"})
    check("C9. Коррекция не-APPROVED акта → 409 ACT_CORRECTION_NOT_APPLICABLE",
          st == 409 and _err(body)[1] == "ACT_CORRECTION_NOT_APPLICABLE", f"st={st} code={_err(body)[1]}")

    print("\n▶ R. Новая версия не становится APPROVED без повторного согласования")
    st, body = api.try_req("PATCH", f"/acts/{v2_id}", {"status": "APPROVED"})
    check("R1. generic PATCH статуса новой версии → 409 ENDPOINT_ONLY (машина не обходится)",
          st == 409 and _err(body)[1] == "WORKFLOW_TRANSITION_REQUIRED", f"st={st} code={_err(body)[1]}")
    v2_fresh = api.data("GET", f"/acts/{v2_id}")
    check("R2. Новая версия всё ещё DRAFT (никакого автоматического APPROVED)",
          v2_fresh.get("status") == "DRAFT", f"status={v2_fresh.get('status')}")
    api.data("PATCH", f"/acts/{v2_id}", {"amount": 15500.0})
    st, _ = _transition(api, v2_id, "SUBMITTED")
    check("R3. PATCH суммы DRAFT-версии разрешён; DRAFT→SUBMITTED — 200", st == 200, f"st={st}")
    st, body = _transition(api, v2_id, "APPROVED")
    check("R4. Ворота D-1 на НОВОЙ версии: тот же проект → CHECKED as-built + ACCEPTED WP → 200",
          st == 200 and (body.get("data") or {}).get("status") == "APPROVED", f"st={st}")
    check("R5. Revenue следует за новой версией (15500, source_id = версия)",
          _act_revenue_count(api, v2_id) == 1 and _act_revenue_count(api, act["id"]) == 0,
          f"v2={_act_revenue_count(api, v2_id)} orig={_act_revenue_count(api, act['id'])}")

    # отказ ворота на новой версии не создаёт финансовых записей
    projectD = _mk_project(api)
    wpD = _mk_wp(api, projectD["id"])
    abD = _mk_asbuilt(api, projectD["id"])
    _asbuilt_check(api, abD["id"], [])
    _wp_to_accepted(api, wpD["id"])
    actD = _mk_act(api, projectD["id"], wp_id=wpD["id"], amount=700.0)
    _transition(api, actD["id"], "SUBMITTED")
    _transition(api, actD["id"], "APPROVED")
    st, body = api.try_req("POST", f"/acts/{actD['id']}/correct", {"reason": "коррекция для отказа"})
    v2D = ((body.get("data") or body).get("new_version") or {}).get("id")
    # ломаем критерий as-built: новая сверка с конфликтом (критерий проекта)
    abD2 = _mk_asbuilt(api, projectD["id"])
    _asbuilt_check(api, abD2["id"], [{"description": "лишняя позиция", "quantity": 1}])
    st, body = _transition(api, v2D, "SUBMITTED")
    st, body = _transition(api, v2D, "APPROVED")
    check("R6. Отказ ворота на новой версии (as-built CONFLICT) → 409, финансовых записей нет",
          st == 409 and _act_revenue_count(api, v2D) == 0 and _act_revenue_count(api, actD["id"]) == 0,
          f"st={st} v2rev={_act_revenue_count(api, v2D)}")

    print("\n▶ F. Обходы закрыты")
    st, body = api.try_req("PATCH", f"/acts/{act['id']}", {"amount": 42.0})
    check("F1. PATCH суммы исходной после коррекции (REJECTED, был утверждён) → 409 ACT_AMOUNT_FROZEN",
          st == 409 and _err(body)[1] == "ACT_AMOUNT_FROZEN", f"st={st} code={_err(body)[1]}")
    st, _ = api.try_req("PATCH", f"/acts/{act['id']}", {"amount": 12000.0})
    check("F2. No-op PATCH (та же сумма) на исходной разрешён (идемпотентно)", st == 200, f"st={st}")
    st, body = _transition(api, act["id"], "DRAFT")
    check("F3. Переход замещённой исходной (REJECTED→DRAFT) → 409 ACT_SUPERSEDED (терминальна)",
          st == 409 and _err(body)[1] == "ACT_SUPERSEDED", f"st={st} code={_err(body)[1]}")
    st, body = api.try_req("DELETE", f"/acts/{act['id']}")
    check("F4. Удаление замещённой исходной → 409 ACT_SUPERSEDED (доказательство сохраняется)",
          st == 409 and _err(body)[1] == "ACT_SUPERSEDED", f"st={st} code={_err(body)[1]}")

    # обычное аннулирование (БЕЗ коррекции) тоже замораживает сумму навсегда
    projectE = _mk_project(api)
    wpE = _mk_wp(api, projectE["id"])
    abE = _mk_asbuilt(api, projectE["id"])
    _asbuilt_check(api, abE["id"], [])
    _wp_to_accepted(api, wpE["id"])
    actE = _mk_act(api, projectE["id"], wp_id=wpE["id"], amount=600.0)
    _transition(api, actE["id"], "SUBMITTED")
    _transition(api, actE["id"], "APPROVED")
    _transition(api, actE["id"], "REJECTED")     # обычное аннулирование, версия НЕ создаётся
    st, body = api.try_req("PATCH", f"/acts/{actE['id']}", {"amount": 1.0})
    check("F5. После обычного аннулирования сумма тоже заморожена (маркер «был утверждён») → 409",
          st == 409 and _err(body)[1] == "ACT_AMOUNT_FROZEN", f"st={st} code={_err(body)[1]}")
    st, _ = _transition(api, actE["id"], "DRAFT")
    check("F6. REJECTED→DRAFT незамещённого акта разрешён (доработка содержания)", st == 200, f"st={st}")
    st, body = api.try_req("PATCH", f"/acts/{actE['id']}", {"amount": 650.0})
    check("F7. PATCH суммы DRAFT-акта, прошедшего утверждение → 409 (заморозка необратима)",
          st == 409 and _err(body)[1] == "ACT_AMOUNT_FROZEN", f"st={st} code={_err(body)[1]}")
    _transition(api, actE["id"], "SUBMITTED")
    st, _ = _transition(api, actE["id"], "APPROVED")
    check("F8. Повторное согласование той же суммы (без изменения) — легально, 200",
          st == 200, f"st={st}")

    # цепочка версий: коррекция утверждённой V2 → V3
    st, body = api.try_req("POST", f"/acts/{v2_id}/correct", {"reason": "вторая коррекция суммы"})
    check("F9. Коррекция утверждённой версии V2 → V3 (цепочка)",
          st == 200 and int(((body.get("data") or body).get("new_version") or {}).get("version_number") or 0) == 3,
          f"st={st} body={str(body)[:180]}")
    v3_id = ((body.get("data") or body).get("new_version") or {}).get("id")
    v2_after = api.data("GET", f"/acts/{v2_id}")
    check("F10. V2 после коррекции: REJECTED, замещена V3, approved_by сохранён",
          v2_after.get("status") == "REJECTED" and v2_after.get("superseded_by_act_id") == v3_id
          and bool(v2_after.get("approved_by")),
          f"status={v2_after.get('status')} sup={v2_after.get('superseded_by_act_id')}")
    check("F11. Revenue: только у актуальной незамещённой версии нет выручки до утверждения; "
          "замещённые версии выручки не имеют",
          _act_revenue_count(api, v2_id) == 0 and _act_revenue_count(api, act["id"]) == 0
          and _act_revenue_count(api, v3_id) == 0,
          f"v1={_act_revenue_count(api, act['id'])} v2={_act_revenue_count(api, v2_id)} v3={_act_revenue_count(api, v3_id)}")
    v3 = api.data("GET", f"/acts/{v3_id}")
    check("F12. V3: номер продолжает цепочку, причина сохранена",
          str(v3.get("number")).endswith("-V3") and bool(v3.get("correction_reason")),
          f"number={v3.get('number')} reason={str(v3.get('correction_reason'))[:60]}")

    print("\n▶ H. История согласования и аудит")
    a_rows = db_rows(db_path, """
        SELECT action, COUNT(*) FROM audit_logs
        WHERE entity_type='act' AND entity_id=?
        GROUP BY action""", (act["id"],))
    actions_v1 = {a: n for a, n in a_rows}
    check("H1. Исходная: audit TRANSITION = 3 (подача, утверждение, аннулирование коррекцией)",
          actions_v1.get("TRANSITION", 0) == 3, f"actions={actions_v1}")
    a2_rows = db_rows(db_path, """
        SELECT action, COUNT(*) FROM audit_logs
        WHERE entity_type='act' AND entity_id=?
        GROUP BY action""", (v2_id,))
    actions_v2 = {a: n for a, n in a2_rows}
    check("H2. Новая версия: audit CORRECT = 1 + TRANSITION ≥ 2 (подача, утверждение)",
          actions_v2.get("CORRECT", 0) == 1 and actions_v2.get("TRANSITION", 0) >= 2,
          f"actions={actions_v2}")
    ann = db_rows(db_path, """
        SELECT new_value FROM audit_logs
        WHERE entity_type='act' AND entity_id=? AND action='TRANSITION'
        ORDER BY created_at DESC LIMIT 1""", (act["id"],))
    check("H3. Аннулирование исходной в аудите содержит ПРИЧИНУ коррекции",
          bool(ann) and "кабельных трасс" in str(ann[0][0]), f"row={str(ann)[:160]}")
    ev = db_rows(db_path, """
        SELECT COUNT(*) FROM outbox_events
        WHERE event_type='ACT_CORRECTED' AND aggregate_id=?""", (v2_id,))
    check("H4. Событие ACT_CORRECTED опубликовано для новой версии", ev[0][0] == 1, f"got={ev[0][0]}")
    hist = db_rows(db_path, "SELECT approved_by FROM acts WHERE id=?", (act["id"],))
    check("H5. approved_by исходной версии сохранён в БД (исторический факт утверждения)",
          bool(hist) and hist[0][0] == approver, f"approved_by={hist[0][0] if hist else None}")
    corr = db_rows(db_path, "SELECT correction_reason, supersedes_act_id, version_number FROM acts WHERE id=?", (v2_id,))
    check("H6. БД новой версии: correction_reason/supersedes/version=2",
          bool(corr) and "кабельных" in str(corr[0][0]) and corr[0][1] == act["id"] and corr[0][2] == 2,
          f"row={str(corr)[:160]}")

    print("\n▶ T. Tenant isolation и RBAC")
    st, body = api.try_req("POST", "/roles", {"name": f"AV-SUB-{TAG}", "permissions": ["execution.read"]})
    sub_role = (body.get("data") or {}).get("id")
    api.try_req("POST", "/users", {
        "username": f"avsub{TAG[-6:]}", "password": "av-user-1",
        "email": f"avsub{TAG[-6:]}@av.example.com", "role_id": sub_role})
    grant(db_path, f"AV-SUB-{TAG}", "execution.submit")
    st, body = api.try_req("POST", "/auth/login",
                           {"email": f"avsub{TAG[-6:]}@av.example.com", "password": "av-user-1"})
    sub_api = Api(token=(body.get("data") or {}).get("access_token"))
    projectT = _mk_project(api)
    wpT = _mk_wp(api, projectT["id"])
    abT = _mk_asbuilt(api, projectT["id"])
    _asbuilt_check(api, abT["id"], [])
    _wp_to_accepted(api, wpT["id"])
    actT = _mk_act(api, projectT["id"], wp_id=wpT["id"], amount=300.0)
    _transition(api, actT["id"], "SUBMITTED")
    _transition(api, actT["id"], "APPROVED")
    st, body = sub_api.try_req("POST", f"/acts/{actT['id']}/correct", {"reason": "submit-only попытка"})
    check("T1. /correct без execution.approve → 403 (approve-сторона, default-deny)",
          st == 403, f"st={st}")
    st, body = api.try_req("POST", "/auth/register", {
        "email": f"{TAG}b@av.example.com", "password": "av-pass-1",
        "first_name": "AV", "last_name": "B", "organization_name": f"{ORG}-B"})
    b_api = Api(token=(body.get("data") or {}).get("access_token"))
    grant(db_path, "OWNER", "execution.submit", "execution.approve")  # OWNER org-B тоже
    st, body = b_api.try_req("POST", f"/acts/{actT['id']}/correct", {"reason": "чужая org"})
    check("T2. Чужая организация: /correct → 404 (изоляция не обходится)", st == 404, f"st={st}")
    st, body = b_api.try_req("PATCH", f"/acts/{actT['id']}", {"amount": 1.0})
    check("T3. Чужая организация: PATCH суммы → 404", st == 404, f"st={st}")


def main() -> int:
    global Api
    if STANDALONE:
        with isolated_backend() as mc:
            os.environ["MC_SMOKE_BASE"] = mc.base
            os.environ["MC_DB_PATH"] = mc.db_path
            from smoke_common import Api as _Api  # noqa: E402
            Api = _Api
            api = _Api()
            register(api, f"{TAG}@av.example.com", ORG)
            run_suite(api, mc.db_path)
    else:
        from smoke_common import Api as _Api  # noqa: E402
        Api = _Api
        api = _Api()
        register(api, f"{TAG}@av.example.com", ORG)
        run_suite(api, MC_DB)

    print(f"\n===== ИТОГ: PASS={CHECKS['n'] - len(failures)} FAIL={len(failures)} =====")
    for f in failures:
        print(f"  FAIL: {f}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
