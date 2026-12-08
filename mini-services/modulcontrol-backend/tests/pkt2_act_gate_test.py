#!/usr/bin/env python3
"""PKT-2 (W5, D-1 + D-6/Z-1): ворота закрывающего акта, заморозка суммы APPROVED,
повторное согласование, раздельные права — изолированный контур.

D-1 (docs/decisions/W5_OWNER_DECISIONS_2026-10-25.md): переход SUBMITTED→APPROVED
требует ОДНОВРЕМЕННО as-built CHECKED (факт: {CHECKED, APPROVED}) и Work Package
ACCEPTED; после APPROVED сумма заморожена (409 ACT_AMOUNT_FROZEN); коррекция —
новая версия и повторное согласование по машине ACT. Серверная реализация в
переходе; отказ не меняет финансовые записи; исторические APPROVED-акты не
перепроверяются (ворота только в момент перехода).

D-6/Z-1: submit/approve — раздельные серверные проверки (машина ACT/AS_BUILT/
WORK_PACKAGE); на ветке PKT-2 реестр ALL_PERMISSIONS ещё не содержит новых ключей
(их владелец — PKT-7, Z-1), поэтому тесты выдают ключи РОЛЯМ ИЗОЛИРОВАННОЙ
тестовой БД напрямую (набор прав читается из БД на каждый запрос — выдача
действует немедленно). Рабочая БД не затрагивается ни при каких условиях.

  G. Ворота D-1: pass при (CHECKED|APPROVED as-built) ∧ ACCEPTED WP;
     отказ при отсутствии/CONFLICT/RECEIVED as-built, WP не ACCEPTED,
     акте без WP, обоих нарушениях; отказ 409 BUSINESS_RULE_BLOCKED не меняет
     акт/Revenue/аудит-fin след; повторная попытка после устранения — 200.
  F. Заморозка: PATCH суммы APPROVED → 409 ACT_AMOUNT_FROZEN; no-op PATCH — 200;
     легальная коррекция (D-1 версионирование, корректирующий коммит W5):
     POST /acts/{id}/correct → НОВАЯ ВЕРСИЯ (отдельная запись, supersedes,
     причина, сумма-перенос) → PATCH суммы версии → SUBMITTED → APPROVED
     (ворота D-1); исходная утверждённая запись сохраняется неизменной
     (approved_by — исторический факт), Revenue следует за версиями;
     замещённая исходная терминальна (переход/удаление → ACT_SUPERSEDED).
  M. Машина ACT: generic PATCH статуса → 409 (ENDPOINT_ONLY сохранён).
  R. Права: submit-only подаёт, но не утверждает (403); approve-only утверждает,
     но не подаёт (403); без обоих — 403 на оба; приёмка WP и утверждение
     as-built требуют approve; org-изоляция переходов (чужая организация → 404).
  A. Аудит/события: TRANSITION + ACT_STATUS_CHANGED на успешных переходах;
     approved_by пишет сервер.

Изоляция: isolated_backend (tempdir БД/storage/offsite), живой :3010 не используется.
"""
from __future__ import annotations

import datetime as dt
import os
import sqlite3
import sys
import uuid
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

TAG = f"P2-{dt.datetime.now():%H%M%S%f}"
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
        "email": email, "password": "pkt2-pass-1", "first_name": "P2",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "pkt2-pass-1"})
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
    """Выдача прав роли В ИЗОЛИРОВАННОЙ тестовой БД (владелец теста).

    Z-1: на ветке PKT-2 реестр ALL_PERMISSIONS не содержит execution.submit/
    execution.approve (их добавляет PKT-7) — серверные проверки проверяем
    прямым выдачей ключей роли собственного изолированного контура. Права
    читаются из БД на каждый запрос — выдача действует немедленно.
    """
    con = sqlite3.connect(db_path)
    try:
        role = con.execute(
            "SELECT id FROM roles WHERE name=? ORDER BY (organization_id IS NULL) DESC LIMIT 1",
            (role_name,)).fetchone()
        if role is None:
            raise RuntimeError(f"роль {role_name} не найдена в изолированной БД")
        for code in codes:
            row = con.execute("SELECT id FROM permissions WHERE code=?", (code,)).fetchone()
            if row is None:
                pid = str(uuid.uuid4())
                con.execute("INSERT INTO permissions (id, code, name, description) VALUES (?,?,?,?)",
                            (pid, code, f"PKT-2 test grant: {code}", "PKT-2 test grant"))
            else:
                pid = row[0]
            con.execute("INSERT OR IGNORE INTO role_permissions (role_id, permission_id) VALUES (?,?)",
                        (role[0], pid))
        con.commit()
    finally:
        con.close()


def _mk_project(api) -> dict:
    return api.data("POST", "/projects", {
        "name": f"Проект ворот акта {TAG}", "description": "изолированный контур PKT-2"})


def _mk_wp(api, project_id: str, name: str = "Монтаж") -> dict:
    # W17-FINAL: execution gate (W16) — документ проекта + permit до WP-переходов
    for _dt, _fn in (("CONTRACT", f"{name}-contract.txt"), ("PERMIT", f"{name}-permit.txt")):
        api.http.post("/documents/upload",
                      files={"file": (_fn, f"gate doc {_dt}".encode(), "text/plain")},
                      data={"document_type": _dt, "entity_type": "PROJECT",
                            "entity_id": project_id})
    return api.data("POST", "/work-packages", {"project_id": project_id, "name": name})


def _wp_to_accepted(api, wp_id: str) -> None:
    for st_target in ("READY", "IN_PROGRESS", "COMPLETED", "ACCEPTED"):
        api.data("POST", f"/work-packages/{wp_id}/transition", {"to_status": st_target})


def _mk_asbuilt(api, project_id: str) -> dict:
    return api.data("POST", "/as-built-documents", {"project_id": project_id})


def _asbuilt_check(api, ab_id: str, items: list[dict]) -> tuple[int, dict]:
    return api.try_req("POST", f"/as-built/{ab_id}/check", {"items": items})


def _mk_act(api, project_id: str, wp_id: str | None = None,
            amount: float | None = 12000.0) -> dict:
    body: dict = {"project_id": project_id, "type": "WORKS",
                  "act_date": dt.date.today().isoformat()}
    if wp_id:
        body["work_package_id"] = wp_id
    if amount is not None:
        body["amount"] = amount
    return api.data("POST", "/acts", body)


def _transition(api, act_id: str, to_status: str):
    return api.try_req("POST", f"/acts/{act_id}/transition", {"to_status": to_status})


def _act_revenue_count(api, act_id: str) -> int:
    rows = api.data("GET", "/revenues?page_size=100")
    items = rows if isinstance(rows, list) else rows.get("items") or rows.get("data") or []
    return len([r for r in items if r.get("source_type") == "ACT" and r.get("source_id") == act_id])


def run_suite(api, db_path: str) -> None:
    # Выдаём OWNER ключи Z-1 (ветка PKT-2 без реестра PKT-7)
    grant(db_path, "OWNER", "execution.submit", "execution.approve")

    print("\n▶ G. Ворота закрывающего акта (D-1)")
    project = _mk_project(api)
    wp = _mk_wp(api, project["id"])
    ab = _mk_asbuilt(api, project["id"])
    st, _ = _asbuilt_check(api, ab["id"], [])   # пустой проект: 0 конфликтов → CHECKED
    check("G0. Сверка as-built (пустой снимок) → CHECKED",
          st == 200, f"st={st}")
    _wp_to_accepted(api, wp["id"])
    act = _mk_act(api, project["id"], wp_id=wp["id"], amount=12000.0)
    st, _ = _transition(api, act["id"], "SUBMITTED")
    check("G0b. DRAFT→SUBMITTED под granted OWNER (submit) — 200", st == 200, f"st={st}")
    st, body = _transition(api, act["id"], "APPROVED")
    check("G1. as-built CHECKED + WP ACCEPTED → ворота пройдены (SUBMITTED→APPROVED 200)",
          st == 200 and (body.get("data") or {}).get("status") == "APPROVED",
          f"st={st} body={str(body)[:160]}")
    check("G1b. approved_by пишет сервер", bool((body.get("data") or {}).get("approved_by")))
    check("G1c. Revenue (ACTUAL, ACT) порождена утверждением",
          _act_revenue_count(api, act["id"]) == 1)

    # as-built в APPROVED — также удовлетворяет D-1 (имплицирует CHECKED)
    project2 = _mk_project(api)
    wp2 = _mk_wp(api, project2["id"])
    ab2 = _mk_asbuilt(api, project2["id"])
    _asbuilt_check(api, ab2["id"], [])
    api.data("POST", f"/as-built/{ab2['id']}/transition", {"to_status": "APPROVED"})
    _wp_to_accepted(api, wp2["id"])
    act2 = _mk_act(api, project2["id"], wp_id=wp2["id"], amount=7000.0)
    _transition(api, act2["id"], "SUBMITTED")
    st, body = _transition(api, act2["id"], "APPROVED")
    check("G2. as-built APPROVED (имплицирует CHECKED) + WP ACCEPTED → 200",
          st == 200, f"st={st} body={str(body)[:140]}")

    # G3: as-built отсутствует
    project3 = _mk_project(api)
    wp3 = _mk_wp(api, project3["id"])
    _wp_to_accepted(api, wp3["id"])
    act3 = _mk_act(api, project3["id"], wp_id=wp3["id"], amount=5000.0)
    _transition(api, act3["id"], "SUBMITTED")
    st, body = _transition(api, act3["id"], "APPROVED")
    code3 = (body.get("error") or {}).get("code")
    check("G3. as-built отсутствует → отказ 409 BUSINESS_RULE_BLOCKED",
          st == 409 and code3 == "BUSINESS_RULE_BLOCKED", f"st={st} code={code3}")
    check("G3b. Акт остался SUBMITTED после отказа ворота",
          api.data("GET", f"/acts/{act3['id']}").get("status") == "SUBMITTED")

    # G4: as-built CONFLICT
    project4 = _mk_project(api)
    wp4 = _mk_wp(api, project4["id"])
    ab4 = _mk_asbuilt(api, project4["id"])
    _asbuilt_check(api, ab4["id"], [{"description": "чужая позиция", "quantity": 1}])
    st_ab, body_ab = api.try_req("GET", f"/as-built-documents/{ab4['id']}")
    ab4_status = (body_ab.get("data") or {}).get("status") if st_ab == 200 else None
    _wp_to_accepted(api, wp4["id"])
    act4 = _mk_act(api, project4["id"], wp_id=wp4["id"], amount=4000.0)
    _transition(api, act4["id"], "SUBMITTED")
    st, body = _transition(api, act4["id"], "APPROVED")
    check("G4. as-built CONFLICT → отказ 409",
          st == 409 and ab4_status == "CONFLICT", f"st={st} ab={ab4_status}")

    # G5: as-built RECEIVED (не сверялся)
    project5 = _mk_project(api)
    wp5 = _mk_wp(api, project5["id"])
    _mk_asbuilt(api, project5["id"])  # остаётся RECEIVED
    _wp_to_accepted(api, wp5["id"])
    act5 = _mk_act(api, project5["id"], wp_id=wp5["id"], amount=3000.0)
    _transition(api, act5["id"], "SUBMITTED")
    st, _ = _transition(api, act5["id"], "APPROVED")
    check("G5. as-built RECEIVED → отказ 409", st == 409, f"st={st}")

    # G6: WP не ACCEPTED (COMPLETED)
    project6 = _mk_project(api)
    wp6 = _mk_wp(api, project6["id"])
    ab6 = _mk_asbuilt(api, project6["id"])
    _asbuilt_check(api, ab6["id"], [])
    for st_target in ("READY", "IN_PROGRESS", "COMPLETED"):
        api.data("POST", f"/work-packages/{wp6['id']}/transition", {"to_status": st_target})
    act6 = _mk_act(api, project6["id"], wp_id=wp6["id"], amount=2000.0)
    _transition(api, act6["id"], "SUBMITTED")
    st, body = _transition(api, act6["id"], "APPROVED")
    check("G6. WP COMPLETED (не ACCEPTED) → отказ 409 с указанием статуса пакета",
          st == 409 and "COMPLETED" in str((body.get("error") or {}).get("message", "")),
          f"st={st} msg={str((body.get('error') or {}).get('message'))[:120]}")

    # G7: оба условия нарушены → отказ с обеими причинами
    project7 = _mk_project(api)
    wp7 = _mk_wp(api, project7["id"])
    act7 = _mk_act(api, project7["id"], wp_id=wp7["id"], amount=1000.0)
    _transition(api, act7["id"], "SUBMITTED")
    st, body = _transition(api, act7["id"], "APPROVED")
    msg7 = str((body.get("error") or {}).get("message", ""))
    check("G7. Оба условия нарушены → отказ, упомянуты и as-built, и пакет работ",
          st == 409 and "as-built" in msg7 and "пакет работ" in msg7,
          f"st={st} msg={msg7[:200]}")

    # G8: акт без work_package_id
    project8 = _mk_project(api)
    ab8 = _mk_asbuilt(api, project8["id"])
    _asbuilt_check(api, ab8["id"], [])
    act8 = _mk_act(api, project8["id"], wp_id=None, amount=900.0)
    _transition(api, act8["id"], "SUBMITTED")
    st, _ = _transition(api, act8["id"], "APPROVED")
    check("G8. Акт без привязки к пакету работ → отказ 409", st == 409, f"st={st}")

    # G9: отказ ворота не меняет финансовые записи
    rev_before = _act_revenue_count(api, act3["id"])
    act3_after = api.data("GET", f"/acts/{act3['id']}")
    audit_fin = db_rows(db_path, """
        SELECT COUNT(*) FROM audit_logs
        WHERE entity_type='act' AND entity_id=? AND action='TRANSITION'""", (act3["id"],))[0][0]
    check("G9. После отказа ворота: Revenue акта не создана, статус SUBMITTED, "
          "успешных TRANSITION нет (только SUBMIT)",
          rev_before == 0 and act3_after.get("status") == "SUBMITTED" and audit_fin == 1,
          f"rev={rev_before} status={act3_after.get('status')} transitions={audit_fin}")

    # G10: устранение нарушений → повторная попытка проходит (без обхода).
    # WP wp3 уже ACCEPTED (принят в G3) — нарушение было только в as-built.
    ab3 = _mk_asbuilt(api, project3["id"])
    _asbuilt_check(api, ab3["id"], [])
    st, body = _transition(api, act3["id"], "APPROVED")
    check("G10. После устранения (as-built CHECKED + WP ACCEPTED) повторный переход → 200",
          st == 200, f"st={st} body={str(body)[:140]}")

    print("\n▶ F. Заморозка суммы APPROVED (D-1 п.2-3)")
    st, body = api.try_req("PATCH", f"/acts/{act['id']}", {"amount": 99999.0})
    code_f = (body.get("error") or {}).get("code")
    check("F1. PATCH суммы APPROVED-акта → 409 ACT_AMOUNT_FROZEN",
          st == 409 and code_f == "ACT_AMOUNT_FROZEN", f"st={st} code={code_f}")
    check("F1b. Сумма не изменилась после отказа",
          float(api.data("GET", f"/acts/{act['id']}").get("amount") or 0) == 12000.0)
    st, _ = api.try_req("PATCH", f"/acts/{act['id']}", {"amount": 12000.0})
    check("F2. No-op PATCH (та же сумма) разрешён (идемпотентно)", st == 200, f"st={st}")
    st, body = api.try_req("PATCH", f"/acts/{act['id']}", {"number": act["number"], "type": "WORKS"})
    check("F2b. PATCH без amount на APPROVED — не затрагивается заморозкой",
          st in (200, 422), f"st={st}")

    # Легальная коррекция (корректирующий коммит W5, D-1 версионирование):
    # НОВАЯ ВЕРСИЯ — отдельная запись через POST /acts/{id}/correct; исходная
    # утверждённая запись сохраняется неизменной; повторное согласование —
    # штатная машина ACT на новой версии.
    st, body = api.try_req("POST", f"/acts/{act['id']}/correct",
                           {"reason": "коррекция суммы: новая версия (D-1)"})
    check("F3a. POST /acts/{id}/correct → 200: новая версия создана (execution.approve)",
          st == 200, f"st={st} body={str(body)[:200]}")
    ver2 = (((body.get("data") or {}).get("new_version")) or {})
    v2_id = ver2.get("id")
    v2 = api.data("GET", f"/acts/{v2_id}")
    orig_after = api.data("GET", f"/acts/{act['id']}")
    check("F3b. Исходная: REJECTED, approved_by СОХРАНЁН, superseded_by_act_id → V2 (доказательство)",
          orig_after.get("status") == "REJECTED" and bool(orig_after.get("approved_by"))
          and orig_after.get("superseded_by_act_id") == v2_id,
          f"status={orig_after.get('status')} approved_by={orig_after.get('approved_by')}")
    check("F3c. Revenue исходной снята при коррекции", _act_revenue_count(api, act["id"]) == 0,
          f"rows={_act_revenue_count(api, act['id'])}")
    check("F3d. Новая версия: -V2/version=2/DRAFT/supersedes/причина/сумма-перенос 12000",
          v2.get("number") == f"{act['number']}-V2" and int(v2.get("version_number") or 0) == 2
          and v2.get("status") == "DRAFT" and v2.get("supersedes_act_id") == act["id"]
          and bool(v2.get("correction_reason"))
          and abs(float(v2.get("amount") or 0) - 12000.0) < 0.01,
          f"v2={str(v2)[:220]}")
    st, _ = api.try_req("PATCH", f"/acts/{v2_id}", {"amount": 15500.0})
    check("F3e. PATCH суммы новой версии (DRAFT) разрешён", st == 200, f"st={st}")
    _transition(api, v2_id, "SUBMITTED")
    st, body = _transition(api, v2_id, "APPROVED")
    check("F3f. Повторное согласование НОВОЙ версии (машина ACT + ворота D-1) → APPROVED",
          st == 200, f"st={st} body={str(body)[:160]}")
    check("F3g. Revenue следует за новой версией (15500), без заднего пересчёта исходной",
          _act_revenue_count(api, v2_id) == 1 and _act_revenue_count(api, act["id"]) == 0,
          f"v2={_act_revenue_count(api, v2_id)} orig={_act_revenue_count(api, act['id'])}")
    st, body = api.try_req("PATCH", f"/acts/{v2_id}", {"amount": 42.0})
    check("F3h. После повторного APPROVED сумма новой версии снова заморожена (409)",
          st == 409 and (body.get("error") or {}).get("code") == "ACT_AMOUNT_FROZEN", f"st={st}")
    st, body = _transition(api, act["id"], "DRAFT")
    check("F4. Замещённая исходная терминальна: REJECTED→DRAFT → 409 ACT_SUPERSEDED",
          st == 409 and (body.get("error") or {}).get("code") == "ACT_SUPERSEDED", f"st={st}")
    st, body = api.try_req("PATCH", f"/acts/{act['id']}", {"amount": 999.0})
    check("F4b. PATCH суммы замещённой исходной (REJECTED, был утверждён) → 409",
          st == 409 and (body.get("error") or {}).get("code") == "ACT_AMOUNT_FROZEN", f"st={st}")

    print("\n▶ M. Машина ACT: обходы")
    st, body = api.try_req("PATCH", f"/acts/{act2['id']}", {"status": "REJECTED"})
    check("M1. generic PATCH статуса → 409 WORKFLOW_TRANSITION_REQUIRED (ENDPOINT_ONLY сохранён)",
          st == 409 and (body.get("error") or {}).get("code") == "WORKFLOW_TRANSITION_REQUIRED",
          f"st={st}")
    st, _ = api.try_req("POST", "/acts", {
        "project_id": project["id"], "type": "WORKS", "status": "APPROVED", "amount": 1})
    check("M2. POST /acts со статусом APPROVED → 422 (рождение только DRAFT)", st == 422, f"st={st}")

    print("\n▶ R. Раздельные права (D-6/Z-1) и изоляция")
    # submit-only роль
    st, body = api.try_req("POST", "/roles", {
        "name": f"P2-SUB-{TAG}", "permissions": ["execution.read"]})
    sub_role = (body.get("data") or {}).get("id")
    st, body = api.try_req("POST", "/users", {
        "username": f"p2sub{TAG[-6:]}", "password": "pkt2-user-1",
        "email": f"p2sub{TAG[-6:]}@pkt2.example.com", "role_id": sub_role})
    sub_email = f"p2sub{TAG[-6:]}@pkt2.example.com"
    grant(db_path, f"P2-SUB-{TAG}", "execution.submit")
    # approve-only роль
    st, body = api.try_req("POST", "/roles", {
        "name": f"P2-APP-{TAG}", "permissions": ["execution.read"]})
    app_role = (body.get("data") or {}).get("id")
    st, body = api.try_req("POST", "/users", {
        "username": f"p2app{TAG[-6:]}", "password": "pkt2-user-1",
        "email": f"p2app{TAG[-6:]}@pkt2.example.com", "role_id": app_role})
    app_email = f"p2app{TAG[-6:]}@pkt2.example.com"
    grant(db_path, f"P2-APP-{TAG}", "execution.approve")
    # роль без ключей
    st, body = api.try_req("POST", "/roles", {
        "name": f"P2-NONE-{TAG}", "permissions": ["execution.read"]})
    none_role = (body.get("data") or {}).get("id")
    st, body = api.try_req("POST", "/users", {
        "username": f"p2none{TAG[-6:]}", "password": "pkt2-user-1",
        "email": f"p2none{TAG[-6:]}@pkt2.example.com", "role_id": none_role})
    none_email = f"p2none{TAG[-6:]}@pkt2.example.com"

    st, body = api.try_req("POST", "/auth/login", {"email": sub_email, "password": "pkt2-user-1"})
    sub_api = Api(token=(body.get("data") or {}).get("access_token"))
    st, body = api.try_req("POST", "/auth/login", {"email": app_email, "password": "pkt2-user-1"})
    app_api = Api(token=(body.get("data") or {}).get("access_token"))
    st, body = api.try_req("POST", "/auth/login", {"email": none_email, "password": "pkt2-user-1"})
    none_api = Api(token=(body.get("data") or {}).get("access_token"))

    projectR = _mk_project(api)
    wpR = _mk_wp(api, projectR["id"])
    abR = _mk_asbuilt(api, projectR["id"])
    _asbuilt_check(api, abR["id"], [])
    _wp_to_accepted(api, wpR["id"])
    actR = _mk_act(api, projectR["id"], wp_id=wpR["id"], amount=800.0)

    st, _ = sub_api.try_req("POST", f"/acts/{actR['id']}/transition", {"to_status": "SUBMITTED"})
    check("R1. submit-only: DRAFT→SUBMITTED разрешён", st == 200, f"st={st}")
    st, body = sub_api.try_req("POST", f"/acts/{actR['id']}/transition", {"to_status": "APPROVED"})
    check("R2. submit-only: SUBMITTED→APPROVED запрещён (403, одно не даёт другого)",
          st == 403, f"st={st}")
    st, _ = app_api.try_req("POST", f"/acts/{actR['id']}/transition", {"to_status": "APPROVED"})
    check("R3. approve-only: SUBMITTED→APPROVED разрешён", st == 200, f"st={st}")
    st, _ = app_api.try_req("POST", f"/acts/{actR['id']}/transition", {"to_status": "REJECTED"})
    check("R4. approve-only: аннулирование APPROVED→REJECTED разрешено (утверждающая сторона)",
          st == 200, f"st={st}")
    st, _ = app_api.try_req("POST", f"/acts/{actR['id']}/transition", {"to_status": "DRAFT"})
    check("R5. approve-only: REJECTED→DRAFT (доработка содержания) — 403 (нужно execution.update)",
          st == 403, f"st={st}")
    actD = _mk_act(api, projectR["id"], wp_id=None, amount=555.0)  # DRAFT-акт владельца
    st, _ = none_api.try_req("POST", f"/acts/{actD['id']}/transition", {"to_status": "SUBMITTED"})
    check("R6. Роль без ключей: подача запрещена (403, default-deny)", st == 403, f"st={st}")

    # Приёмка WP и утверждение as-built требуют approve
    # (операционные переходы WP — execution.update: их делает OWNER;
    #  приёмка результата COMPLETED→ACCEPTED — execution.approve: split ниже)
    projectR2 = _mk_project(api)
    wpR2 = _mk_wp(api, projectR2["id"])
    api.data("POST", f"/work-packages/{wpR2['id']}/transition", {"to_status": "READY"})
    api.data("POST", f"/work-packages/{wpR2['id']}/transition", {"to_status": "IN_PROGRESS"})
    api.data("POST", f"/work-packages/{wpR2['id']}/transition", {"to_status": "COMPLETED"})
    st, _ = sub_api.try_req("POST", f"/work-packages/{wpR2['id']}/transition",
                            {"to_status": "ACCEPTED"})
    check("R7. submit-only: COMPLETED→ACCEPTED (приёмка WP) запрещена (403)",
          st == 403, f"st={st}")
    st, _ = app_api.try_req("POST", f"/work-packages/{wpR2['id']}/transition",
                            {"to_status": "ACCEPTED"})
    check("R8. approve-only: приёмка WP разрешена (approve)", st == 200, f"st={st}")
    abR2 = _mk_asbuilt(api, projectR2["id"])
    _asbuilt_check(api, abR2["id"], [])
    st, _ = sub_api.try_req("POST", f"/as-built/{abR2['id']}/transition",
                            {"to_status": "APPROVED"})
    check("R9. submit-only: CHECKED→APPROVED as-built запрещён (403)", st == 403, f"st={st}")
    st, _ = app_api.try_req("POST", f"/as-built/{abR2['id']}/transition",
                            {"to_status": "APPROVED"})
    check("R10. approve-only: утверждение as-built разрешено (approve)", st == 200, f"st={st}")

    # Tenant isolation: чужая организация
    st, body = api.try_req("POST", "/auth/register", {
        "email": f"{TAG}b@pkt2.example.com", "password": "pkt2-pass-1",
        "first_name": "P2", "last_name": "B", "organization_name": f"{ORG}-B"})
    b_api = Api(token=(body.get("data") or {}).get("access_token"))
    grant(db_path, "OWNER", "execution.submit", "execution.approve")  # OWNER org-B тоже
    st, _ = b_api.try_req("POST", f"/acts/{act['id']}/transition", {"to_status": "REJECTED"})
    check("R11. Чужая организация: переход акта → 404 (изоляция не обходится)", st == 404, f"st={st}")
    st, _ = b_api.try_req("PATCH", f"/acts/{act['id']}", {"amount": 1.0})
    check("R12. Чужая организация: PATCH акта → 404", st == 404, f"st={st}")

    print("\n▶ A. Аудит и события")
    transitions = db_rows(db_path, """
        SELECT action, COUNT(*) FROM audit_logs
        WHERE entity_type='act' AND entity_id=?
        GROUP BY action""", (act["id"],))
    actions = {a: n for a, n in transitions}
    check("A1. audit TRANSITION исходной = 3 (подача, утверждение, аннулирование коррекцией)",
          actions.get("TRANSITION", 0) == 3, f"actions={actions}")
    events = db_rows(db_path, """
        SELECT COUNT(*) FROM outbox_events
        WHERE event_type='ACT_STATUS_CHANGED' AND aggregate_id=?""", (act["id"],))
    check("A2. outbox ACT_STATUS_CHANGED на переходах исходной (3)", events[0][0] == 3, f"got={events[0][0]}")
    corr_ev = db_rows(db_path, """
        SELECT COUNT(*) FROM outbox_events
        WHERE event_type='ACT_CORRECTED' AND aggregate_id=?""", (v2_id,))
    check("A2b. outbox ACT_CORRECTED опубликован для новой версии", corr_ev[0][0] == 1,
          f"got={corr_ev[0][0]}")
    approved_rows = db_rows(db_path, "SELECT approved_by FROM acts WHERE id=?", (act["id"],))
    check("A3. approved_by заполнен сервером и СОХРАНЁН как исторический факт",
          bool(approved_rows and approved_rows[0][0]))


def main() -> int:
    global Api
    if STANDALONE:
        with isolated_backend() as mc:
            os.environ["MC_SMOKE_BASE"] = mc.base
            os.environ["MC_DB_PATH"] = mc.db_path
            from smoke_common import Api as _Api  # noqa: E402
            Api = _Api
            api = _Api()
            register(api, f"{TAG}@pkt2.example.com", ORG)
            run_suite(api, mc.db_path)
    else:
        from smoke_common import Api as _Api  # noqa: E402
        Api = _Api
        api = _Api()
        register(api, f"{TAG}@pkt2.example.com", ORG)
        run_suite(api, MC_DB)

    print(f"\n===== ИТОГ: PASS={CHECKS['n'] - len(failures)} FAIL={len(failures)} =====")
    for f in failures:
        print(f"  FAIL: {f}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
