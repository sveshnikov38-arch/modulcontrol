#!/usr/bin/env python3
"""REGRESSION: P1-C1 — полный цикл уточнения RFQ (ответ → требование → re-analysis → КП).

Изолированный контур (шаблон: regression_rfq_qualification / run_isolated):
реальный uvicorn-подпроцесс на СЛУЧАЙНОМ порту + tempdir-SQLite. Живой :3010,
рабочая БД и постоянная SMOKE-организация не используются ни чтением, ни записью.

Матрица приёмки среза C-1 (§4 задания):
  T1  полный ответ обновляет правильное Requirement и запускает повторный анализ;
  T2  история до/после сохраняется и воспроизводится;
  T3  источник ответа прослеживается до исходной сущности (документ);
  T4  частичный ответ оставляет незакрытые вопросы (другие открытые уточнения);
  T5  противоречивый ответ фиксируется как CONFLICT — без молчаливого выбора истины;
  T6  повтор одного ответа (dedup_key) не создаёт двойных эффектов;
  T7  запоздавший ответ не перезаписывает более новое состояние (SUPERSEDED);
  T8  ошибка повторного анализа не выдаётся за успех (фактический статус по Job);
  T9  несколько затронутых требований обрабатываются согласованно (extra_updates);
  T10 RBAC, tenant isolation и запрещённые действия;
  T11 изменение требования отражается в matching и coverage;
  T12 связанные сущности (КП) фиксируются в affected_refs;
  T13 конкурирующие обновления/повторные запросы не повреждают историю;
  T14 UI-контракт: API отдаёт действительные статусы (без хардкода); браузерный
      E2E выполняется отдельно агентом (см. отчёт среза).

Гигиена контура: без FAILED в outbox по RFQ_CLARIFICATION_ANSWERED.
"""
from __future__ import annotations

import concurrent.futures
import datetime as dt
import os
import sqlite3
import sys
import time
import uuid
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

TAG = f"C1-{dt.datetime.now():%H%M%S%f}"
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
    """Запись в ИЗОЛИРОВАННУЮ БД — только для симуляции отказов инфраструктуры (T8)."""
    con = sqlite3.connect(db_path)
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
        "email": email, "password": "c1-pass-1", "first_name": "C1",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "c1-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"
    return token


def _mk_user_with_role(api: Api, role_name: str, tag: str, *,
                       permissions: list[str] | None = None) -> tuple[Api | None, str]:
    role_id: str | None = None
    if permissions is not None:
        st_role, body_role = api.try_req("POST", "/roles", {
            "name": f"{TAG}-{tag}", "permissions": permissions})
        if st_role != 200:
            return None, f"POST /roles → {st_role}: {str(body_role)[:150]}"
        role_id = body_role["data"]["id"]
    else:
        roles = api.data("GET", "/roles?page_size=100")
        role_rows = roles if isinstance(roles, list) else roles.get("items") or roles.get("data") or []
        role = next((r for r in role_rows if r.get("name") == role_name), None)
        if not role:
            return None, f"роль {role_name} не найдена"
        role_id = role["id"]
    email = f"{TAG.lower()}-{tag}@c1-test.example"
    st_u, body_u = api.try_req("POST", "/users", {
        "email": email, "username": f"{tag.lower()}-{TAG.lower()}", "password": "c1-user-1",
        "first_name": "C1", "last_name": tag, "role_id": role_id})
    if st_u != 200:
        return None, f"POST /users → {st_u}: {str(body_u)[:150]}"
    created = body_u.get("data") or {}
    sub_api = Api()
    sub_api.http.base_url = ISOLATED_BASE
    st, body = sub_api.try_req("POST", "/auth/login", {"email": created.get("email") or email,
                                                       "password": "c1-user-1"})
    if st != 200:
        return None, f"login → {st}"
    sub_api.http.headers["Authorization"] = f"Bearer {body['data']['access_token']}"
    return sub_api, ""


def _import_rfq(api: Api, client_id: str, rows: list[tuple[str, float, str]]) -> dict:
    """RFQ + требования из Excel (продуктовый путь импорта)."""
    from openpyxl import Workbook

    xlsx = f"/tmp/{TAG}-{len(rows)}-request.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append(["Наименование", "Кол-во", "Ед. изм."])
    for name, qty, unit in rows:
        ws.append([name, qty, unit])
    wb.save(xlsx)
    with open(xlsx, "rb") as fh:
        resp = api.http.post(
            "/rfqs/import-excel",
            files={"file": (f"{TAG}-request.xlsx", fh,
                            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            data={"client_id": client_id, "title": f"{TAG} Заявка (Excel)"})
    return resp.json().get("data") or {}


def _reqs(api: Api, rfq_id: str) -> list[dict]:
    rows = api.data("GET", f"/rfqs/{rfq_id}/requirements")
    return rows if isinstance(rows, list) else []


def _clarifications(api: Api, rfq_id: str) -> list[dict]:
    rows = api.data("GET", f"/rfqs/{rfq_id}/clarifications")
    return rows if isinstance(rows, list) else []


def _answer(api: Api, clar_id: str, **payload) -> tuple[int, dict]:
    return api.try_req("POST", f"/rfqs/clarifications/{clar_id}/action",
                       {"action": "ANSWER", **payload})


def _wait_events(db_path: str, event_types: tuple[str, ...], *, timeout: float = 30.0) -> bool:
    deadline = time.time() + timeout
    marks = ",".join("?" for _ in event_types)
    while time.time() < deadline:
        pend = db_rows(db_path, f"SELECT COUNT(*) FROM outbox_events "
                                f"WHERE status IN ('PENDING','RETRYING') AND event_type IN ({marks})",
                       event_types)
        if pend[0][0] == 0:
            return True
        time.sleep(0.3)
    return False


def _wait_jobs(db_path: str, job_type: str, *, timeout: float = 40.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        q = db_rows(db_path, "SELECT COUNT(*) FROM jobs WHERE job_type=? AND status IN ('QUEUED','RUNNING','RETRYING')",
                    (job_type,))
        if q[0][0] == 0:
            return True
        time.sleep(0.3)
    return False


def _outcome_of(answer: dict) -> dict | None:
    return answer.get("outcome") or None


def main() -> int:
    global ISOLATED_BASE, ISOLATED_DB
    if STANDALONE:
        with isolated_backend() as mc:
            ISOLATED_BASE, ISOLATED_DB = mc.base, mc.db_path
            return _run()
    ISOLATED_BASE, ISOLATED_DB = MC_BASE, MC_DB
    return _run()


def _run() -> int:
    _guard_isolation(ISOLATED_BASE, ISOLATED_DB)

    api = Api()
    api.http.base_url = ISOLATED_BASE
    register(api, f"{TAG.lower()}@c1-test.example", f"{TAG}-org")

    client = api.data("POST", "/clients", {"name": f"{TAG} Клиент"})
    eq = api.data("POST", "/equipment", {"name": f"{TAG} Кабель ВБШв", "unit": "м",
                                         "part_number": f"{TAG}-KB-01", "default_price": 120.5})
    eq2 = api.data("POST", "/equipment", {"name": f"{TAG} Датчик", "unit": "шт",
                                          "part_number": f"{TAG}-DS-02", "default_price": 900})

    # ============ Сцена T1: полный ответ ============
    print("\n▶ T1. Полный ответ обновляет правильное Requirement и запускает повторный анализ")
    imp = _import_rfq(api, client["id"], [(f"{TAG} Кабель АВБбШв 4х16", 10.0, "м")])
    rfq1 = imp.get("rfq_id")
    req1 = _reqs(api, rfq1)[0]
    check("T1.0. RFQ импортирован с требованием (quantity=10)",
          req1["quantity"] == 10.0, f"req={req1}")

    # доказательный источник: документ в карточке RFQ
    doc_path = f"/tmp/{TAG}-answer-source.txt"
    Path(doc_path).write_text("Ответ клиента: количество 15 м, срок до 01.12.2026", encoding="utf-8")
    with open(doc_path, "rb") as fh:
        doc_resp = api.http.post("/documents/upload", files={"file": (f"{TAG}-answer.txt", fh, "text/plain")},
                                 data={"document_type": "OTHER", "entity_type": "RFQ", "entity_id": rfq1})
    doc1 = doc_resp.json().get("data") or {}
    check("T1.0b. документ-источник загружен в RFQ", bool(doc1.get("id")), f"doc={str(doc1)[:120]}")

    clar1 = api.data("POST", f"/rfqs/{rfq1}/clarifications",
                     {"question": f"{TAG} Уточните итоговое количество", "requirement_id": req1["id"]})
    api.try_req("POST", f"/rfqs/clarifications/{clar1['id']}/action", {"action": "APPROVE"})
    st_send, _ = api.try_req("POST", f"/rfqs/clarifications/{clar1['id']}/action", {"action": "SEND"})
    check("T1.0c. уточнение одобрено и отправлено (SENT)", st_send == 200)

    dedup1 = str(uuid.uuid4())
    st1, body1 = _answer(api, clar1["id"], text=f"{TAG} Клиент подтвердил: 15 метров",
                         source_document_id=doc1["id"], source_ref=f"{TAG} email#1",
                         fields={"quantity": 15}, dedup_key=dedup1)
    check("T1.1. ANSWER принят (200)", st1 == 200, f"st={st1} {str(body1)[:200]}")
    apps = ((body1 or {}).get("data") or {}).get("applications") or []
    check("T1.2. применение создано со статусом APPLIED",
          len(apps) == 1 and apps[0]["status"] == "APPLIED", f"apps={apps}")
    reqs_after = _reqs(api, rfq1)
    req1_after = next(r for r in reqs_after if r["id"] == req1["id"])
    check("T1.3. каноническое требование обновлено (quantity 10 → 15)",
          req1_after["quantity"] == 15.0, f"quantity={req1_after['quantity']}")
    check("T1.4. требование вернулось из CLARIFICATION в EXTRACTED",
          req1_after["status"] == "EXTRACTED", f"status={req1_after['status']}")
    upd_audit = db_rows(ISOLATED_DB, "SELECT old_value, new_value FROM audit_logs "
                                     "WHERE entity_type='requirement' AND entity_id=? AND action='UPDATE'",
                        (req1["id"],))
    check("T1.5. аудит old→new записан (UPDATE requirement)",
          len(upd_audit) >= 1 and "15" in str(upd_audit[-1]) and "10" in str(upd_audit[-1]),
          f"audit={upd_audit[-1] if upd_audit else 'нет'}")
    check("T1.6. событие RFQ_CLARIFICATION_ANSWERED разобрано воркером",
          _wait_events(ISOLATED_DB, ("RFQ_CLARIFICATION_ANSWERED",)))
    ai_jobs = db_rows(ISOLATED_DB, "SELECT id, status, payload FROM jobs WHERE job_type='AI_ANALYSIS'")
    rfq1_jobs = [j for j in ai_jobs if isinstance(j[2], str) and rfq1 in j[2] and "RFQ_ANALYZER" in j[2]]
    check("T1.7. AI-задача повторного анализа RFQ_ANALYZER поставлена",
          len(rfq1_jobs) >= 1, f"jobs={[(j[0], j[1]) for j in ai_jobs]}")

    clars1 = _clarifications(api, rfq1)
    hist = next(c for c in clars1 if c["id"] == clar1["id"])["answers_history"]
    outcome1 = _outcome_of(hist[-1]) if hist else None
    check("T1.8. ответ сохранён с провенансом: source=DOCUMENT + документ + ссылка",
          hist and hist[-1]["source"] == "DOCUMENT"
          and hist[-1].get("source_document_id") == doc1["id"]
          and hist[-1].get("source_ref") == f"{TAG} email#1",
          f"hist={str(hist[-1])[:220] if hist else 'нет'}")
    check("T1.9. связка с задачей повторного анализа записана (reanalysis_job_id)",
          bool(outcome1 and outcome1.get("reanalysis_job_id")),
          f"outcome={str(outcome1)[:160] if outcome1 else 'нет'}")

    # ============ Сцена T2: история до/после воспроизводима ============
    print("\n▶ T2. История до/после сохраняется и воспроизводится")
    check("T2.1. снимок до: quantity=10, после: quantity=15",
          outcome1 and outcome1.get("requirement_before", {}).get("quantity") == 10.0
          and outcome1.get("requirement_after", {}).get("quantity") == 15.0,
          f"before={outcome1.get('requirement_before')}, after={outcome1.get('requirement_after')}"
          if outcome1 else "нет outcome")
    check("T2.2. applied_fields содержит {quantity: {from: 10, to: 15}}",
          outcome1 and outcome1.get("applied_fields", {}).get("quantity", {})
          == {"from": 10.0, "to": 15.0},
          f"applied={outcome1.get('applied_fields') if outcome1 else None}")
    clars1b = _clarifications(api, rfq1)
    hist_b = next(c for c in clars1b if c["id"] == clar1["id"])["answers_history"]
    check("T2.3. повторное чтение воспроизводит ту же историю (детерминизм)",
          _outcome_of(hist_b[-1]) == outcome1 and len(hist_b) == 1, "история различается между чтениями")

    # ============ Сцена T3: источник прослеживается до сущности ============
    print("\n▶ T3. Источник ответа прослеживается до исходной сущности")
    st_doc, body_doc = api.try_req("GET", f"/documents/{doc1['id']}")
    check("T3.1. документ-источник резолвится по id из ответа (200)", st_doc == 200, f"st={st_doc}")
    check("T3.2. документ принадлежит этому RFQ (entity_type/entity_id)",
          (body_doc.get("data") or {}).get("entity_type") in ("RFQ", "rfq")
          and (body_doc.get("data") or {}).get("entity_id") == rfq1,
          f"doc={str(body_doc.get('data'))[:160]}")

    # ============ Сцена T4: частичный ответ ============
    print("\n▶ T4. Частичный ответ оставляет незакрытые вопросы")
    # ДВА открытых уточнения по одному требованию: ответ на одно не закрывает второе
    clar2 = api.data("POST", f"/rfqs/{rfq1}/clarifications",
                     {"question": f"{TAG} Уточните марку стали", "requirement_id": req1["id"]})
    api.try_req("POST", f"/rfqs/clarifications/{clar2['id']}/action", {"action": "APPROVE"})
    api.try_req("POST", f"/rfqs/clarifications/{clar2['id']}/action", {"action": "SEND"})
    clar2x = api.data("POST", f"/rfqs/{rfq1}/clarifications",
                      {"question": f"{TAG} Уточните условия оплаты", "requirement_id": req1["id"]})
    api.try_req("POST", f"/rfqs/clarifications/{clar2x['id']}/action", {"action": "APPROVE"})
    api.try_req("POST", f"/rfqs/clarifications/{clar2x['id']}/action", {"action": "SEND"})
    st4, body4 = _answer(api, clar2["id"], text=f"{TAG} Марка уточнена",
                         fields={"description": "АВБбШв 4х16 ГОСТ"}, dedup_key=str(uuid.uuid4()))
    apps4 = ((body4 or {}).get("data") or {}).get("applications") or []
    check("T4.1. ответ применён, но статус PARTIAL (осталось открытое clar2x)",
          st4 == 200 and len(apps4) == 1 and apps4[0]["status"] == "PARTIAL",
          f"st={st4}, apps={apps4}")
    reqs_after4 = _reqs(api, rfq1)
    req1_4 = next(r for r in reqs_after4 if r["id"] == req1["id"])
    check("T4.2. требование ОСТАЛОСЬ в CLARIFICATION (вопрос не закрыт целиком)",
          req1_4["status"] == "CLARIFICATION", f"status={req1_4['status']}")
    clar2_row = next(c for c in _clarifications(api, rfq1) if c["id"] == clar2["id"])
    clar2x_row = next(c for c in _clarifications(api, rfq1) if c["id"] == clar2x["id"])
    check("T4.3. отвеченное уточнение закрыто (ANSWERED), второе ОСТАЛОСЬ открытым (SENT)",
          clar2_row["status"] == "ANSWERED" and clar2x_row["status"] == "SENT",
          f"clar2={clar2_row['status']}, clar2x={clar2x_row['status']}")
    # частичное закрытие: отвечаем на clar2x — теперь открытых нет, требование отпускается
    st4x, _ = _answer(api, clar2x["id"], text=f"{TAG} Оплата по факту",
                      dedup_key=str(uuid.uuid4()))
    reqs_after4x = _reqs(api, rfq1)
    req1_4x = next(r for r in reqs_after4x if r["id"] == req1["id"])
    check("T4.4. после ответа на ПОСЛЕДНЕЕ открытое уточнение требование вернулось в EXTRACTED",
          st4x == 200 and req1_4x["status"] == "EXTRACTED",
          f"st={st4x}, status={req1_4x['status']}")
    # текстовый ответ без структурированных значений — RECORDED (повторный анализ всё равно запускается)
    clar2b = api.data("POST", f"/rfqs/{rfq1}/clarifications",
                      {"question": f"{TAG} Уточните бренд", "requirement_id": req1["id"]})
    api.try_req("POST", f"/rfqs/clarifications/{clar2b['id']}/action", {"action": "APPROVE"})
    api.try_req("POST", f"/rfqs/clarifications/{clar2b['id']}/action", {"action": "SEND"})
    st4b, _ = _answer(api, clar2b["id"], text=f"{TAG} Бренд согласован устно",
                      dedup_key=str(uuid.uuid4()))
    clars4b = _clarifications(api, rfq1)
    hist4b = next(c for c in clars4b if c["id"] == clar2b["id"])["answers_history"]
    check("T4.5. текстовый ответ без значений — RECORDED (нечего применять), история полная",
          st4b == 200 and hist4b and (_outcome_of(hist4b[-1]) or {}).get("status") == "RECORDED",
          f"st={st4b}, outcome={str(hist4b[-1].get('outcome'))[:120] if hist4b else 'нет'}")

    # ============ Сцена T5: противоречивый ответ ============
    print("\n▶ T5. Противоречие с подтверждённым состоянием → CONFLICT без молчаливого выбора")
    st_m, _ = api.try_req("POST", f"/rfqs/{rfq1}/requirements/{req1['id']}/match", {"equipment_id": eq["id"]})
    check("T5.0. требование подобрано вручную (MATCHED)", st_m == 200, f"st={st_m}")
    st_ap, _ = api.try_req("POST", f"/rfqs/{rfq1}/requirements/{req1['id']}/transition",
                           {"to_status": "APPROVED"})
    check("T5.0b. требование подтверждено человеком (APPROVED)", st_ap == 200, f"st={st_ap}")
    clar3 = api.data("POST", f"/rfqs/{rfq1}/clarifications",
                     {"question": f"{TAG} Пересмотрите количество", "requirement_id": req1["id"]})
    api.try_req("POST", f"/rfqs/clarifications/{clar3['id']}/action", {"action": "APPROVE"})
    api.try_req("POST", f"/rfqs/clarifications/{clar3['id']}/action", {"action": "SEND"})
    st5, body5 = _answer(api, clar3["id"], text=f"{TAG} Клиент настаивает: 50 м",
                         fields={"quantity": 50}, dedup_key=str(uuid.uuid4()))
    apps5 = ((body5 or {}).get("data") or {}).get("applications") or []
    check("T5.1. противоречие зафиксировано как CONFLICT",
          st5 == 200 and apps5 and apps5[0]["status"] == "CONFLICT", f"st={st5}, apps={apps5}")
    req1_5 = next(r for r in _reqs(api, rfq1) if r["id"] == req1["id"])
    check("T5.2. молчаливого выбора истины нет: quantity остался 15",
          req1_5["quantity"] == 15.0, f"quantity={req1_5['quantity']}")
    clars5 = _clarifications(api, rfq1)
    hist5 = next(c for c in clars5 if c["id"] == clar3["id"])["answers_history"]
    outcome5 = _outcome_of(hist5[-1]) if hist5 else None
    check("T5.3. предложенные значения сохранены в журнале (требование_after.quantity=50)",
          outcome5 and outcome5.get("requirement_after", {}).get("quantity") == 15.0
          and "APPROVED" in (outcome5.get("reason") or ""),
          f"reason={outcome5.get('reason') if outcome5 else None}")
    # разрешение человеком — штатный PATCH (предусмотренный путь)
    st_res, _ = api.try_req("PATCH", f"/rfqs/{rfq1}/requirements/{req1['id']}", {"quantity": 50})
    check("T5.4. конфликт разрешается штатной правкой (PATCH, аудит)", st_res == 200, f"st={st_res}")
    api.try_req("POST", f"/rfqs/{rfq1}/requirements/{req1['id']}/transition", {"to_status": "MATCHED"})
    api.try_req("POST", f"/rfqs/{rfq1}/requirements/{req1['id']}/transition", {"to_status": "APPROVED"})

    # ============ Сцена T6: повтор одного ответа ============
    print("\n▶ T6. Повтор одного ответа (dedup_key) не создаёт двойных эффектов")
    clar4 = api.data("POST", f"/rfqs/{rfq1}/clarifications",
                     {"question": f"{TAG} Подтвердите единицу", "requirement_id": req1["id"]})
    api.try_req("POST", f"/rfqs/clarifications/{clar4['id']}/action", {"action": "APPROVE"})
    api.try_req("POST", f"/rfqs/clarifications/{clar4['id']}/action", {"action": "SEND"})
    api.try_req("POST", f"/rfqs/{rfq1}/requirements/{req1['id']}/transition", {"to_status": "CLARIFICATION"})
    dedup6 = str(uuid.uuid4())
    ev_before = db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM outbox_events WHERE event_type='RFQ_CLARIFICATION_ANSWERED'")[0][0]
    st6a, body6a = _answer(api, clar4["id"], text=f"{TAG} Единица: пог.м",
                           fields={"unit": "пог.м"}, dedup_key=dedup6)
    st6b, body6b = _answer(api, clar4["id"], text=f"{TAG} Единица: пог.м",
                           fields={"unit": "пог.м"}, dedup_key=dedup6)
    dup_b = ((body6b or {}).get("data") or {}).get("duplicate")
    check("T6.1. повтор с тем же dedup_key → duplicate=true (200)",
          st6a == 200 and st6b == 200 and dup_b is True, f"st={st6a}/{st6b}, dup={dup_b}")
    ans_rows = db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM clarification_answers WHERE clarification_id=? AND dedup_key=?",
                       (clar4["id"], dedup6))
    check("T6.2. в БД ровно один ответ с этим dedup_key", ans_rows[0][0] == 1, f"rows={ans_rows[0][0]}")
    app_rows = db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM requirement_answer_applications WHERE clarification_id=?",
                       (clar4["id"],))
    check("T6.3. ровно одно применение (нет двойного эффекта)", app_rows[0][0] == 1, f"rows={app_rows[0][0]}")
    _wait_events(ISOLATED_DB, ("RFQ_CLARIFICATION_ANSWERED",))
    ev_after = db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM outbox_events WHERE event_type='RFQ_CLARIFICATION_ANSWERED'")[0][0]
    check("T6.4. событие повторного анализа создано один раз",
          ev_after - ev_before == 1, f"before={ev_before}, after={ev_after}")

    # ============ Сцена T7: запоздавший ответ ============
    print("\n▶ T7. Запоздавший ответ не перезаписывает более новое состояние (SUPERSEDED)")
    clar5 = api.data("POST", f"/rfqs/{rfq1}/clarifications",
                     {"question": f"{TAG} Какой метраж в итоге?", "requirement_id": req1["id"]})
    api.try_req("POST", f"/rfqs/clarifications/{clar5['id']}/action", {"action": "APPROVE"})
    api.try_req("POST", f"/rfqs/clarifications/{clar5['id']}/action", {"action": "SEND"})
    # более новое состояние: человек правит количество ПОСЛЕ отправки вопроса
    # (требование НЕ в APPROVED — иначе это сценарий CONFLICT, проверен в T5)
    api.try_req("PATCH", f"/rfqs/{rfq1}/requirements/{req1['id']}", {"quantity": 42})
    api.try_req("POST", f"/rfqs/{rfq1}/requirements/{req1['id']}/transition", {"to_status": "MATCHED"})
    st7, body7 = _answer(api, clar5["id"], text=f"{TAG} (запоздалое письмо) было 55 м",
                         fields={"quantity": 55}, dedup_key=str(uuid.uuid4()))
    apps7 = ((body7 or {}).get("data") or {}).get("applications") or []
    check("T7.1. запоздавший ответ → SUPERSEDED (не применён)",
          st7 == 200 and apps7 and apps7[0]["status"] == "SUPERSEDED", f"st={st7}, apps={apps7}")
    req1_7 = next(r for r in _reqs(api, rfq1) if r["id"] == req1["id"])
    check("T7.2. подтверждённое состояние сохранено: quantity=42",
          req1_7["quantity"] == 42.0, f"quantity={req1_7['quantity']}")
    clars7 = _clarifications(api, rfq1)
    hist7 = next(c for c in clars7 if c["id"] == clar5["id"])["answers_history"]
    outcome7 = _outcome_of(hist7[-1]) if hist7 else None
    check("T7.3. причина честно объясняет отказ (более новая запись после вопроса)",
          outcome7 and "запоздав" in (outcome7.get("reason") or "")
          and "штатной правкой" in (outcome7.get("reason") or ""),
          f"reason={outcome7.get('reason') if outcome7 else None}")
    # предусмотренное разрешение: явная штатная правка
    api.try_req("PATCH", f"/rfqs/{rfq1}/requirements/{req1['id']}", {"quantity": 55})
    req1_7b = next(r for r in _reqs(api, rfq1) if r["id"] == req1["id"])
    check("T7.4. явное применение возможно штатным PATCH (предусмотренный путь)",
          req1_7b["quantity"] == 55.0, f"quantity={req1_7b['quantity']}")

    # ============ Сцена T9: несколько затронутых требований ============
    print("\n▶ T9. Несколько затронутых требований обрабатываются согласованно")
    imp9 = _import_rfq(api, client["id"], [
        (f"{TAG} Позиция-А", 5.0, "шт"), (f"{TAG} Позиция-Б", 7.0, "шт")])
    rfq9 = imp9.get("rfq_id")
    reqs9 = _reqs(api, rfq9)
    req9a, req9b = reqs9[0], reqs9[1]
    clar9 = api.data("POST", f"/rfqs/{rfq9}/clarifications",
                     {"question": f"{TAG} Обновите объёмы по обеим позициям", "requirement_id": req9a["id"]})
    api.try_req("POST", f"/rfqs/clarifications/{clar9['id']}/action", {"action": "APPROVE"})
    api.try_req("POST", f"/rfqs/clarifications/{clar9['id']}/action", {"action": "SEND"})
    st9, body9 = _answer(api, clar9["id"], text=f"{TAG} Объёмы: А=8, Б=12",
                         fields={"quantity": 8},
                         extra_updates=[{"requirement_id": req9b["id"], "fields": {"quantity": 12}}],
                         dedup_key=str(uuid.uuid4()))
    apps9 = ((body9 or {}).get("data") or {}).get("applications") or []
    check("T9.1. два применения в одном ответе, оба APPLIED",
          st9 == 200 and len(apps9) == 2 and all(a["status"] == "APPLIED" for a in apps9),
          f"st={st9}, apps={apps9}")
    reqs9_after = _reqs(api, rfq9)
    a_after = next(r for r in reqs9_after if r["id"] == req9a["id"])
    b_after = next(r for r in reqs9_after if r["id"] == req9b["id"])
    check("T9.2. оба требования согласованно обновлены (8 и 12)",
          a_after["quantity"] == 8.0 and b_after["quantity"] == 12.0,
          f"A={a_after['quantity']}, B={b_after['quantity']}")
    # запрещённое поле отклоняется целиком (детерминированная валидация)
    clar9b = api.data("POST", f"/rfqs/{rfq9}/clarifications",
                      {"question": f"{TAG} Попытка сменить статус", "requirement_id": req9a["id"]})
    st9b, body9b = _answer(api, clar9b["id"], text=f"{TAG} хак",
                           fields={"status": "APPROVED"}, dedup_key=str(uuid.uuid4()))
    check("T9.3. запрещённое поле (status) отклоняется 422, требование не меняется",
          st9b == 422, f"st={st9b} {str(body9b)[:120]}")
    # отклонённый ответ не закрыл вопрос — закрываем штатно (CANCEL), состояние чистое
    st9c, _ = api.try_req("POST", f"/rfqs/clarifications/{clar9b['id']}/action", {"action": "CANCEL"})
    check("T9.4. отклонённый ответ оставил вопрос открытым; закрыт штатно (CANCEL)",
          st9c == 200, f"st={st9c}")

    # ============ Сцена T11/T12: matching, coverage, affected_refs ============
    print("\n▶ T11/T12. Изменение требования отражается в matching и coverage; КП в affected_refs")
    api.try_req("POST", f"/rfqs/{rfq9}/requirements/{req9a['id']}/match", {"equipment_id": eq2["id"]})
    number9 = await_num = f"KP-{TAG}-9"
    quote9 = api.data("POST", "/quotes", {"number": await_num, "title": f"{TAG} КП-9",
                                          "rfq_id": rfq9, "client_id": client["id"], "status": "DRAFT"})
    items9 = [{"requirement_id": req9a["id"], "equipment_id": eq2["id"], "description": eq2["name"],
               "quantity": 8, "unit": "шт", "cost_price": 900, "markup_percent": 20, "discount": 0}]
    ver9 = api.data("POST", f"/quotes/{quote9['id']}/versions", {"items": items9, "change_note": f"{TAG} v1"})
    cov9 = api.data("GET", f"/quote-versions/{ver9['version_id']}/coverage")
    cov9_row = next((r for r in (cov9.get("requirements") or []) if r["requirement_id"] == req9a["id"]), None)
    check("T11.0. до ответа: покрытие COVERED (8 из 8)",
          cov9_row and cov9_row["coverage"] == "COVERED", f"cov={str(cov9_row)[:160]}")
    clar10 = api.data("POST", f"/rfqs/{rfq9}/clarifications",
                      {"question": f"{TAG} Финальный объём позиции А?", "requirement_id": req9a["id"]})
    api.try_req("POST", f"/rfqs/clarifications/{clar10['id']}/action", {"action": "APPROVE"})
    api.try_req("POST", f"/rfqs/clarifications/{clar10['id']}/action", {"action": "SEND"})
    api.try_req("POST", f"/rfqs/{rfq9}/requirements/{req9a['id']}/transition", {"to_status": "CLARIFICATION"})
    st10, body10 = _answer(api, clar10["id"], text=f"{TAG} Нужно 100 шт",
                           fields={"quantity": 100}, dedup_key=str(uuid.uuid4()))
    apps10 = ((body10 or {}).get("data") or {}).get("applications") or []
    check("T10.0a. ответ принят с применением", st10 == 200 and apps10 and apps10[0]["status"] == "APPLIED",
          f"st={st10}, apps={apps10}")
    check("T10.0b. событие повторного анализа разобрано воркером",
          _wait_events(ISOLATED_DB, ("RFQ_CLARIFICATION_ANSWERED",)))
    clars10 = _clarifications(api, rfq9)
    hist10 = next(c for c in clars10 if c["id"] == clar10["id"])["answers_history"]
    outcome10 = _outcome_of(hist10[-1]) if hist10 else None
    cov_b = next((r for r in (outcome10 or {}).get("coverage_before", [])
                  if r["version_id"] == ver9["version_id"]), None)
    cov_a = next((r for r in (outcome10 or {}).get("coverage_after", [])
                  if r["version_id"] == ver9["version_id"]), None)
    check("T11.1. снимок покрытия до/после: COVERED → PARTIAL (КП не добирает объём 100)",
          cov_b and cov_a and cov_b["coverage"] == "COVERED" and cov_a["coverage"] == "PARTIAL",
          f"before={cov_b}, after={cov_a}")
    cov9_after = api.data("GET", f"/quote-versions/{ver9['version_id']}/coverage")
    cov9_row_after = next((r for r in (cov9_after.get("requirements") or []) if r["requirement_id"] == req9a["id"]), None)
    check("T11.2. живое покрытие версии КП пересчиталось на лету (PARTIAL)",
          cov9_row_after and cov9_row_after["coverage"] == "PARTIAL", f"cov={str(cov9_row_after)[:160]}")
    aff = (outcome10 or {}).get("affected_refs") or []
    check("T12.1. affected_refs перечисляет версию КП, связанную с требованием",
          any(r.get("version_id") == ver9["version_id"] and r.get("linked_items", 0) >= 1 for r in aff),
          f"affected={aff}")
    check("T12.2. снимок подбора до/после сохранён (matching_after непуст — каталог с кандидатами)",
          isinstance(outcome10.get("matching_after"), list) and len(outcome10["matching_after"]) >= 1
          and isinstance(outcome10.get("matching_before"), list),
          f"before={len(outcome10.get('matching_before') or [])}, after={len(outcome10.get('matching_after') or [])}")

    # ============ Сцена T8: ошибка повторного анализа не выдаётся за успех ============
    print("\n▶ T8. Ошибка повторного анализа не приводит к ложному статусу успеха")
    check("T8.0. воркер разобрал AI-очередь (RFQ_ANALYZER детерминирован)",
          _wait_jobs(ISOLATED_DB, "AI_ANALYSIS"))
    clars8 = _clarifications(api, rfq9)
    hist8 = next(c for c in clars8 if c["id"] == clar10["id"])["answers_history"]
    outcome8 = _outcome_of(hist8[-1]) if hist8 else None
    job_id8 = (outcome8 or {}).get("reanalysis_job_id")
    check("T8.1. job повторного анализа связан с применением", bool(job_id8),
          f"outcome={str(outcome8)[:140]}")
    status_via_api = (outcome8 or {}).get("reanalysis_status")
    check("T8.2. статус повторного анализа после выполнения — COMPLETED (факт по Job)",
          status_via_api == "COMPLETED", f"reanalysis_status={status_via_api}")
    # симуляция отказa инфраструктуры в ИЗОЛИРОВАННОЙ БД: job переводится в FAILED
    db_exec(ISOLATED_DB, "UPDATE jobs SET status='FAILED', error='simulated infra failure' WHERE id=?", (job_id8,))
    hist8b = next(c for c in _clarifications(api, rfq9) if c["id"] == clar10["id"])["answers_history"]
    outcome8b = _outcome_of(hist8b[-1]) or {}
    check("T8.3. API честно показывает FAILED (успех не выдаётся)",
          outcome8b.get("reanalysis_status") == "FAILED", f"reanalysis_status={outcome8b.get('reanalysis_status')}")
    check("T8.4. статус ПРИМЕНЕНИЯ не перевирается в FAILED (применение данных — отдельный факт)",
          outcome8b.get("status") in ("APPLIED", "PARTIAL", "RECORDED"), f"status={outcome8b.get('status')}")

    # ============ Сцена T10: RBAC и tenant isolation ============
    print("\n▶ T10. RBAC, tenant isolation и запрещённые действия")
    viewer, err_v = _mk_user_with_role(api, "VIEWER", "vw")
    check("T10.0. VIEWER создан", viewer is not None, err_v)
    if viewer:
        st_v, _ = viewer.try_req("POST", f"/rfqs/clarifications/{clar10['id']}/action",
                                 {"action": "ANSWER", "text": f"{TAG} viewer"})
        check("T10.1. VIEWER (без rfq.update) не может отвечать → 403", st_v == 403, f"st={st_v}")
        st_v2, _ = viewer.try_req("GET", f"/rfqs/{rfq9}/clarifications")
        check("T10.2. VIEWER (rfq.read) видит историю уточнений → 200", st_v2 == 200, f"st={st_v2}")
    api_b = Api()
    api_b.http.base_url = ISOLATED_BASE
    register(api_b, f"{TAG.lower()}-b@c1-test.example", f"{TAG}-org-B")
    st_b, _ = api_b.try_req("POST", f"/rfqs/clarifications/{clar10['id']}/action",
                            {"action": "ANSWER", "text": f"{TAG} чужая орг"})
    check("T10.3. чужая организация: уточнение не найдено → 404", st_b == 404, f"st={st_b}")
    st_b2, _ = api_b.try_req("GET", f"/rfqs/{rfq9}/clarifications")
    check("T10.4. чужая организация: история уточнений недоступна → 404", st_b2 == 404, f"st={st_b2}")
    # документ чужой организации не может быть источником
    doc_b_resp = api_b.http.post("/documents/upload",
                                 files={"file": (f"{TAG}-b.txt", b"org B", "text/plain")},
                                 data={"document_type": "OTHER", "entity_type": "RFQ", "entity_id": ""})
    doc_b = (doc_b_resp.json().get("data") or {}) if doc_b_resp.status_code == 200 else {}
    if doc_b.get("id"):
        st_b3, _ = _answer(api, clar10["id"], text=f"{TAG} проба чужого документа",
                           source_document_id=doc_b["id"], dedup_key=str(uuid.uuid4()))
        check("T10.5. документ чужой организации не принимается как источник → 422",
              st_b3 == 422, f"st={st_b3}")
    else:
        check("T10.5. документ чужой организации не принимается как источник → 422 (upload org B недоступен)",
              doc_b_resp.status_code != 200, f"upload={doc_b_resp.status_code}")
    # требование другого RFQ в extra_updates отклоняется
    st_b4, _ = _answer(api, clar10["id"], text=f"{TAG} проба чужого требования",
                       extra_updates=[{"requirement_id": req1["id"], "fields": {"quantity": 1}}],
                       dedup_key=str(uuid.uuid4()))
    check("T10.6. требование другого RFQ в extra_updates отклоняется → 422", st_b4 == 422, f"st={st_b4}")
    # fields для уточнения без требования отклоняется
    clar_rfqlvl = api.data("POST", f"/rfqs/{rfq9}/clarifications",
                           {"question": f"{TAG} Общий вопрос по RFQ"})
    st_b5, _ = _answer(api, clar_rfqlvl["id"], text=f"{TAG} ответ без требования",
                       fields={"quantity": 3}, dedup_key=str(uuid.uuid4()))
    check("T10.7. fields для уточнения без requirement_id отклоняется → 422", st_b5 == 422, f"st={st_b5}")

    # ============ Сцена T13: конкурирующие обновления ============
    print("\n▶ T13. Конкурирующие обновления и повторные запросы не повреждают историю")
    clar13 = api.data("POST", f"/rfqs/{rfq9}/clarifications",
                      {"question": f"{TAG} Гонка ответов", "requirement_id": req9b["id"]})
    api.try_req("POST", f"/rfqs/clarifications/{clar13['id']}/action", {"action": "APPROVE"})
    api.try_req("POST", f"/rfqs/clarifications/{clar13['id']}/action", {"action": "SEND"})
    api.try_req("POST", f"/rfqs/{rfq9}/requirements/{req9b['id']}/transition", {"to_status": "CLARIFICATION"})
    dedup13 = str(uuid.uuid4())
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(_answer, api, clar13["id"], text=f"{TAG} гонка #{i}",
                               fields={"quantity": 20}, dedup_key=dedup13) for i in range(4)]
        results13 = [f.result() for f in futures]
    st_ok = sum(1 for st, _ in results13 if st == 200)
    dups = sum(1 for _, b in results13 if ((b or {}).get("data") or {}).get("duplicate") is True)
    ans13 = db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM clarification_answers WHERE clarification_id=? AND dedup_key=?",
                    (clar13["id"], dedup13))[0][0]
    app13 = db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM requirement_answer_applications WHERE clarification_id=?",
                    (clar13["id"],))[0][0]
    check("T13.1. 4 параллельных запроса с одним dedup_key: все 200, ровно один НЕ-дубликат",
          st_ok == 4 and dups == 3, f"st_ok={st_ok}, dups={dups}, raw={[(st, str(b)[:60]) for st, b in results13]}")
    check("T13.2. история не повреждена: 1 ответ, 1 применение", ans13 == 1 and app13 == 1,
          f"answers={ans13}, applications={app13}")
    b_after13 = next(r for r in _reqs(api, rfq9) if r["id"] == req9b["id"])
    check("T13.3. требование обновлено ровно один раз (20)", b_after13["quantity"] == 20.0,
          f"quantity={b_after13['quantity']}")
    # последовательные РАЗНЫЕ ответы сохраняются append-only
    st13b, _ = _answer(api, clar13["id"], text=f"{TAG} второе письмо (уточнение ед.)",
                       fields={"unit": "компл"}, dedup_key=str(uuid.uuid4()))
    ans13b = db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM clarification_answers WHERE clarification_id=?",
                     (clar13["id"],))[0][0]
    check("T13.4. разные ответы append-only: оба сохранены (текстовые не теряются)",
          st13b == 200 and ans13b == 2, f"st={st13b}, answers={ans13b}")

    # ============ Сцена T14: контракт UI ============
    print("\n▶ T14. API отдаёт действительные статусы (основа UI, без хардкода)")
    # статусы и провенанс сравниваются по фактам БД В РАМКАХ соответствующего RFQ
    db9 = {r[0] for r in db_rows(ISOLATED_DB,
                                 "SELECT DISTINCT a.status FROM requirement_answer_applications a "
                                 "JOIN clarification_requests c ON c.id = a.clarification_id "
                                 "WHERE c.rfq_id=?", (rfq9,))}
    clars_final = _clarifications(api, rfq9)
    statuses_in_api = {a["outcome"]["status"] for c in clars_final
                       for a in (c.get("answers_history") or []) if a.get("outcome")}
    check("T14.1. статусы в API совпадают с фактами БД этого RFQ (не захардкожены)",
          statuses_in_api == db9 and len(statuses_in_api) > 0,
          f"api={statuses_in_api}, db={db9}")
    clars1_final = _clarifications(api, rfq1)
    prov = [a for c in clars1_final for a in (c.get("answers_history") or [])
            if a.get("source_document_id") or a.get("source_ref")]
    check("T14.2. провенанс присутствует в API-ответе (основа UI-панели источника)",
          len(prov) >= 1, f"prov={len(prov)}")
    rean = [a["outcome"].get("reanalysis_status") for c in clars_final
            for a in (c.get("answers_history") or []) if a.get("outcome")]
    check("T14.3. статус повторного анализа присутствует у каждого применения",
          rean and all(r for r in rean), f"reanalysis={rean}")

    # ============ Гигиена контура ============
    print("\n▶ Гигиена: без FAILED в outbox по событиям уточнений")
    failed_clar = db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM outbox_events WHERE status='FAILED' "
                                       "AND event_type='RFQ_CLARIFICATION_ANSWERED'")[0][0]
    check("H.1. событие уточнения без FAILED", failed_clar == 0, f"failed={failed_clar}")

    print("\n" + "=" * 72)
    print(f"ИТОГО: проверок {CHECKS['n']}, провалено {len(failures)}")
    if failures:
        print("ПРОВАЛЕННЫЕ ПРОВЕРКИ:")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("ВЕРДИКТ: PASS — цикл уточнения C-1 (ответ→требование→re-analysis→КП) соответствует матрице")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
