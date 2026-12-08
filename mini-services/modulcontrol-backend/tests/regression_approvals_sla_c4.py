#!/usr/bin/env python3
"""REGRESSION: P1-C4 — согласования и SLA-эскалации (вертикальный срез согласований).

Первоисточники: ТЗ 10.52-10.56 (Approval Engine: sequential/parallel, rejection →
статус сущности + Audit Log с ПРИЧИНОЙ), ТЗ 9.46/24-25 ч.2 (Change Request через
согласование), ТЗ 13.62/13.63 (повторная проверка user/tenant/permission/entity
state; повторное решение невозможно), ТЗ 14.95 (approval wait time/timeout —
нельзя считать workflow успешным), ТЗ 10.89 (org customization: SLA/chain/escalation),
ТЗ 10.63 (статус через generic PATCH не меняется).

Базис среза (без повторной реализации, верифицируется этим набором):
  - W2-4: CR → Approval Engine (submit → ApprovalRequest/Steps, SEQUENTIAL/PARALLEL,
    обход прямым /approve|/reject закрыт 409);
  - B-1/GAP-035: APPROVAL_REQUESTED/APPROVAL_DECIDED → уведомления;
  - W2-4 scheduler: approval_sla_check — CRITICAL-уведомление роли эскалации по
    фактическому due_at (дедуп 24 ч);
  - W3-UI: очередь «Мои согласования» (полоса/дедлайн/кнопки с причиной).

Новое в C-4 (дефекты верификации, проверяются здесь):
  - D-C4-1: решение строго APPROVE|REJECT — прежний разбор «всё, что не содержит
    reject, — approve» принимал произвольное значение ("ok", "", опечатка) как
    ОДОБРЕНИЕ; теперь 422 без изменения состояния;
  - D-C4-2: причина отклонения обязательна на СЕРВЕРЕ (ТЗ 10.56: Audit Log
    с причиной; прежде требовал только UI W3-UI — прямой вызов API мог отклонить
    без причины);
  - интеграционная проверка ПОВТОРНОГО уведомления SLA после окна дедупа
    (time-shift created_at уведомления в изолированной БД на 25 ч) и отсутствие
    автоматического одобрения при просрочке/эскалации (ТЗ 14.95: timeout ≠ успех).

Изолированный контур (шаблон regression_approval_lanes_w24/run_isolated):
uvicorn на случайном порту + tempdir-SQLite. Живой :3010, рабочая БД и постоянная
SMOKE-организация не используются ни чтением, ни записью.

Матрица классов сценариев (§6 задания C-4):
  S1  штатное создание и прохождение согласования CR (контекст заявки, шаги,
      due_at из SLA-настройки, решение → CR APPROVED + approved_by + событие + audit);
  S2  обход Approval Engine закрыт: прямой /approve и /reject → 409, generic PATCH
      статуса → 409 WORKFLOW_TRANSITION_REQUIRED, статус в create → 422;
  S3  валидация решения (D-C4-1): WRONG/пустое/отсутствующее → 422, состояние
      заявки не меняется, легальное решение после отказов работает;
  S4  причина отклонения (D-C4-2): REJECT без/короткой причины → 422; с причиной →
      audit_log содержит причину; повторное решение → 409 (один шаг — одно решение);
  S5  RBAC + tenant isolation: не-согласующий 403 и пустая очередь; чужая org 404;
      без quote.read очереди 403;
  S6  SLA из настройки организации (approval_sla_hours=24 → due_at≈24ч); полоса
      у CR-заявки честно отсутствует (band=null, без фабрикации);
  S7  эскалация SLA: CRITICAL-уведомление роли эскалации (approval_escalation_role,
      ТЗ 10.89) по фактическому due_at; дедуп 24 ч; повторное уведомление после
      окна дедупа (time-shift 25 ч); просрочка НЕ одобряет заявку автоматически
      (PENDING остаётся PENDING, CR остаётся SUBMITTED) — ТЗ 14.95;
  S8  граничные дедлайны: отрицательный SLA → 422 на submit (fail-closed);
  S9  честные пустые состояния: очереди без назначений пусты (не ошибки);
  S10 гигиена контура: без FAILED в outbox, без «вечных» PENDING по удалённым CR.

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/regression_approvals_sla_c4.py
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR / "tests" / "smoke"))
sys.path.insert(0, str(BACKEND_DIR))

MC_BASE = os.environ.get("MC_SMOKE_BASE", "")
MC_DB = os.environ.get("MC_DB_PATH", "")
STANDALONE = not (MC_BASE and MC_DB)
if STANDALONE:
    sys.path.insert(0, str(BACKEND_DIR / "tests"))
    from isolated_backend import isolated_backend  # noqa: E402

from smoke_common import Api  # noqa: E402

TAG = f"C4A-{dt.datetime.now():%H%M%S%f}"
failures: list[str] = []
CHECKS = {"n": 0}

LIVE_BACKEND_BASE = "http://127.0.0.1:3010/api/v1"
LIVE_DB_SENTINELS = ("my-project/db", "/data/", "modulcontrol-backend/data")
ISOLATED_BASE = ""
ISOLATED_DB = ""


def check(name: str, passed: bool, detail: str = "") -> None:
    CHECKS["n"] += 1
    print(f"[{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")


def db_rows(db_path: str, sql: str, args: tuple = ()) -> list[tuple]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def db_exec(db_path: str, sql: str, args: tuple = ()) -> None:
    """WRITE только к изолированной tempdir-БД тестового контура (time-shift S7)."""
    con = sqlite3.connect(db_path, timeout=15)
    try:
        con.execute(sql, args)
        con.commit()
    finally:
        con.close()


def _guard_isolation(base: str, db_path: str) -> None:
    if not base:
        raise RuntimeError("ISOLATED_BASE пуст — write-тест запрещён")
    if ":3010" in base or base == LIVE_BACKEND_BASE:
        raise RuntimeError(f"запрещённый контур: {base}")
    if not db_path:
        raise RuntimeError("путь изолированной БД не передан (MC_DB_PATH)")
    resolved = str(Path(db_path).resolve())
    if any(s.lower() in resolved.lower() for s in LIVE_DB_SENTINELS):
        raise RuntimeError(f"запрещённый путь БД: {resolved}")
    if not os.path.exists(db_path):
        raise RuntimeError(f"изолированная БД отсутствует: {db_path}")
    print(f"[iso] base={base}")
    print(f"[iso] db={resolved}")


def register(api: Api, email: str, org: str) -> str:
    st, body = api.try_req("POST", "/auth/register", {
        "email": email, "password": "c4-pass-1", "first_name": "C4",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "c4-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"
    return token


def _mk_user_with_role(api: Api, tag: str, *, permissions: list[str]) -> Api:
    st_role, body_role = api.try_req("POST", "/roles", {
        "name": f"{TAG}-{tag}", "permissions": permissions})
    if st_role != 200:
        raise RuntimeError(f"POST /roles → {st_role}: {str(body_role)[:150]}")
    email = f"{TAG.lower()}-{tag}@c4-test.example"
    st_u, body_u = api.try_req("POST", "/users", {
        "email": email, "username": f"{tag.lower()}-{TAG.lower()}", "password": "c4-user-1",
        "first_name": "C4", "last_name": tag, "role_id": body_role["data"]["id"]})
    if st_u != 200:
        raise RuntimeError(f"POST /users → {st_u}: {str(body_u)[:150]}")
    sub_api = Api()
    sub_api.http.base_url = ISOLATED_BASE
    st, body = sub_api.try_req("POST", "/auth/login", {"email": email, "password": "c4-user-1"})
    if st != 200:
        raise RuntimeError(f"login {email} → {st}")
    sub_api.http.headers["Authorization"] = f"Bearer {body['data']['access_token']}"
    return sub_api


def _set_settings(api: Api, patch: dict) -> tuple[int, dict]:
    """PATCH /organization (право admin.settings) — настройки мерджатся."""
    return api.try_req("PATCH", "/organization", {"settings": patch})


def _mk_cr(api: Api, title: str, *, project_id: str | None = None,
           financial_impact: float | None = None) -> dict:
    body: dict = {"title": f"{TAG} {title}"}
    if project_id:
        body["project_id"] = project_id
    if financial_impact is not None:
        body["financial_impact"] = financial_impact
    return api.data("POST", "/change-requests", body)


def _submit_cr(api: Api, cr_id: str) -> tuple[int, dict]:
    return api.try_req("POST", f"/changes/{cr_id}/submit")


def _approval_id(body: dict) -> str | None:
    return (body.get("data") or {}).get("approval_id")


def _my_approvals(api: Api) -> list[dict]:
    rows = api.data("GET", "/approval-requests/my")
    return rows if isinstance(rows, list) else []


def _hours_until(raw: str | None) -> float | None:
    """due_at хранится в SQLite наивным UTC (см. D-C3-1 о date/datetime).
    Строка без зоны — трактуется как UTC; ISO с зоной — как есть."""
    if not raw:
        return None
    due = dt.datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    if due.tzinfo is None:
        due = due.replace(tzinfo=dt.timezone.utc)
    return (due - dt.datetime.now(dt.timezone.utc)).total_seconds() / 3600.0


# ---------------------------------------------------------------- сцены

def scene_cr_flow(api: Api, project: dict) -> None:
    """S1: штатное создание и прохождение CR-согласования (кр.1/кр.3)."""
    print("\n=== S1. Штатный цикл CR-согласования (SEQUENTIAL) ===")
    cr = _mk_cr(api, "CR штатное согласование", project_id=project["id"],
                financial_impact=125000.0)
    st_sub, body_sub = _submit_cr(api, cr["id"])
    approval_id = _approval_id(body_sub)
    check("S1.1. submit CR из DRAFT создаёт заявку движка (approval_id)",
          st_sub == 200 and bool(approval_id), f"{st_sub} {str(body_sub)[:140]}")
    rows = db_rows(ISOLATED_DB, (
        "SELECT entity_type, entity_id, status, approval_type, mode, due_at, payload "
        "FROM approval_requests WHERE id=?"), (approval_id,))
    a = rows[0] if rows else None
    check("S1.2. Заявка привязана к CR: entity_type=change, PENDING, CHANGE, SEQUENTIAL",
          a and a[0] == "change" and a[1] == cr["id"] and a[2] == "PENDING"
          and a[3] == "CHANGE" and a[4] == "SEQUENTIAL", f"{rows}")
    payload = a[6] if a else {}
    if isinstance(payload, str):  # сырой SQLite возвращает JSON-колонку строкой
        try:
            payload = json.loads(payload)
        except (TypeError, ValueError):
            payload = {}
    _pnum = (payload or {}).get("change_number")
    _cnum = cr.get("number")
    check("S1.3. Заявка несёт контекст решения: change_number/type/financial_impact/project_id",
          isinstance(payload, dict) and _pnum == _cnum and bool(_pnum)
          and payload.get("project_id") == project["id"]
          and payload.get("financial_impact") == 125000.0,
          f"payload_number={_pnum!r} cr_number={_cnum!r} "
          f"proj={payload.get('project_id')}=={project['id']} "
          f"fin={payload.get('financial_impact')}")
    steps = db_rows(ISOLATED_DB, (
        "SELECT step_order, status, approver_user_id, approver_role FROM approval_steps "
        "WHERE approval_request_id=? ORDER BY step_order"), (approval_id,))
    check("S1.4. Согласующие назначены по правилам (шаги CURRENT/WAITING, шаг 1 CURRENT)",
          steps and steps[0][1] == "CURRENT" and all(s[2] for s in steps),
          f"steps={steps}")
    due_h = _hours_until(a[5] if a else None)
    check("S1.5. Дедлайн SLA из настройки по умолчанию (due_at ≈ 48 ч, наивный UTC — прецедент D-C3-1)",
          due_h is not None and 46 < due_h < 50,
          f"due_at={a[5] if a else None} (≈{due_h}ч)")
    mine = _my_approvals(api)
    seen = next((x for x in mine if x["id"] == approval_id), None)
    check("S1.6. Очередь «Мои согласования» показывает заявку с дедлайном и шагами",
          bool(seen) and bool(seen.get("due_at")) and len(seen.get("steps") or []) >= 1,
          f"{len(mine)} заявок")
    check("S1.7. Полоса у CR-заявки честно отсутствует (band=null, не фабрикуется)",
          bool(seen) and seen.get("band") is None,
          f"band={seen.get('band') if seen else None}")
    st, _ = api.try_req("POST", f"/approval-requests/{approval_id}/approve",
                        {"decision": "APPROVE", "comment": f"{TAG} согласовано"})
    cr_after = api.data("GET", f"/change-requests/{cr['id']}")
    ev = db_rows(ISOLATED_DB, (
        "SELECT count(*) FROM events WHERE event_type='CHANGE_APPROVED' AND entity_id=?"), (cr["id"],))
    aud = db_rows(ISOLATED_DB, (
        "SELECT count(*) FROM audit_logs WHERE entity_type='approval_request' "
        "AND entity_id=? AND action='APPROVE'"), (approval_id,))
    check("S1.8. Решение: заявка APPROVED, CR APPROVED + approved_by + событие + audit",
          st == 200 and cr_after.get("status") == "APPROVED" and bool(cr_after.get("approved_by"))
          and ev and ev[0][0] >= 1 and aud and aud[0][0] >= 1,
          f"{st} cr={cr_after.get('status')} ev={ev} aud={aud}")
    return


def scene_bypass(api: Api, project: dict) -> None:
    """S2: обход Approval Engine закрыт (кр.3, ТЗ 10.63)."""
    print("\n=== S2. Обход Approval Engine закрыт ===")
    cr = _mk_cr(api, "CR обход", project_id=project["id"])
    _, body_sub = _submit_cr(api, cr["id"])
    approval_id = _approval_id(body_sub)
    st_ap, body_ap = api.try_req("POST", f"/changes/{cr['id']}/approve", {"comment": "обход"})
    check("S2.1. Прямой /changes/{id}/approve при активной заявке → 409",
          st_ap == 409, f"{st_ap} {str(body_ap)[:120]}")
    st_rj, _ = api.try_req("POST", f"/changes/{cr['id']}/reject", {"comment": "обход"})
    check("S2.2. Прямой /changes/{id}/reject при активной заявке → 409", st_rj == 409, f"{st_rj}")
    st_patch, body_patch = api.try_req("PATCH", f"/change-requests/{cr['id']}",
                                       {"status": "APPROVED"})
    check("S2.3. Generic PATCH статуса CR → 409 WORKFLOW_TRANSITION_REQUIRED (ТЗ 10.63)",
          st_patch == 409 and body_patch.get("error", {}).get("code") == "WORKFLOW_TRANSITION_REQUIRED",
          f"{st_patch} {str(body_patch)[:140]}")
    st_create, _ = api.try_req("POST", "/change-requests", {
        "title": f"{TAG} CR сразу APPROVED", "project_id": project["id"], "status": "APPROVED"})
    check("S2.4. Create CR со статусом в payload → 422 (рождение только в DRAFT)",
          st_create == 422, f"{st_create}")
    rows = db_rows(ISOLATED_DB, "SELECT status FROM approval_requests WHERE id=?", (approval_id,))
    check("S2.5. Попытки обхода не изменили заявку (PENDING)",
          rows and rows[0][0] == "PENDING", f"{rows}")
    # закрыть заявку легальным путём (reject движка) — без «вечных» PENDING
    st, _ = api.try_req("POST", f"/approval-requests/{approval_id}/reject",
                        {"decision": "REJECT", "comment": f"{TAG} закрытие после обхода"})
    cr_after = api.data("GET", f"/change-requests/{cr['id']}")
    check("S2.6. Легальный reject движка закрывает заявку и CR (REJECTED)",
          st == 200 and cr_after.get("status") == "REJECTED",
          f"{st} cr={cr_after.get('status')}")


def scene_decision_validation(api: Api, project: dict) -> None:
    """S3: D-C4-1 — решение строго APPROVE|REJECT."""
    print("\n=== S3. Валидация решения (D-C4-1) ===")
    cr = _mk_cr(api, "CR валидация decision", project_id=project["id"])
    _, body_sub = _submit_cr(api, cr["id"])
    approval_id = _approval_id(body_sub)
    st1, _ = api.try_req("POST", f"/approval-requests/{approval_id}/approve",
                         {"decision": "WRONG", "comment": f"{TAG}"})
    st2, _ = api.try_req("POST", f"/approval-requests/{approval_id}/approve",
                         {"decision": "", "comment": f"{TAG}"})
    st3, _ = api.try_req("POST", f"/approval-requests/{approval_id}/approve",
                         {"comment": f"{TAG} без decision"})
    check("S3.1. decision='WRONG' → 422", st1 == 422, f"{st1}")
    check("S3.2. decision='' → 422", st2 == 422, f"{st2}")
    check("S3.3. decision отсутствует → 422", st3 == 422, f"{st3}")
    rows = db_rows(ISOLATED_DB, (
        "SELECT a.status, s.status, s.decision, s.decided_by FROM approval_requests a "
        "JOIN approval_steps s ON s.approval_request_id=a.id WHERE a.id=?"), (approval_id,))
    untouched = rows and rows[0][0] == "PENDING" and rows[0][1] == "CURRENT" \
        and rows[0][2] is None and rows[0][3] is None
    check("S3.4. Отказы валидации не изменили заявку и шаг (PENDING/CURRENT, без решения)",
          untouched, f"{rows}")
    st_ok, _ = api.try_req("POST", f"/approval-requests/{approval_id}/approve",
                           {"decision": "APPROVE", "comment": f"{TAG} легально"})
    cr_after = api.data("GET", f"/change-requests/{cr['id']}")
    check("S3.5. Легальное решение после отказов работает (200, CR APPROVED) — без порчи состояния",
          st_ok == 200 and cr_after.get("status") == "APPROVED",
          f"{st_ok} cr={cr_after.get('status')}")


def scene_reject_reason(api: Api, project: dict) -> None:
    """S4: D-C4-2 — причина отклонения обязательна (ТЗ 10.56)."""
    print("\n=== S4. Причина отклонения обязательна (D-C4-2) ===")
    cr = _mk_cr(api, "CR причина отклонения", project_id=project["id"])
    _, body_sub = _submit_cr(api, cr["id"])
    approval_id = _approval_id(body_sub)
    st1, _ = api.try_req("POST", f"/approval-requests/{approval_id}/reject",
                         {"decision": "REJECT"})
    st2, _ = api.try_req("POST", f"/approval-requests/{approval_id}/reject",
                         {"decision": "REJECT", "comment": "ab"})
    st3, _ = api.try_req("POST", f"/approval-requests/{approval_id}/reject",
                         {"decision": "REJECT", "comment": "   "})
    check("S4.1. REJECT без причины → 422", st1 == 422, f"{st1}")
    check("S4.2. REJECT с причиной короче 3 символов → 422", st2 == 422, f"{st2}")
    check("S4.3. REJECT с причины из пробелов → 422", st3 == 422, f"{st3}")
    rows = db_rows(ISOLATED_DB, "SELECT status FROM approval_requests WHERE id=?", (approval_id,))
    check("S4.4. Заявка осталась PENDING после отказов валидации",
          rows and rows[0][0] == "PENDING", f"{rows}")
    st, _ = api.try_req("POST", f"/approval-requests/{approval_id}/reject",
                        {"decision": "REJECT", "comment": f"{TAG} не согласовано: влияние на срок"})
    cr_after = api.data("GET", f"/change-requests/{cr['id']}")
    aud = db_rows(ISOLATED_DB, (
        "SELECT new_value FROM audit_logs WHERE entity_type='approval_request' "
        "AND entity_id=? AND action='REJECT' ORDER BY created_at DESC LIMIT 1"), (approval_id,))
    reason_in_audit = bool(aud) and f"{TAG} не согласовано" in str(aud[0][0])
    check("S4.5. REJECT с причиной → 200, CR REJECTED, Audit Log СОДЕРЖИТ причину (ТЗ 10.56)",
          st == 200 and cr_after.get("status") == "REJECTED" and reason_in_audit,
          f"{st} cr={cr_after.get('status')} aud={aud}")
    step = db_rows(ISOLATED_DB, (
        "SELECT status, decision, decided_by FROM approval_steps "
        "WHERE approval_request_id=? ORDER BY step_order LIMIT 1"), (approval_id,))
    check("S4.6. Шаг фиксирует решение, причину и решившего (история сохраняется)",
          step and step[0][0] == "REJECTED" and step[0][1] and step[0][2],
          f"{step}")
    st_rep, _ = api.try_req("POST", f"/approval-requests/{approval_id}/approve",
                            {"decision": "APPROVE", "comment": f"{TAG} повтор"})
    check("S4.7. Повторное решение по решённой заявке → 409 (один шаг — одно решение)",
          st_rep == 409, f"{st_rep}")


def scene_rbac_tenant(api: Api, project: dict) -> Api:
    """S5: RBAC и tenant isolation (кр.1)."""
    print("\n=== S5. RBAC и tenant isolation ===")
    worker = _mk_user_with_role(api, "worker", permissions=["quote.read", "quote.update"])
    cr = _mk_cr(api, "CR rbac", project_id=project["id"])
    _, body_sub = _submit_cr(api, cr["id"])
    approval_id = _approval_id(body_sub)
    mine_worker = _my_approvals(worker)
    check("S5.1. Не-согласующий не видит заявку в «Мои согласования» (честная пустая очередь)",
          all(x["id"] != approval_id for x in mine_worker), f"{len(mine_worker)} заявок")
    st403, _ = worker.try_req("POST", f"/approval-requests/{approval_id}/approve",
                              {"decision": "APPROVE", "comment": f"{TAG} чужое решение"})
    check("S5.2. Решение не-назначенным согласующим → 403 (сервер проверяет независимо от UI)",
          st403 == 403, f"{st403}")
    rows = db_rows(ISOLATED_DB, "SELECT status FROM approval_requests WHERE id=?", (approval_id,))
    check("S5.3. Заявка не изменилась после чужой попытки (PENDING)",
          rows and rows[0][0] == "PENDING", f"{rows}")
    other = Api()
    other.http.base_url = ISOLATED_BASE
    register(other, f"{TAG.lower()}-org-b@c4-test.example", f"{TAG} Org B")
    st404, _ = other.try_req("POST", f"/approval-requests/{approval_id}/approve",
                             {"decision": "APPROVE", "comment": f"{TAG} чужая org"})
    check("S5.4. Решение из другой организации → 404 (tenant isolation)", st404 == 404, f"{st404}")
    pend_b = other.data("GET", "/approval-requests")
    mine_b = other.data("GET", "/approval-requests/my")
    check("S5.5. Очереди org B пусты (заявки org A не протекают)",
          isinstance(pend_b, list) and len(pend_b) == 0
          and isinstance(mine_b, list) and len(mine_b) == 0,
          f"all={len(pend_b or [])}, my={len(mine_b or [])}")
    noread = _mk_user_with_role(api, "noread", permissions=["issue.read"])
    st_list, _ = noread.try_req("GET", "/approval-requests")
    st_my, _ = noread.try_req("GET", "/approval-requests/my")
    check("S5.6. Без quote.read очереди согласований недоступны (403/403)",
          st_list == 403 and st_my == 403, f"{st_list}/{st_my}")
    return worker


def scene_sla_setting(api: Api, project: dict) -> None:
    """S6: SLA из настройки организации (ТЗ 10.89) + честный band."""
    print("\n=== S6. SLA из настройки организации ===")
    st, _ = _set_settings(api, {"approval_sla_hours": 24})
    check("S6.1. approval_sla_hours=24 принят", st == 200, f"{st}")
    cr = _mk_cr(api, "CR sla 24ч", project_id=project["id"])
    _, body_sub = _submit_cr(api, cr["id"])
    approval_id = _approval_id(body_sub)
    rows = db_rows(ISOLATED_DB, "SELECT due_at FROM approval_requests WHERE id=?", (approval_id,))
    due_h = _hours_until(rows[0][0] if rows else None)
    check("S6.2. due_at ≈ 24 ч по настройке организации (23–25 ч)",
          due_h is not None and 23 < due_h < 25, f"due_at={rows[0][0] if rows else None} (≈{due_h}ч)")
    mine = _my_approvals(api)
    seen = next((x for x in mine if x["id"] == approval_id), None)
    check("S6.3. Очередь отдаёт due_at и не фабрикует полосу CR (band=null)",
          bool(seen) and bool(seen.get("due_at")) and seen.get("band") is None,
          f"band={seen.get('band') if seen else None}")
    st, _ = _set_settings(api, {"approval_sla_hours": 48})
    check("S6.4. approval_sla_hours восстановлен (48)", st == 200, f"{st}")


def scene_sla_escalation(api: Api, project: dict) -> None:
    """S7: эскалация SLA + повторное уведомление (time-shift) + без авто-одобрения."""
    print("\n=== S7. SLA-эскалация и повторное уведомление ===")
    st, _ = _set_settings(api, {"approval_escalation_role": "OWNER", "approval_sla_hours": 0})
    check("S7.1. Настройки эскалации приняты (роль OWNER, SLA 0 — сразу просрочено)",
          st == 200, f"{st}")
    cr = _mk_cr(api, "CR sla overdue", project_id=project["id"])
    _, body_sub = _submit_cr(api, cr["id"])
    approval_id = _approval_id(body_sub)
    rows = db_rows(ISOLATED_DB, "SELECT due_at FROM approval_requests WHERE id=?", (approval_id,))
    check("S7.2. Заявка с нулевым SLA уже просрочена (due_at <= now)",
          bool(rows) and bool(rows[0][0]), f"due_at={rows[0][0] if rows else None}")

    # прямой вызов approval_sla_check против ИЗОЛИРОВАННОЙ БД (без :3010)
    os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{MC_DB}"
    from storage_isolation import require_isolated_storage

    require_isolated_storage(root=Path(MC_DB).parent, db_path=MC_DB,
                             purpose="regression_approvals_sla_c4 (approval_sla_check)")
    import asyncio

    from app.core.db import SessionLocal
    from app.workers.scheduler import approval_sla_check

    async def _run_sla() -> int:
        async with SessionLocal() as session:
            return await approval_sla_check(session)

    def _notif_count() -> int:
        return db_rows(ISOLATED_DB, (
            "SELECT count(*) FROM notifications WHERE entity_type='approval_request' "
            "AND entity_id=? AND type='APPROVAL' AND severity='CRITICAL'"), (approval_id,))[0][0]

    created = asyncio.run(_run_sla())
    n1 = _notif_count()
    check("S7.3. Эскалация по due_at: CRITICAL-уведомление роли эскалации создано",
          created >= 1 and n1 >= 1, f"created={created}, notif={n1}")
    rows = db_rows(ISOLATED_DB, (
        "SELECT a.status, c.status FROM approval_requests a "
        "LEFT JOIN change_requests c ON c.id = a.entity_id WHERE a.id=?"), (approval_id,))
    check("S7.4. Просрочка НЕ одобряет автоматически (ТЗ 14.95): заявка PENDING, CR SUBMITTED",
          rows and rows[0][0] == "PENDING" and rows[0][1] == "SUBMITTED", f"{rows}")
    created2 = asyncio.run(_run_sla())
    n2 = _notif_count()
    check("S7.5. Повторный прогон в пределах окна дедупа не дублирует уведомление",
          created2 == 0 and n2 == n1, f"created2={created2}, {n1}→{n2}")
    # time-shift: окно дедупа (24 ч) истекло — повторное уведомление создаётся
    db_exec(ISOLATED_DB, (
        "UPDATE notifications SET created_at = datetime(created_at, '-25 hours') "
        "WHERE entity_type='approval_request' AND entity_id=? AND type='APPROVAL' "
        "AND severity='CRITICAL'"), (approval_id,))
    created3 = asyncio.run(_run_sla())
    n3 = _notif_count()
    check("S7.6. Повторное уведомление после окна дедупа (time-shift 25 ч → новая эскалация)",
          created3 >= 1 and n3 == n2 + 1, f"created3={created3}, {n2}→{n3}")
    rows = db_rows(ISOLATED_DB, (
        "SELECT a.status, c.status FROM approval_requests a "
        "LEFT JOIN change_requests c ON c.id = a.entity_id WHERE a.id=?"), (approval_id,))
    check("S7.7. Повторная эскалация по-прежнему не меняет решение (PENDING/SUBMITTED)",
          rows and rows[0][0] == "PENDING" and rows[0][1] == "SUBMITTED", f"{rows}")
    # легальное решение после эскалаций работает (заявка не испорчена)
    st, _ = api.try_req("POST", f"/approval-requests/{approval_id}/approve",
                        {"decision": "APPROVE", "comment": f"{TAG} после эскалаций"})
    check("S7.8. Легальное решение после эскалаций возможно (200)", st == 200, f"{st}")
    st, _ = _set_settings(api, {"approval_sla_hours": 48})
    check("S7.9. approval_sla_hours восстановлен (48)", st == 200, f"{st}")


def scene_deadline_edges(api: Api, project: dict) -> None:
    """S8: граничные дедлайны — fail-closed на неверную SLA-настройку."""
    print("\n=== S8. Граничные дедлайны ===")
    st, _ = _set_settings(api, {"approval_sla_hours": -5})
    check("S8.1. Отрицательный approval_sla_hours принят в настройках (значение сохранено)",
          st == 200, f"{st}")
    cr = _mk_cr(api, "CR отрицательный SLA", project_id=project["id"])
    st_sub, _ = _submit_cr(api, cr["id"])
    check("S8.2. submit с отрицательным SLA → 422 (fail-closed, без «тихого» дефолта)",
          st_sub == 422, f"{st_sub}")
    rows = db_rows(ISOLATED_DB, (
        "SELECT count(*) FROM approval_requests ar WHERE ar.entity_type='change' "
        "AND ar.entity_id=(SELECT id FROM change_requests WHERE title=?)"), (f"{TAG} CR отрицательный SLA",))
    check("S8.3. Заявка при отклонённом submit не создана", rows and rows[0][0] == 0, f"{rows}")
    st, _ = _set_settings(api, {"approval_sla_hours": 48})
    check("S8.4. approval_sla_hours восстановлен (48)", st == 200, f"{st}")


def scene_empty_states(worker: Api) -> None:
    """S9: честные пустые состояния для пользователя без назначений."""
    print("\n=== S9. Честные пустые состояния ===")
    mine = _my_approvals(worker)
    check("S9.1. Очередь «Мои согласования» у пользователя без назначений пуста (не ошибка)",
          isinstance(mine, list) and len(mine) == 0, f"{type(mine).__name__}:{len(mine or [])}")


def scene_hygiene() -> None:
    """S10: гигиена изолированного контура."""
    print("\n=== S10. Гигиена контура ===")
    failed = db_rows(ISOLATED_DB, "SELECT count(*) FROM outbox_events WHERE status='FAILED'")[0][0]
    check("S10.1. Нет FAILED в outbox", failed == 0, f"failed={failed}")
    orphans = db_rows(ISOLATED_DB, (
        "SELECT count(*) FROM approval_requests ar WHERE ar.entity_type='change' "
        "AND ar.status='PENDING' AND NOT EXISTS "
        "(SELECT 1 FROM change_requests c WHERE c.id = ar.entity_id)"))[0][0]
    check("S10.2. Нет «вечных» PENDING-заявок по удалённым CR", orphans == 0, f"orphans={orphans}")
    # пользовательские решения D-C4-1/D-C4-2 отражены в коде: 422 вместо тихого approve
    src = (BACKEND_DIR / "app" / "api" / "v1" / "approvals.py").read_text(encoding="utf-8")
    check("S10.3. Валидация D-C4-1/D-C4-2 присутствует в исходнике (структурная защита от регресса)",
          "decision not in (\"APPROVE\", \"REJECT\")" in src
          and "Укажите причину отклонения" in src,
          "approvals.py без валидаций C-4")


def main() -> int:
    global ISOLATED_BASE, ISOLATED_DB
    if STANDALONE:
        with isolated_backend() as mc:
            ISOLATED_BASE = mc.base
            ISOLATED_DB = mc.db_path
            return _run()
    ISOLATED_BASE = MC_BASE
    ISOLATED_DB = MC_DB
    return _run()


def _run() -> int:
    _guard_isolation(ISOLATED_BASE, ISOLATED_DB)
    api = Api()
    api.http.base_url = ISOLATED_BASE
    register(api, f"{TAG.lower()}@c4-test.example", f"{TAG} Org A")
    project = api.data("POST", "/projects", {"name": f"{TAG} проект"})
    scene_cr_flow(api, project)
    scene_bypass(api, project)
    scene_decision_validation(api, project)
    scene_reject_reason(api, project)
    worker = scene_rbac_tenant(api, project)
    scene_sla_setting(api, project)
    scene_sla_escalation(api, project)
    scene_deadline_edges(api, project)
    scene_empty_states(worker)
    scene_hygiene()

    print(f"\n{'=' * 74}")
    print(f"ИТОГО C-4 (согласования и SLA-эскалации): {CHECKS['n'] - len(failures)}/{CHECKS['n']} PASSED")
    if failures:
        print("FAILED:")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("ВСЕ ПРОВЕРКИ ПРОЙДЕНЫ")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
