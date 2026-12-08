#!/usr/bin/env python3
"""REGRESSION: жизненный цикл закрывающего документа — ACT (продуктовый цикл
«исполнение → закрывающие документы → признанная выручка», ТЗ W7).

Изолированный контур (шаблон FINAL HARDENING §5): реальный uvicorn-подпроцесс
на случайном порту + tempdir-SQLite. Живой :3010, рабочая БД и постоянный
SMOKE-контур не используются.

Что фиксируется (roadmap §15):
  A. Статус-машина ACT: DRAFT→SUBMITTED→APPROVED/REJECTED, APPROVED→REJECTED
     (аннулирование), REJECTED→DRAFT (доработка).
     - POST /acts создаёт только DRAFT (initial-only, workflow_entity);
     - generic PATCH статуса → 409 WORKFLOW_TRANSITION_REQUIRED (ENDPOINT_ONLY);
     - переходы — только POST /acts/{id}/transition; approved_by пишет сервер;
     - SUBMITTED→APPROVED требует amount > 0 (защита канона признанной
       выручки; коррекции — путь D-3/D-7).
  B. Финансовая синхронизация (существующий контракт P1.5 сохранён):
     APPROVED-акт → производная Revenue(ACTUAL, source_type=ACT); изменение
     суммы синхронно; аннулирование/доработка снимают; удаление снимает.
  C. Права и изоляция: без execution.update → 403; чужая организация → 404;
     акт не может ссылаться на чужой проект / чужой пакет работ (422).
  D. История и события: audit TRANSITION на каждый переход; outbox
     ACT_STATUS_CHANGED; GET-чистота (списки/чтение ничего не пишут).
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

Api = None  # ленивый импорт smoke_common.Api — только после установки MC_SMOKE_BASE

TAG = f"ALC-{dt.datetime.now():%H%M%S%f}"
ORG = f"{TAG}-org"
failures: list[str] = []
CHECKS = {"n": 0}


def check(name: str, passed: bool, detail: str = "") -> None:
    CHECKS["n"] += 1
    print(f"[{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")


def register(api, email: str, org: str) -> str:
    """Новая организация + OWNER (каждая регистрация = отдельный tenant)."""
    st, body = api.try_req("POST", "/auth/register", {
        "email": email, "password": "acts-pass-1", "first_name": "ALC",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "acts-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2}")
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


def _mk_project(api) -> dict:
    return api.data("POST", "/projects", {
        "name": f"Проект актов {TAG}", "description": "изолированный контур ACT"})


def _mk_act(api, project_id: str, amount: float | None = 12000.0, **extra) -> dict:
    body = {"project_id": project_id, "type": "WORKS",
            "act_date": dt.date.today().isoformat()}
    if amount is not None:
        body["amount"] = amount
    body.update(extra)
    return api.data("POST", "/acts", body)


def _act_revenues(api, act_id: str) -> list[dict]:
    rows = api.data("GET", "/revenues?page_size=100")
    items = rows if isinstance(rows, list) else rows.get("items") or rows.get("data") or []
    return [r for r in items if r.get("source_type") == "ACT" and r.get("source_id") == act_id]


def _transition(api, act_id: str, to_status: str, expect=None, note: str | None = None):
    body: dict = {"to_status": to_status}
    if note:
        body["note"] = note
    if expect is None:
        data = api.data("POST", f"/acts/{act_id}/transition", body)
        return 200, (data if isinstance(data, dict) else {})
    return api.try_req("POST", f"/acts/{act_id}/transition", body)


def run_suite(api, db_path: str) -> None:
    # PKT-2/D-6 (Z-1): раздельные права подачи/утверждения. На ветке PKT-2 реестр
    # ALL_PERMISSIONS ещё не содержит execution.submit/approve (их добавляет PKT-7),
    # поэтому ключи выдаются роли OWNER ИЗОЛИРОВАННОЙ тестовой БД (набор прав
    # читается из БД на каждый запрос). Семантика проверок не ослабляется.
    from pkt_grants import grant
    grant(db_path, "OWNER", "execution.submit", "execution.approve")
    owner_user_id = None
    me = api.data("GET", "/auth/me")
    owner_user_id = (me.get("user") or me).get("id") if isinstance(me, dict) else None
    if not owner_user_id:
        # запасной путь: payload /auth/me различается — берём из ответа регистрации нельзя,
        # поэтому проверяем только непустоту при утверждении (approved_by != None)
        owner_user_id = None

    # ------------------------------------------------------------------
    print("\n▶ A. Статус-машина ACT")
    project = _mk_project(api)
    # PKT-2/D-1 (W5): проект удовлетворяет воротам закрывающего акта — as-built
    # CHECKED и пакет работ ACCEPTED (утверждаемые акты набора проходят ворота;
    # сами ворота D-1 — отдельный набор tests/pkt2_act_gate_test.py).
    # W17-FINAL: execution gate (W16) — документ проекта + permit до WP-переходов
    for _dt, _fn in (("CONTRACT", "acts-lc-contract.txt"), ("PERMIT", "acts-lc-permit.txt")):
        api.http.post("/documents/upload",
                      files={"file": (_fn, f"gate doc {_dt}".encode(), "text/plain")},
                      data={"document_type": _dt, "entity_type": "PROJECT",
                            "entity_id": project["id"]})
    wp = api.data("POST", "/work-packages", {"project_id": project["id"], "name": "Монтаж ALC"})
    for t in ("READY", "IN_PROGRESS", "COMPLETED", "ACCEPTED"):
        api.data("POST", f"/work-packages/{wp['id']}/transition", {"to_status": t})
    ab_alc = api.data("POST", "/as-built-documents", {"project_id": project["id"]})
    api.data("POST", f"/as-built/{ab_alc['id']}/check", {"items": []})

    a1 = _mk_act(api, project["id"], work_package_id=wp["id"])
    check("A1. POST /acts создаёт DRAFT с автономером ACT-",
          a1.get("status") == "DRAFT" and str(a1.get("number", "")).startswith("ACT-"),
          f"status={a1.get('status')} number={a1.get('number')}")

    st, body = api.try_req("POST", "/acts", {
        "project_id": project["id"], "type": "WORKS", "status": "APPROVED", "amount": 1})
    check("A2. POST /acts со статусом APPROVED → 422 (рождение только в начальном состоянии)",
          st == 422, f"status={st} code={body.get('error', {}).get('code')}")

    st, body = api.try_req("PATCH", f"/acts/{a1['id']}", {"status": "APPROVED"})
    code = (body.get("error") or {}).get("code")
    check("A3. generic PATCH статуса акта → 409 WORKFLOW_TRANSITION_REQUIRED (ENDPOINT_ONLY)",
          st == 409 and code == "WORKFLOW_TRANSITION_REQUIRED", f"status={st} code={code}")
    required = str(((body.get("error") or {}).get("details") or {}).get("required_action") or "")
    check("A3b. 409 подсказывает легальный путь POST /acts/{{id}}/transition",
          "/acts/" in required and "transition" in required, f"required_action={required!r}")

    st, body = api.try_req("POST", f"/acts/{a1['id']}/transition", {"to_status": "APPROVED"})
    check("A4. DRAFT→APPROVED напрямую → 422 (переход отсутствует в машине)",
          st == 422, f"status={st} code={(body.get('error') or {}).get('code')}")

    st, body = api.try_req("PATCH", f"/acts/{a1['id']}", {"amount": -500})
    check("A5. сумма редактируется generic PATCH (write_fields) до утверждения",
          st == 200, f"status={st}")
    api.data("PATCH", f"/acts/{a1['id']}", {"amount": 12000})

    st, body = _transition(api, a1["id"], "SUBMITTED")
    check("A6. DRAFT→SUBMITTED (подача) — легальный переход", st == 200 and body.get("status") == "SUBMITTED",
          f"status={st} body={str(body)[:120]}")

    no_amount = _mk_act(api, project["id"], amount=None, work_package_id=wp["id"])
    _transition(api, no_amount["id"], "SUBMITTED")
    st, body = _transition(api, no_amount["id"], "APPROVED", expect=422)
    check("A7. утверждение акта без суммы → 422 (APPROVED формирует признанную выручку)",
          st == 422, f"status={st} detail={str(body)[:140]}")

    neg = _mk_act(api, project["id"], amount=-100, work_package_id=wp["id"])
    _transition(api, neg["id"], "SUBMITTED")
    st, body = _transition(api, neg["id"], "APPROVED", expect=422)
    check("A8. утверждение акта с отрицательной суммой → 422 (коррекции — путь D-3/D-7)",
          st == 422, f"status={st} detail={str(body)[:140]}")

    st, body = _transition(api, a1["id"], "APPROVED")
    check("A9. SUBMITTED→APPROVED — утверждён; approved_by записан сервером",
          st == 200 and body.get("status") == "APPROVED", f"status={st} body={str(body)[:140]}")
    a1_fresh = api.data("GET", f"/acts/{a1['id']}")
    approved_by = a1_fresh.get("approved_by")
    check("A9b. approved_by непуст и == утверждающему (OWNER контура)",
          bool(approved_by) and (owner_user_id is None or approved_by == owner_user_id),
          f"approved_by={approved_by} owner={owner_user_id}")

    st, body = api.try_req("POST", f"/acts/{a1['id']}/transition", {"to_status": "APPROVED"})
    check("A10. повторное APPROVED→APPROVED → 422 (идемпотентность машины, не no-op)",
          st == 422, f"status={st}")
    st, body = api.try_req("POST", f"/acts/{a1['id']}/transition", {"to_status": "SUBMITTED"})
    check("A11. APPROVED→SUBMITTED → 422 (обратный переход машины нет)",
          st == 422, f"status={st}")

    # ------------------------------------------------------------------
    print("\n▶ B. Финансовая синхронизация (P1.5 сохранён)")
    revs = _act_revenues(api, a1["id"])
    check("B1. APPROVED-акт → ровно одна производная Revenue(ACTUAL)",
          len(revs) == 1 and revs[0].get("status") == "ACTUAL", f"rows={len(revs)}")
    if revs:
        check("B1b. сумма Revenue == сумме акта",
              abs(float(revs[0].get("amount") or 0) - 12000.0) < 0.01,
              f"amount={revs[0].get('amount')}")

    # PKT-2/D-1 (W5): прямое изменение суммы УТВЕРЖДЁННОГО акта заморожено —
    # 409 ACT_AMOUNT_FROZEN. Легальная коррекция (корректирующий коммит W5,
    # версионирование D-1) = ОТДЕЛЬНАЯ ЗАПИСЬ-ВЕРСИЯ через POST /acts/{id}/correct:
    # исходная утверждённая запись сохраняется неизменной (сумма/номер/
    # approved_by — доказательство), новая версия N+1 проходит повторное
    # согласование по машине ACT. Прежняя семантика синхронности Revenue
    # сохраняется на легальном пути и проверяется ниже (B2a); заморозка — в
    # tests/pkt2_act_gate_test.py (F-секция), версионные инварианты — в
    # tests/pkt2_act_versioning_test.py.
    st_f, body_f = api.try_req("PATCH", f"/acts/{a1['id']}", {"amount": 9000})
    check("B2. прямое изменение суммы APPROVED-акта → 409 ACT_AMOUNT_FROZEN (D-1)",
          st_f == 409 and (body_f.get("error") or {}).get("code") == "ACT_AMOUNT_FROZEN",
          f"status={st_f} body={str(body_f)[:140]}")
    # Легальная коррекция (та же сумма 9000, что и раньше в этом наборе):
    st_c, body_c = api.try_req("POST", f"/acts/{a1['id']}/correct",
                               {"reason": "коррекция суммы: новая версия (D-1)"})
    check("B2-pre. POST /acts/{id}/correct → 200 (новая версия создана)",
          st_c == 200, f"status={st_c} body={str(body_c)[:160]}")
    v2 = (((body_c.get("data") or {}).get("new_version")) or {})
    v2_id = v2.get("id")
    a1_after = api.data("GET", f"/acts/{a1['id']}")
    check("B2-pre2. исходная сохранена как доказательство: REJECTED, сумма 12000, "
          "approved_by сохранён, superseded_by_act_id → версия",
          a1_after.get("status") == "REJECTED"
          and abs(float(a1_after.get("amount") or 0) - 12000.0) < 0.01
          and bool(a1_after.get("approved_by"))
          and a1_after.get("superseded_by_act_id") == v2_id,
          f"status={a1_after.get('status')} amount={a1_after.get('amount')} "
          f"approved_by={a1_after.get('approved_by')}")
    api.data("PATCH", f"/acts/{v2_id}", {"amount": 9000})
    _transition(api, v2_id, "SUBMITTED")
    _transition(api, v2_id, "APPROVED")
    revs = _act_revenues(api, v2_id)
    check("B2a. коррекция новой версией → Revenue версии (9000), без дублей; "
          "исходная выручки не имеет",
          len(revs) == 1 and abs(float(revs[0].get("amount") or 0) - 9000.0) < 0.01
          and len(_act_revenues(api, a1["id"])) == 0,
          f"rows={len(revs)} amounts={[r.get('amount') for r in revs]} "
          f"orig={len(_act_revenues(api, a1['id']))}")

    summary = api.data("GET", f"/projects/{project['id']}/finance-summary")
    actual_revenue = float(((summary.get("actual") or {}).get("revenue")) or 0)
    check("B3. finance-summary actual.revenue признаёт ровно сумму утверждённого акта",
          abs(actual_revenue - 9000.0) < 0.01, f"actual.revenue={actual_revenue}")

    _transition(api, v2_id, "REJECTED", note="аннулирование закрывающего документа")
    check("B4. APPROVED→REJECTED (аннулирование актуальной версии) → Revenue снята",
          len(_act_revenues(api, v2_id)) == 0 and len(_act_revenues(api, a1["id"])) == 0,
          f"rows={_act_revenues(api, v2_id)}")
    a1_fresh = api.data("GET", f"/acts/{a1['id']}")
    v2_fresh = api.data("GET", f"/acts/{v2_id}")
    # D-1 версионирование (корректирующий коммит W5): approved_by — ИСТОРИЧЕСКИЙ
    # факт последнего утверждения, при аннулировании НЕ очищается (иначе смена
    # статуса стирала бы доказательство утверждения и маркер заморозки суммы).
    check("B4b. после аннулирования approved_by СОХРАНЁН как исторический факт (D-1)",
          bool(a1_fresh.get("approved_by")) and bool(v2_fresh.get("approved_by")),
          f"v1={a1_fresh.get('approved_by')} v2={v2_fresh.get('approved_by')}")
    st_sup, body_sup = _transition(api, a1["id"], "DRAFT", expect=409)
    check("B5-pre. замещённая исходная терминальна: REJECTED→DRAFT → 409 ACT_SUPERSEDED",
          st_sup == 409 and (body_sup.get("error") or {}).get("code") == "ACT_SUPERSEDED",
          f"status={st_sup} code={(body_sup.get('error') or {}).get('code')}")
    _transition(api, v2_id, "DRAFT")
    st, body = _transition(api, v2_id, "APPROVED", expect=422)
    check("B5. REJECTED→DRAFT (доработка); DRAFT→APPROVED по-прежнему 422",
          st == 422, f"status={st}")
    _transition(api, v2_id, "SUBMITTED")
    _transition(api, v2_id, "APPROVED")
    revs = _act_revenues(api, v2_id)
    check("B6. полный цикл доработки версии → Revenue создана снова (1 запись)",
          len(revs) == 1 and abs(float(revs[0].get("amount") or 0) - 9000.0) < 0.01,
          f"rows={len(revs)}")

    st_del, body_del = api.try_req("DELETE", f"/acts/{a1['id']}")
    check("B7. удаление замещённой исходной версии → 409 ACT_SUPERSEDED "
          "(доказательство утверждённой суммы сохраняется, цепочка не рвётся)",
          st_del == 409 and (body_del.get("error") or {}).get("code") == "ACT_SUPERSEDED",
          f"status={st_del} code={(body_del.get('error') or {}).get('code')}")
    a3 = _mk_act(api, project["id"], work_package_id=wp["id"], amount=1500)
    _transition(api, a3["id"], "SUBMITTED")
    _transition(api, a3["id"], "APPROVED")
    api.data("DELETE", f"/acts/{a3['id']}")
    check("B7b. удаление НЕзамещённого акта → производная Revenue удалена "
          "(существующий гард сохранён)",
          len(_act_revenues(api, a3["id"])) == 0, f"rows={_act_revenues(api, a3['id'])}")

    # ------------------------------------------------------------------
    print("\n▶ C. Права и организационная изоляция")
    roles = api.data("GET", "/roles?page_size=100")
    role_rows = roles if isinstance(roles, list) else roles.get("items") or roles.get("data") or []
    viewer = next((r for r in role_rows if r.get("name") == "VIEWER"), None)
    if viewer:
        username = f"alc{dt.datetime.now():%H%M%S%f}"[:30]
        viewer_email = f"{username}@acts-test.example"
        st_u, body_u = api.try_req("POST", "/users", {
            "username": username, "password": "viewer-pass-1", "email": viewer_email,
            "first_name": "Акт", "last_name": "Наблюдатель", "role_id": viewer["id"]})
        check("C0. OWNER создаёт сотрудника с ролью VIEWER", st_u == 200,
              f"status={st_u} body={str(body_u)[:200]}")
        created = body_u.get("data") or {}
        viewer_email = created.get("email")
        from smoke_common import Api as _Api  # noqa: E402
        viewer_api = _Api()
        st, body = viewer_api.try_req("POST", "/auth/login",
                                      {"email": viewer_email, "password": "viewer-pass-1"})
        check("C1. сотрудник с ролью VIEWER создан и входит", st == 200,
              f"status={st} email={viewer_email!r} body={str(body)[:200]}")
        if st == 200:
            vtoken = body["data"]["access_token"]
            viewer_api.http.headers["Authorization"] = f"Bearer {vtoken}"
            st, body = viewer_api.try_req("POST", "/acts", {
                "project_id": project["id"], "type": "WORKS", "amount": 100,
                "act_date": dt.date.today().isoformat()})
            check("C2. VIEWER: POST /acts → 403 (нет execution.create)", st == 403, f"status={st}")
            v_act = _mk_act(api, project["id"], amount=3000, work_package_id=wp["id"])
            _transition(api, v_act["id"], "SUBMITTED")
            st, body = viewer_api.try_req("POST", f"/acts/{v_act['id']}/transition",
                                          {"to_status": "APPROVED"})
            check("C3. VIEWER: утверждение акта → 403 (нет execution.update)", st == 403,
                  f"status={st}")
    else:
        check("C1. роль VIEWER доступна", False, "VIEWER не найдена в /roles")

    other = __import__("smoke_common").Api()
    register(other, f"{TAG}-other@acts.example.com", f"{TAG}-other-org")
    # отдельный акт текущего контура для изоляции
    iso_act = _mk_act(api, project["id"], amount=2000, work_package_id=wp["id"])
    st, body = other.try_req("GET", f"/acts/{iso_act['id']}")
    check("C4. чужая организация: GET /acts/{id} → 404", st == 404, f"status={st}")
    st, body = other.try_req("POST", f"/acts/{iso_act['id']}/transition", {"to_status": "SUBMITTED"})
    check("C5. чужая организация: transition → 404", st == 404, f"status={st}")
    st, body = other.try_req("GET", "/acts?page_size=50")
    other_rows = body.get("data") if isinstance(body, dict) else None
    items = other_rows if isinstance(other_rows, list) else (other_rows or {}).get("items") or []
    check("C6. чужая организация: список актов не содержит чужих записей",
          all(r.get("id") != iso_act["id"] for r in items), f"n={len(items)}")

    foreign = other.data("POST", "/projects", {"name": f"Чужой проект {TAG}"})
    st, body = api.try_req("POST", "/acts", {
        "project_id": foreign["id"], "type": "WORKS", "amount": 100,
        "act_date": dt.date.today().isoformat()})
    check("C7. POST /acts с проектом чужой организации → 422 (изоляция акта)",
          st == 422, f"status={st} code={(body.get('error') or {}).get('code')}")

    wp_foreign = other.data("POST", "/work-packages", {
        "project_id": foreign["id"], "name": f"Чужой пакет {TAG}"})
    st, body = api.try_req("POST", "/acts", {
        "project_id": project["id"], "work_package_id": wp_foreign["id"], "type": "WORKS",
        "amount": 100, "act_date": dt.date.today().isoformat()})
    check("C8. POST /acts с пакетом работ чужого проекта → 422",
          st == 422, f"status={st}")

    # ------------------------------------------------------------------
    print("\n▶ D. История, события, GET-чистота")
    trans = db_rows(db_path, "SELECT count(*) FROM audit_logs WHERE entity_type='act' AND action='TRANSITION'")[0][0]
    check("D1. audit_logs: каждый переход закрываем аудитом TRANSITION (>= 7)",
          trans >= 7, f"n={trans}")
    ev = db_rows(db_path, "SELECT count(*) FROM outbox_events WHERE event_type='ACT_STATUS_CHANGED'")[0][0]
    check("D2. outbox: ACT_STATUS_CHANGED публикуется", ev >= 5, f"n={ev}")

    counts_before = {
        "acts": db_rows(db_path, "SELECT count(*) FROM acts")[0][0],
        "revenues": db_rows(db_path, "SELECT count(*) FROM revenues")[0][0],
        "audit": db_rows(db_path, "SELECT count(*) FROM audit_logs")[0][0],
        "outbox": db_rows(db_path, "SELECT count(*) FROM outbox_events")[0][0],
        "projects": db_rows(db_path, "SELECT count(*) FROM projects")[0][0],
    }
    api.data("GET", "/acts?page_size=50")
    api.data("GET", f"/acts/{iso_act['id']}")
    api.data("GET", "/revenues?page_size=50")
    counts_after = {
        "acts": db_rows(db_path, "SELECT count(*) FROM acts")[0][0],
        "revenues": db_rows(db_path, "SELECT count(*) FROM revenues")[0][0],
        "audit": db_rows(db_path, "SELECT count(*) FROM audit_logs")[0][0],
        "outbox": db_rows(db_path, "SELECT count(*) FROM outbox_events")[0][0],
        "projects": db_rows(db_path, "SELECT count(*) FROM projects")[0][0],
    }
    check("D3. GET-чистота: чтения списков/записей не пишут ни в одну таблицу",
          counts_before == counts_after, f"before={counts_before} after={counts_after}")


def main() -> int:
    global Api
    if STANDALONE:
        with isolated_backend() as mc:
            os.environ["MC_SMOKE_BASE"] = mc.base
            os.environ["MC_DB_PATH"] = mc.db_path
            from smoke_common import Api as _Api  # noqa: E402
            Api = _Api
            api = _Api()
            register(api, f"{TAG}@acts.example.com", ORG)
            run_suite(api, mc.db_path)
    else:
        from smoke_common import Api as _Api  # noqa: E402
        Api = _Api
        api = _Api()
        register(api, f"{TAG}@acts.example.com", ORG)
        run_suite(api, MC_DB)

    print(f"\n===== ИТОГ: PASS={CHECKS['n'] - len(failures)} FAIL={len(failures)} =====")
    for f in failures:
        print(f"  FAIL: {f}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
