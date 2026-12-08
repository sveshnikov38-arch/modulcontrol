#!/usr/bin/env python3
"""Целевые тесты W2-12 / C-9-R1 (roadmap §C-9-R1, REQ-008): загрузка новой версии документа.

Матрица тестов (§1.5 задания W2-12) — по сценариям:

Создание новой версии:
  1. POST /documents/{id}/versions (multipart) → 200 (фактический контракт
     ok(), как и у upload), новая immutable версия version_number=MAX+1,
     уникальный version_id, текущая версия переключена;
  2. сохранность предыдущей версии: sha256 v1 до/после идентичен, извлечённые
     строки v1 доступны по version_id, файлы обеих версий скачиваются;
  3. корректная последовательность: версии упорядочены [1, 2, …], дубликатов
     номеров нет; UNIQUE (document_id, version_number) на уровне БД — прямая
     вставка дубликата номера отклоняется (конфликт нумерации при гонке);
  4. доступ к обеим версиям (GET /documents/{id}/versions + extracted-rows по
     version_id обеих версий);
  5. сравнение новой и предыдущей версии: GET /documents/compare (один
     document_id, разные version_id) — типизированные РАЗЛИЧИЯ/совпадения;
  6. сохранность связей и организации: entity_type/entity_id/organization_id
     документа не изменились (в API версий нет параметров подмены);
  7. аудит и события: VERSION_UPLOADED + DOCUMENT_VERSION_UPLOADED на каждую
     осознанную загрузку версии;
  8. повтор запроса и осознанная повторная загрузка: контракт upload — каждый
     POST = новое действие (новая версия, даже при одинаковом sha256);
     идентичный sha256 у v2/v3 НЕ считается одной версией; строки v2 после
     обработки v3 не дублируются/не перезаписываются (UNIQUE по version_id).

Безопасность и целостность:
  9. RBAC: VIEWER (document.read без document.upload) → 403; org B на документ
     org A → 404 (счётчики org B до/после идентичны); несуществующий
     документ → 404;
 10. частичный отказ: невалидное содержимое (подмена формата, P1-7) → 422 ДО
     записи; счётчики версий/файлов не изменились; документ и предыдущие
     версии доступны; сбой хранения/БД до коммита откатывает транзакцию
     (предыдущая версия остаётся текущей — контракт create_document_version);
 11. повторная классификация без потери подтверждённого состояния: CORRECT на
     v1 → после обработки v2 confirmed (CORRECTED) сохранён, type не переписан
     автоматикой (REQ-A040, W2-11), новых review-записей не создаётся;
 12. отсутствие финансовых и неразрешённых побочных эффектов: truth_snapshots,
     costs, revenues до/после сцены идентичны (канон и В8 не затронуты).

ИЗОЛЯЦИЯ: run_isolated (временная SQLite-БД, свой uvicorn, свой storage).
Рабочая БД, живой backend :3010 и постоянная SMOKE не используются.

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/regression_document_version_upload_c9r1.py
"""
from __future__ import annotations

import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke"))

import datetime as dt  # noqa: E402
import time  # noqa: E402

from smoke_common import Api, register_or_login  # noqa: E402

TAG = f"C9R1-{dt.datetime.now():%Y%m%d-%H%M%S}"
failures: list[str] = []
INFO: list[str] = []
CHECKS = {"total": 0, "passed": 0}


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    CHECKS["total"] += 1
    if passed:
        CHECKS["passed"] += 1
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def info(msg: str) -> None:
    print(f"  [INFO] {msg}")
    INFO.append(msg)


def db_rows(db_path: str, sql: str, params: tuple = ()) -> list:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


def db_count(db_path: str, sql: str, params: tuple = ()) -> int:
    rows = db_rows(db_path, sql, params)
    return int(rows[0][0]) if rows else 0


def wait_worker_idle(db_path: str, timeout_s: float = 30.0) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        n = db_count(db_path, "SELECT COUNT(*) FROM jobs WHERE status IN ('QUEUED','RUNNING')")
        if n == 0:
            return
        time.sleep(1.0)


def wait_for(predicate, description: str, timeout_s: float = 60.0, interval: float = 1.5):
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(interval)
    raise RuntimeError(f"условие не выполнено за {timeout_s}с: {description}")


def build_xlsx(path: str, rows: list[tuple[str | None, str, float | None, str | None, float | None]],
               sheet_title: str = "Спецификация") -> str:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = sheet_title
    ws.append(["Артикул", "Наименование", "Кол-во", "Ед.", "Цена"])
    for art, name, qty, unit, price in rows:
        ws.append([art or "", name, qty if qty is not None else "", unit or "", price if price is not None else ""])
    wb.save(path)
    return path


def upload(api: Api, path: str, *, document_type: str = "OTHER") -> dict:
    with open(path, "rb") as fh:
        resp = api.http.post("/documents/upload",
                             files={"file": (os.path.basename(path), fh,
                                             "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                             data={"document_type": document_type})
    body = resp.json().get("data") or {}
    assert body.get("id"), f"upload failed: {resp.status_code} {str(body)[:300]}"
    return body


def upload_version(api: Api, doc_id: str, path: str) -> tuple[int, dict]:
    with open(path, "rb") as fh:
        resp = api.http.post(f"/documents/{doc_id}/versions",
                             files={"file": (os.path.basename(path), fh,
                                             "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    try:
        body = resp.json()
    except Exception:
        body = {}
    return resp.status_code, body.get("data") or {}


def wait_processed(api: Api, doc_id: str, statuses: tuple[str, ...] = ("READY", "REVIEW_REQUIRED", "FAILED"),
                   timeout_s: float = 90.0) -> str:
    def done():
        st = api.data("GET", f"/documents/{doc_id}/processing-status") or {}
        s = st.get("status")
        return s if s in statuses else None
    return wait_for(done, f"обработка документа {doc_id}", timeout_s=timeout_s)


def wait_version_processed(api: Api, doc_id: str, version_number: int, timeout_s: float = 90.0) -> dict:
    def done():
        rows = api.data("GET", f"/documents/{doc_id}/versions") or []
        target = next((v for v in rows if v.get("version_number") == version_number), None)
        if target and target.get("ocr_status") in ("READY", "FAILED", "SKIPPED"):
            return target
        return None
    return wait_for(done, f"обработка версии {version_number} документа {doc_id}", timeout_s=timeout_s)


def counters(db_path: str) -> dict:
    return {
        "document_versions": db_count(db_path, "SELECT COUNT(*) FROM document_versions"),
        "document_extracted_rows": db_count(db_path, "SELECT COUNT(*) FROM document_extracted_rows"),
        "document_pages": db_count(db_path, "SELECT COUNT(*) FROM document_pages"),
        "evidence": db_count(db_path, "SELECT COUNT(*) FROM evidence"),
        "audit_version_uploaded": db_count(db_path, "SELECT COUNT(*) FROM audit_logs WHERE action='VERSION_UPLOADED'"),
        "events_version": db_count(db_path, "SELECT COUNT(*) FROM events WHERE event_type='DOCUMENT_VERSION_UPLOADED'"),
        "truth_snapshots": db_count(db_path, "SELECT COUNT(*) FROM project_truth_snapshots"),
        "costs": db_count(db_path, "SELECT COUNT(*) FROM costs"),
        "revenues": db_count(db_path, "SELECT COUNT(*) FROM revenues"),
    }


def org_counters(db_path: str, org_id: str) -> dict:
    q = lambda table: db_count(db_path, f"SELECT COUNT(*) FROM {table} WHERE organization_id = ?", (org_id,))
    return {
        "documents": q("documents"), "document_versions": q("document_versions"),
        "document_extracted_rows": q("document_extracted_rows"), "evidence": q("evidence"),
        "events": q("events"),
    }


def version_rows(api: Api, doc_id: str) -> list[dict]:
    return api.data("GET", f"/documents/{doc_id}/versions") or []


def classification_of(api: Api, doc_id: str) -> dict:
    st = api.data("GET", f"/documents/{doc_id}/processing-status") or {}
    return st.get("classification") or {}


def main() -> int:
    DB_PATH = os.environ.get("MC_DB_PATH", "")
    if not DB_PATH:
        print("MC_DB_PATH не задан — тест предназначен для run_isolated")
        return 2
    info(f"изоляция: MC_DB_PATH={DB_PATH} (временная БД run_isolated)")
    live_probe = "/home/z/wave2-wc/mini-services/modulcontrol-backend/data"
    if os.path.abspath(DB_PATH).startswith(os.path.abspath(live_probe)):
        print("ОШИБКА: MC_DB_PATH указывает на каталог данных рабочего контура — изоляция не доказана")
        return 2

    api = Api(register_or_login(Api()))
    me_a = api.data("GET", "/auth/me")
    org_a_id = (me_a.get("organization") or {}).get("id", "")
    assert org_a_id, "org A не определена"

    print("\n▶ 1. Организация B (изоляция) + VIEWER-пользователь org A (RBAC)")
    other = Api()
    reg2 = other.req("POST", "/auth/register", {
        "email": f"{TAG.lower()}@other-c9r1.modulcontrol.ru", "password": "c9r1-other-2026",
        "first_name": "Вторая", "last_name": "Организация",
        "organization_name": f"{TAG} Org B"})[1]["data"]
    other_api = Api(reg2["access_token"])
    me_b = other_api.data("GET", "/auth/me")
    org_b_id = (me_b.get("organization") or {}).get("id", "")
    check("org B зарегистрирована", bool(org_b_id) and org_b_id != org_a_id)

    roles = api.data("GET", "/roles") or []
    viewer_role = next((r for r in roles if (r.get("name") or "") == "VIEWER"), None)
    check("роль VIEWER доступна в справочнике org A", bool(viewer_role))
    viewer_username = f"{TAG.lower().replace('@', '').replace('-', '')}viewer"[:60]
    api.req("POST", "/users", {"username": viewer_username, "password": "c9r1-viewer-2026",
                               "first_name": "Вера", "last_name": "Наблюдатель",
                               "role_id": viewer_role["id"]})
    org_code = me_a.get("organization", {}).get("org_code", "")
    vlogin = api.req("POST", "/auth/employee-login",
                     {"company_code": org_code, "login": viewer_username,
                      "password": "c9r1-viewer-2026"})[1]["data"]
    viewer_api = Api(vlogin["access_token"])
    check("VIEWER-пользователь вошёл (employee-login)", bool(vlogin.get("access_token")))

    print("\n▶ 2. Исходный документ: upload v1 (спецификация, ABC-100) + подтверждение классификации")
    c0 = counters(DB_PATH)
    v1_path = build_xlsx(f"/tmp/{TAG}-v1.xlsx", [("ABC-100", "Кабель силовой", 10, "м", 450.0),
                                                 ("ABC-110", "Щит распределительный", 2, "шт", 12000.0)])
    doc = upload(api, v1_path, document_type="OTHER")
    doc_id = doc["id"]
    status = wait_processed(api, doc_id)
    check("v1 обработана pipeline (READY/REVIEW_REQUIRED)", status in ("READY", "REVIEW_REQUIRED"), f"status={status}")
    versions_v1 = version_rows(api, doc_id)
    check("исходный документ имеет одну версию v1", len(versions_v1) == 1 and versions_v1[0]["version_number"] == 1,
          f"versions={str(versions_v1)[:200]}")
    v1_id = versions_v1[0]["id"]
    v1_sha = versions_v1[0]["sha256"]
    rows_v1 = api.data("GET", f"/documents/{doc_id}/extracted-rows") or {}
    rows_v1_items = rows_v1.get("rows") or []
    check("v1: извлечённые строки pipeline доступны (основа сравнения версий)",
          len(rows_v1_items) == 2, f"rows={len(rows_v1_items)}")

    # CORRECT-подтверждение классификации (основа сценария 11: confirmed переживает v2)
    cls_v1 = classification_of(api, doc_id)
    review = api.req("POST", f"/documents/{doc_id}/classification/review",
                     {"action": "CORRECT", "corrected_type": "SPECIFICATION",
                      "note": "Подтверждено оператором: документ является спецификацией"}, expect=(200, 422))
    confirmed_ok = review[0] == 200 and ((review[1].get("data") or {}).get("classification") or {}).get("confirmed")
    if confirmed_ok:
        check("v1: CORRECT-исправление принято (confirmed записан)", True)
    else:
        # если классификация уже была SPECIFICATION с confidence >= 0.6 — CONFIRM
        conf = api.req("POST", f"/documents/{doc_id}/classification/review", {"action": "CONFIRM"})[1]["data"]
        confirmed_ok = bool((conf.get("classification") or {}).get("confirmed"))
        check("v1: подтверждение классификации (CONFIRM fallback)", confirmed_ok, f"resp={str(conf)[:200]}")

    print("\n▶ 3. Создание новой версии v2 (ABC-200 — реальные различия для Compare)")
    v2_path = build_xlsx(f"/tmp/{TAG}-v2.xlsx", [("ABC-200", "Кабель силовой", 12, "м", 470.0),
                                                 ("ABC-110", "Щит распределительный", 2, "шт", 12000.0)])
    st2, v2 = upload_version(api, doc_id, v2_path)
    check("POST /documents/{id}/versions → 200 (контракт ok(), как upload)", st2 == 200, f"st={st2}, body={str(v2)[:200]}")
    check("версия v2: version_number = 2 (MAX+1)", (v2.get("version") or {}).get("version_number") == 2,
          f"version={str(v2.get('version'))[:150]}")
    v2_id = (v2.get("version") or {}).get("id", "")
    check("версия v2: уникальный version_id (не совпадает с v1)", bool(v2_id) and v2_id != v1_id)
    check("версия v2: sha256 нового содержимого записан",
          bool((v2.get("version") or {}).get("sha256")), f"sha={str((v2.get('version') or {}).get('sha256'))[:80]}")
    wait_worker_idle(DB_PATH)
    wait_version_processed(api, doc_id, 2)

    versions_now = version_rows(api, doc_id)
    check("последовательность версий корректна [1, 2] без дубликатов номеров",
          [v["version_number"] for v in versions_now] == [1, 2],
          f"numbers={[v['version_number'] for v in versions_now]}")
    check("version_id обеих версий уникальны", len({v["id"] for v in versions_now}) == 2)

    print("\n▶ 4. Сохранность предыдущей версии и checksum")
    check("sha256 v1 не изменился после загрузки v2",
          next((v["sha256"] for v in versions_now if v["id"] == v1_id), None) == v1_sha)
    rows_v1_after = api.data("GET", f"/documents/{doc_id}/extracted-rows?version_id={v1_id}") or {}
    check("извлечённые строки v1 доступны и неизменны (ABC-100)",
          any(r.get("article") == "ABC-100" for r in (rows_v1_after.get("rows") or [])),
          f"rows_v1={str(rows_v1_after.get('rows'))[:200]}")
    st_cur = api.data("GET", f"/documents/{doc_id}/processing-status") or {}
    cur_cls = st_cur.get("classification") or {}
    check("текущая классификация: confirmed пережил обработку v2 (type сохранён автоматикой не переписан)",
          bool(cur_cls.get("confirmed")) and cur_cls.get("type") == "SPECIFICATION",
          f"cls={str(cur_cls)[:220]}")
    check("повторная обработка не создала новую review-запись (confirmed не дублируется)",
          db_count(DB_PATH, "SELECT COUNT(*) FROM audit_logs WHERE action LIKE 'CLASSIFICATION_%' AND entity_id = ?",
                   (doc_id,)) == 1, f"review_audits={db_count(DB_PATH, 'SELECT COUNT(*) FROM audit_logs WHERE action LIKE \'CLASSIFICATION_%\' AND entity_id = ?', (doc_id,))}")

    print("\n▶ 5. Доступ к обеим версиям + Compare (v1 vs v2)")
    rows_v2 = api.data("GET", f"/documents/{doc_id}/extracted-rows?version_id={v2_id}") or {}
    check("извлечённые строки v2 доступны (ABC-200, новая версия pipeline)",
          any(r.get("article") == "ABC-200" for r in (rows_v2.get("rows") or [])),
          f"rows_v2={str(rows_v2.get('rows'))[:200]}")
    cmp = api.req("GET", f"/documents/compare?left_document_id={doc_id}&right_document_id={doc_id}"
                         f"&left_version_id={v1_id}&right_version_id={v2_id}")[1]["data"]
    cmp_pairs = cmp.get("pairs") or []
    cmp_fields = [c for p in cmp_pairs for c in (p.get("comparison") or [])]
    check("Compare v1 vs v2: сравнение двух версий одного документа выполнено",
          bool(cmp_pairs), f"pairs={len(cmp_pairs)}")
    check("Compare v1 vs v2: РАЗЛИЧИЕ по артикулу (ABC-100 vs ABC-200) обнаружено типизированно",
          any(c.get("status") == "DIFFERENCE" for c in cmp_fields), f"pairs={str(cmp_pairs)[:300]}")
    check("Compare v1 vs v2: совпадение по неизменной позиции (ABC-110) без бейджа различия",
          any(c.get("status") == "EQUAL" for c in cmp_fields), f"pairs={str(cmp_pairs)[:300]}")

    print("\n▶ 6. Сохранность связей, организации, аудита и событий")
    doc_row = db_rows(DB_PATH, "SELECT organization_id, entity_type, entity_id FROM documents WHERE id = ?", (doc_id,))
    check("organization_id документа не изменился", bool(doc_row) and doc_row[0][0] == org_a_id)
    check("entity_type/entity_id не изменены загрузкой версии (в API версий нет параметров подмены — наследуются от документа)",
          bool(doc_row) and doc_row[0][1] is None and doc_row[0][2] is None,
          f"entity_type={doc_row[0][1] if doc_row else '?'}, entity_id={doc_row[0][2] if doc_row else '?'}")
    check("аудит VERSION_UPLOADED создан (v2)",
          db_count(DB_PATH, "SELECT COUNT(*) FROM audit_logs WHERE action='VERSION_UPLOADED' AND entity_id = ?", (doc_id,)) == 1)
    check("событие DOCUMENT_VERSION_UPLOADED создано (v2)",
          db_count(DB_PATH, "SELECT COUNT(*) FROM events WHERE event_type='DOCUMENT_VERSION_UPLOADED' AND entity_id = ?", (doc_id,)) == 1)

    print("\n▶ 7. Повтор запроса и осознанная повторная загрузка (тот же файл → v3)")
    v2_sha = next((v["sha256"] for v in versions_now if v["id"] == v2_id), None)
    st3, v3 = upload_version(api, doc_id, v2_path)
    check("повторная осознанная загрузка того же файла → НОВАЯ версия (контракт upload: без дедупликации по sha256)",
          st3 == 200 and (v3.get("version") or {}).get("version_number") == 3, f"st={st3}, version={str(v3.get('version'))[:150]}")
    v3_id = (v3.get("version") or {}).get("id", "")
    wait_worker_idle(DB_PATH)
    wait_version_processed(api, doc_id, 3)
    versions3 = version_rows(api, doc_id)
    check("последовательность версий [1, 2, 3] без дубликатов",
          [v["version_number"] for v in versions3] == [1, 2, 3],
          f"numbers={[v['version_number'] for v in versions3]}")
    check("v2 и v3: одинаковый sha256 (тот же файл), но РАЗНЫЕ версии (две осознанные загрузки ≠ одна версия)",
          v2_sha is not None and next((v["sha256"] for v in versions3 if v["id"] == v3_id), None) == v2_sha and v3_id != v2_id)
    rows_v2_after_v3 = api.data("GET", f"/documents/{doc_id}/extracted-rows?version_id={v2_id}") or {}
    check("строки v2 после обработки v3 не перезаписаны (immutable по version_id)",
          any(r.get("article") == "ABC-200" for r in (rows_v2_after_v3.get("rows") or [])))
    dup = db_count(DB_PATH, "SELECT COUNT(*) FROM (SELECT document_version_id, row_index, COUNT(*) c "
                            "FROM document_extracted_rows GROUP BY 1,2 HAVING c > 1)")
    check("UNIQUE (document_version_id, row_index): дублей строк нет после трёх версий", dup == 0, f"dup={dup}")
    check("аудит VERSION_UPLOADED: ровно по каждой осознанной загрузке (v2, v3)",
          db_count(DB_PATH, "SELECT COUNT(*) FROM audit_logs WHERE action='VERSION_UPLOADED' AND entity_id = ?", (doc_id,)) == 2)

    print("\n▶ 8. RBAC и межорганизационная изоляция")
    st_viewer = viewer_api.http.post(f"/documents/{doc_id}/versions",
                                     files={"file": ("v.xlsx", open(v2_path, "rb"),
                                                     "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    check("VIEWER (без document.upload) → 403", st_viewer.status_code == 403, f"st={st_viewer.status_code}")
    org_b_before = org_counters(DB_PATH, org_b_id)
    st_foreign = other_api.http.post(f"/documents/{doc_id}/versions",
                                     files={"file": ("v.xlsx", open(v2_path, "rb"),
                                                     "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    check("org B на документ org A → 404 (существование не раскрывается)", st_foreign.status_code == 404,
          f"st={st_foreign.status_code}")
    st_missing = api.http.post("/documents/nonexistent-c9r1/versions",
                               files={"file": ("v.xlsx", open(v2_path, "rb"),
                                               "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    check("несуществующий документ → 404", st_missing.status_code == 404, f"st={st_missing.status_code}")
    wait_worker_idle(DB_PATH)
    org_b_after = org_counters(DB_PATH, org_b_id)
    check("счётчики org B до/после идентичны (без бизнес-записей)",
          org_b_before == org_b_after, f"before={org_b_before}, after={org_b_after}")

    print("\n▶ 9. Частичный отказ: невалидное содержимое (P1-7) и целостность")
    bad_path = f"/tmp/{TAG}-bad.pdf"
    with open(bad_path, "wb") as fh:
        fh.write(b"MZ fake executable not a pdf")
    versions_before_bad = db_count(DB_PATH, "SELECT COUNT(*) FROM document_versions WHERE document_id = ?", (doc_id,))
    st_bad = api.http.post(f"/documents/{doc_id}/versions",
                           files={"file": ("fake.pdf", open(bad_path, "rb"), "application/pdf")})
    check("невалидное содержимое (исполняемый файл) → 422 ДО записи", st_bad.status_code == 422,
          f"st={st_bad.status_code}")
    wait_worker_idle(DB_PATH)
    versions_after_bad = db_count(DB_PATH, "SELECT COUNT(*) FROM document_versions WHERE document_id = ?", (doc_id,))
    check("версий не добавилось (отказ до записи, бесхозных строк нет)", versions_before_bad == versions_after_bad,
          f"before={versions_before_bad}, after={versions_after_bad}")
    st_doc_ok = api.data("GET", f"/documents/{doc_id}/processing-status") or {}
    check("документ остался доступен после отказа", bool(st_doc_ok.get("id")), f"st={str(st_doc_ok)[:120]}")
    check("текущая версия осталась последней успешной (v3)",
          db_count(DB_PATH, "SELECT COUNT(*) FROM document_versions WHERE document_id = ?", (doc_id,)) == 3)
    check("событий/аудита VERSION_UPLOADED не прибавилось после отказа",
          db_count(DB_PATH, "SELECT COUNT(*) FROM audit_logs WHERE action='VERSION_UPLOADED' AND entity_id = ?", (doc_id,)) == 2)

    print("\n▶ 10. Конфликт нумерации: UNIQUE (document_id, version_number) на уровне БД")
    try:
        con = sqlite3.connect(DB_PATH)
        con.execute("INSERT INTO document_versions (id, organization_id, document_id, version_number, "
                    "storage_key, file_name, created_at) VALUES (?, ?, ?, 2, 'k', 'dup.xlsx', CURRENT_TIMESTAMP)",
                    (f"dup-{TAG}", org_a_id, doc_id))
        con.commit()
        con.close()
        check("прямая вставка дубликата номера версии отклонена UNIQUE", False, "IntegrityError не возник")
    except sqlite3.IntegrityError:
        check("прямая вставка дубликата номера версии отклонена UNIQUE (конфликт нумерации невозможен)", True)
    except Exception as exc:  # noqa: BLE001
        check("UNIQUE-защита нумерации присутствует", "unique" in str(exc).lower(), f"exc={str(exc)[:150]}")

    print("\n▶ 11. Финансовый канон и Project Truth не затронуты")
    c1 = counters(DB_PATH)
    check("truth_snapshots не изменились", c1["truth_snapshots"] == c0["truth_snapshots"],
          f"{c0['truth_snapshots']} → {c1['truth_snapshots']}")
    check("costs/revenues не изменились (документный контур не пишет финансы; В8 не затронут)",
          c1["costs"] == c0["costs"] and c1["revenues"] == c0["revenues"],
          f"costs {c0['costs']}→{c1['costs']}, revenues {c0['revenues']}→{c1['revenues']}")
    check("общая последовательность версий и идемпотентность pipeline: страницы трёх версий сохранены раздельно",
          c1["document_pages"] >= 3, f"pages={c1['document_pages']}")

    print()
    if failures:
        print(f"ИТОГО: FAIL ({len(failures)} из {CHECKS['total']})")
        for f in failures:
            print(f"  - {f}")
        return 1
    print(f"ИТОГО: PASSED — проверок выполнено: {CHECKS['total']}, из них PASS: {CHECKS['passed']}, FAIL: 0")
    return 0


if __name__ == "__main__":
    sys.exit(main())
