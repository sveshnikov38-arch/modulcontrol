#!/usr/bin/env python3
"""W14 BLOCK B — API-платформа (реестр W14: R-05-003, R-05-005, R-05-010,
R-05-021, R-05-028, R-05-041, R-05-045, R-05-046, R-05-052, R-05-053, R-05-064/065).

Фиксируется изолированный контракт (ТЗ ч.5 §5.3-5.5, 5.10, 5.21, 5.28, 5.41,
5.45-5.46, 5.52-5.53, 5.64):
  B1. Единый конверт: списочные эндпоинты отдают meta.page/page_size/total +
      meta.request_id (R-05-003).
  B2. Bulk-action (R-05-052, ТЗ 5.52): whitelist leads/rfqs/quotes/documents;
      per-item {succeeded, failed[{id,error_code,message}]}; статус-машина +
      edge-permission; батч > 50 → 202 {job_id, status: QUEUED} и результат в
      job.result (R-05-005).
  B3. Импорт (R-05-053, ТЗ 5.53): STAGING → preview (validation, без записи) →
      confirm dry_run=true (по умолчанию) → confirm dry_run=false ТОЛЬКО после
      валидации (422 NEEDS_VALIDATION без неё); W15-G (R-05-005, ТЗ 5.5):
      dry_run=false — долгая операция → 202+job_id, результат через поллинг
      GET /jobs/{id} и GET /imports/{id} (IMPORTED).
  B4. OpenAPI = backend (R-05-064): paths openapi.json == фактические APIRoute
      (оба направления; /.well-known исключены).
  B5. Контакты клиента: PATCH/DELETE (R-05-010) + аудит.
  B6. Точечные добивки: /analytics/finance (R-05-045), /projects/{id}/forecast
      таксономия FACT/CALCULATED/FORECAST/AI_ESTIMATE (R-05-046),
      /contracts/{id}/analyze → 202 (R-05-021), /equipment/{id}/suggest-alternatives
      → 202 (R-05-016), POST /jobs/{id}/cancel (R-05-028), ToolSpec.input_schema
      (R-05-041).

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/w14_block_b_api.py
"""
from __future__ import annotations

import os
import sqlite3
import sys
import time
import uuid
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR / "tests" / "smoke"))
sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(BACKEND_DIR / "tests"))

from smoke_common import Api, register_or_login  # noqa: E402

DB_PATH = os.environ.get("MC_DB_PATH", "")
BASE = os.environ.get("MC_SMOKE_BASE", "")
if not BASE or not DB_PATH:
    raise SystemExit("запуск только через tests/run_isolated.py")
os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{DB_PATH}"

TAG = "W14B"
failures: list[str] = []
CHECKS = {"n": 0}


def check(name: str, passed: bool, detail: str = "") -> bool:
    CHECKS["n"] += 1
    print(f"  [{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def db_rows(sql: str, args: tuple = ()) -> list[tuple]:
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def wait_for(fn, timeout: float = 60.0, interval: float = 1.0):
    import time

    deadline = time.monotonic() + timeout
    last = fn()
    while not last and time.monotonic() < deadline:
        time.sleep(interval)
        last = fn()
    return last


def smoke_user_ids() -> tuple[str, str]:
    rows = db_rows(
        "SELECT om.organization_id, u.id FROM organization_members om "
        "JOIN users u ON u.id = om.user_id WHERE u.email = 'smoke@modulcontrol.ru'")
    if not rows:
        raise SystemExit("SMOKE-организация не найдена в изолированной БД")
    return rows[0][0], rows[0][1]


# ----------------------------------------------------------------- B1

def b1_envelope_lists(api: Api) -> None:
    print("\n▶ B1. Единый конверт: списочный meta.page/page_size/total (ТЗ 5.3, R-05-003)")
    st, body = api.try_req("GET", "/issues?page=1&page_size=2")
    data, meta = body.get("data"), body.get("meta") or {}
    check("B1.1 GET /issues?...&page_size=2 → 200, конверт {data, meta}",
          st == 200 and isinstance(data, list) and isinstance(meta, dict), f"st={st}")
    check("B1.2 meta.page=1, meta.page_size=2, meta.total — числа (paginated)",
          meta.get("page") == 1 and meta.get("page_size") == 2
          and isinstance(meta.get("total"), int), f"meta={meta}")
    check("B1.3 meta.request_id присутствует в теле (R-05-003, W14-4)",
          bool(meta.get("request_id")), f"meta={meta}")

    # клиент + 2 контакта → списочный contacts
    st, body = api.try_req("POST", "/clients", {"name": f"W14B client {TAG}"})
    client_id = (body.get("data") or {}).get("id")
    check("B1.4 POST /clients → 200 (generic CRUD)", st == 200 and client_id, f"st={st}")
    for i in (1, 2):
        api.try_req("POST", f"/clients/{client_id}/contacts",
                    {"name": f"Контакт {i}", "email": f"c{i}@w14b.test"})
    st, body = api.try_req("GET", f"/clients/{client_id}/contacts?page=1&page_size=1")
    meta = body.get("meta") or {}
    check("B1.5 GET /clients/{id}/contacts — paginated: page_size=1, total=2",
          st == 200 and len(body.get("data") or []) == 1
          and meta.get("page_size") == 1 and meta.get("total") == 2, f"st={st} meta={meta}")
    check("B1.6 ошибка — единый формат {error:{code,message,request_id}}",
          _error_shape_ok(api), "см. _error_shape_ok")
    return client_id


def _error_shape_ok(api: Api) -> bool:
    st, body = api.try_req("GET", f"/clients/{uuid.uuid4()}/contacts")
    err = body.get("error") or {}
    return st == 404 and {"code", "message", "request_id"} <= set(err)


# ----------------------------------------------------------------- B2

def b2_bulk(api: Api) -> None:
    print("\n▶ B2. Bulk-action: whitelist + per-item честность + >50 через job (ТЗ 5.52, R-05-052/005)")
    org_id, user_id = smoke_user_ids()

    st, body = api.try_req("POST", "/leads", {"name": f"W14B lead 1 {TAG}"})
    lead1 = (body.get("data") or {}).get("id")
    st, body = api.try_req("POST", "/leads", {"name": f"W14B lead 2 {TAG}"})
    lead2 = (body.get("data") or {}).get("id")
    check("B2.1 два лида созданы (POST /leads)", bool(lead1 and lead2), f"{lead1} {lead2}")

    st, body = api.try_req("POST", "/leads/bulk-action",
                           {"ids": [lead1, lead2], "action": "assign",
                            "params": {"user_id": user_id}})
    d = body.get("data") or {}
    check("B2.2 bulk assign → 200 {total, succeeded, failed}",
          st == 200 and d.get("total") == 2 and d.get("succeeded") == [lead1, lead2]
          and d.get("failed") == [], f"st={st} {str(body)[:160]}")
    owners = db_rows("SELECT id, owner_user_id FROM leads WHERE id IN (?, ?)", (lead1, lead2))
    check("B2.3 в БД owner_user_id проставлен обоим",
          all(r[1] == user_id for r in owners), f"rows={owners}")

    st, body = api.try_req("POST", "/leads/bulk-action",
                           {"ids": [lead1, lead2], "action": "change_status",
                            "params": {"status": "QUALIFICATION"}})
    d = body.get("data") or {}
    check("B2.4 bulk change_status NEW→QUALIFICATION (машина LEAD) → succeeded",
          st == 200 and d.get("succeeded") == [lead1, lead2], f"st={st} {str(body)[:160]}")
    st, body = api.try_req("POST", "/leads/bulk-action",
                           {"ids": [lead1], "action": "change_status",
                            "params": {"status": "WON"}})
    d = body.get("data") or {}
    check("B2.5 нелегальный переход NEW→WON — честный failed ILLEGAL_TRANSITION (не 500, не падение)",
          st == 200 and d.get("succeeded") == [] and d.get("failed")
          and d["failed"][0]["error_code"] == "ILLEGAL_TRANSITION", f"st={st} {str(body)[:200]}")

    st, body = api.try_req("POST", "/rfqs/bulk-action",
                           {"ids": [str(uuid.uuid4()), lead1], "action": "change_status",
                            "params": {"status": "QUALIFICATION"}})
    d = body.get("data") or {}
    check("B2.6 rfq bulk: чужой/несуществующий id → failed NOT_FOUND, живой — пропущен точно",
          st == 200 and d.get("failed") and d["failed"][0]["error_code"] == "NOT_FOUND",
          f"st={st} {str(body)[:200]}")

    st, body = api.try_req("POST", "/quotes/bulk-action",
                           {"ids": [str(uuid.uuid4())], "action": "change_status",
                            "params": {"status": "APPROVED"}})
    check("B2.7 quote bulk → APPROVED отклонён (422: объезд ворот approve запрещён)",
          st == 422, f"st={st}")

    st, body = api.try_req("POST", "/nope/bulk-action",
                           {"ids": [lead1], "action": "assign", "params": {}})
    check("B2.8 неизвестный ресурс → 404 (whitelist, не метапрограммный bulk)",
          st == 404, f"st={st}")

    # documents bulk reprocess: загрузка мини-документа + bulk reprocess
    st, body = _upload_doc(api)
    doc_id = (body.get("data") or {}).get("id") if st in (200, 201) else None
    if doc_id:
        st, body = api.try_req("POST", "/documents/bulk-action",
                               {"ids": [doc_id, str(uuid.uuid4())], "action": "reprocess",
                                "params": {}})
        d = body.get("data") or {}
        check("B2.9 documents bulk reprocess: живой id — succeeded, чужой — NOT_FOUND",
              st == 200 and d.get("succeeded") == [doc_id] and len(d.get("failed") or []) == 1,
              f"st={st} {str(body)[:200]}")
        jobs_n = db_rows("SELECT COUNT(*) FROM jobs WHERE job_type='DOCUMENT_PROCESSING' "
                         "AND payload LIKE ?", (f'%{doc_id}%',))[0][0]
        check("B2.10 bulk reprocess ставит DOCUMENT_PROCESSING job (тот же механизм, что одиночный)",
              jobs_n >= 1, f"jobs={jobs_n}")
    else:
        check("B2.9 documents bulk reprocess (upload недоступен — зафиксировать)", False,
              f"upload st={st}")

    # большой батч → 202 + job
    big_ids = [str(uuid.uuid4()) for _ in range(60)]
    st, body = api.try_req("POST", "/leads/bulk-action",
                           {"ids": big_ids, "action": "change_status",
                            "params": {"status": "QUALIFICATION"}})
    d = body.get("data") or {}
    check("B2.11 батч 60 (> 50) → 202 {job_id, status: QUEUED} (ТЗ 5.52, R-05-005)",
          st == 202 and d.get("job_id") and d.get("status") == "QUEUED", f"st={st} {str(body)[:160]}")
    job_id = d.get("job_id")
    if job_id:
        result = wait_for(lambda: _job_result(api, job_id), timeout=60)
        failed_n = len((result or {}).get("failed") or [])
        check("B2.12 фоновый bulk выполнен воркером: 60×NOT_FOUND в job.result",
              (result or {}).get("total") == 60 and failed_n == 60
              and (result or {}).get("mode") == "BACKGROUND_JOB",
              f"result={str(result)[:200]}")


def _job_result(api: Api, job_id: str) -> dict | None:
    st, body = api.try_req("GET", f"/jobs/{job_id}")
    d = body.get("data") or {}
    return d.get("result") if st == 200 and d.get("status") == "COMPLETED" else None


def _upload_doc(api: Api):
    import io

    content = b"W14B bulk reprocess fixture: " + b"x" * 64
    try:
        resp = api.http.post("/documents/upload",
                             files={"file": ("w14b-bulk.txt", io.BytesIO(content), "text/plain")},
                             data={"document_type": "OTHER"})
        try:
            body = resp.json()
        except Exception:
            body = {}
        return resp.status_code, body
    except Exception as exc:  # noqa: BLE001
        print(f"    [WARN] upload: {exc}")
        return 0, {}


# ----------------------------------------------------------------- B3

def b3_imports(api: Api) -> None:
    print("\n▶ B3. Импорт: staging → preview(validation) → confirm(dry-run) → confirm (ТЗ 5.53, R-05-053)")
    csv_content = (
        "Наименование;Артикул;Кол-во;Цена\n"
        "W14B Насос Груша;ART-W14B-1;2;1000,50\n"
        ";ART-W14B-BAD;1;10\n"          # ошибка: нет наименования
        "W14B Фильтр Овраг;ART-W14B-2;5;250\n").encode("utf-8")

    st, body = _upload_import(api, csv_content)
    d = body.get("data") or {}
    import_id = d.get("id")
    check("B3.1 POST /imports (CSV) → STAGING + suggested_mapping автораспознал поля",
          st == 200 and import_id and d.get("status") == "STAGING"
          and (d.get("suggested_mapping") or {}).get("name"), f"st={st} {str(body)[:200]}")

    st, body = api.try_req("GET", f"/imports/{import_id}/preview")
    d = body.get("data") or {}
    check("B3.2 GET /imports/{id}/preview → валидация БЕЗ записи: valid=2, errors>=1, статус VALIDATED",
          st == 200 and d.get("status") == "VALIDATED" and (d.get("stats") or {}).get("valid") == 2
          and (d.get("stats") or {}).get("errors", 0) >= 1, f"st={st} {str(body)[:220]}")

    st, body = api.try_req("POST", f"/imports/{import_id}/confirm", {"mapping": {}})
    d = body.get("data") or {}
    check("B3.3 confirm (dry_run=true по умолчанию) → отчёт, записи НЕТ",
          st == 200 and d.get("dry_run") is True and (d.get("stats") or {}).get("valid") == 2,
          f"st={st} {str(body)[:200]}")
    eq_n = db_rows("SELECT COUNT(*) FROM equipment WHERE name LIKE 'W14B %'")[0][0]
    check("B3.4 после dry-run в каталоге оборудования W14B нет (staging честный)", eq_n == 0, f"n={eq_n}")

    st, body = api.try_req("POST", f"/imports/{import_id}/confirm",
                           {"mapping": {"name": "Наименование", "article": "Артикул",
                                        "quantity": "Кол-во", "price": "Цена"},
                            "dry_run": False})
    d = body.get("data") or {}
    # W15-G (R-05-005, ТЗ 5.5): реальная запись импорта — долгая операция →
    # 202 Accepted {job_id, status: QUEUED}; результат — поллинг GET /jobs/{id},
    # финальный статус/статистика — GET /imports/{id} (IMPORTED + stats).
    job_id = d.get("job_id")
    check("B3.5 confirm dry_run=false после валидации → 202 {job_id, QUEUED} (R-05-005, W15-G)",
          st == 202 and bool(job_id) and d.get("status") == "QUEUED",
          f"st={st} {str(body)[:200]}")
    final = None
    for _ in range(60):
        time.sleep(0.5)
        stj, jb = api.try_req("GET", f"/jobs/{job_id}")
        if stj == 200 and (jb.get("data") or {}).get("status") in ("COMPLETED", "FAILED"):
            final = jb.get("data")
            break
    check("B3.5b job IMPORT_CONFIRM завершён воркером (COMPLETED)",
          bool(final) and final.get("status") == "COMPLETED", str(final)[:160])
    st, body = api.try_req("GET", f"/imports/{import_id}")
    d = body.get("data") or {}
    check("B3.5c после воркера → IMPORTED, valid=2",
          st == 200 and d.get("status") == "IMPORTED" and (d.get("stats") or {}).get("valid") == 2,
          f"st={st} {str(body)[:200]}")
    audit_n = db_rows("SELECT COUNT(*) FROM audit_logs WHERE entity_type='import' "
                      "AND entity_id=? AND action='IMPORT'", (import_id,))[0][0]
    check("B3.6 реальный импорт аудируется (audit_logs action=IMPORT воркером)", audit_n == 1, f"n={audit_n}")

    # второй импорт: confirm dry_run=false БЕЗ валидации → 422 NEEDS_VALIDATION
    st, body = _upload_import(api, csv_content)
    import_id2 = (body.get("data") or {}).get("id")
    st, body = api.try_req("POST", f"/imports/{import_id2}/confirm", {"mapping": {}, "dry_run": False})
    err = body.get("error") or {}
    check("B3.7 confirm dry_run=false из STAGING (без валидации) → 422 NEEDS_VALIDATION (ТЗ 5.53)",
          st == 422 and err.get("code") == "VALIDATION_ERROR"
          and (err.get("details") or {}).get("code") == "NEEDS_VALIDATION",
          f"st={st} {str(body)[:200]}")


def _upload_import(api: Api, content: bytes):
    import io

    try:
        resp = api.http.post("/imports",
                             files={"file": ("w14b-import.csv", io.BytesIO(content), "text/csv")},
                             data={"import_type": "EQUIPMENT"})
        try:
            body = resp.json()
        except Exception:
            body = {}
        return resp.status_code, body
    except Exception as exc:  # noqa: BLE001
        print(f"    [WARN] import upload: {exc}")
        return 0, {}


# ----------------------------------------------------------------- B4

def b4_openapi_contract(api: Api) -> None:
    print("\n▶ B4. OpenAPI = backend (ТЗ 5.64, R-05-064)")
    import httpx

    from fastapi.routing import APIRoute

    from app.main import app

    # MC_SMOKE_BASE изолированного контура включает /api/v1 — openapi живёт на
    # корне приложения (main.py: openapi_url="/api/openapi.json")
    root = BASE[:-len("/api/v1")] if BASE.endswith("/api/v1") else BASE
    resp = httpx.get(f"{root}/api/openapi.json", timeout=30)
    spec = resp.json()
    openapi_paths = set(spec.get("paths") or {})
    # нормализация: FastAPI path-конвертер {key:path} в openapi сериализуется как {key}
    normalize = lambda p: p.replace(":path}", "}")  # noqa: E731
    app_paths = {normalize(r.path) for r in app.routes
                 if isinstance(r, APIRoute) and not r.path.startswith("/.well-known")}
    extra_in_code = sorted(app_paths - openapi_paths)
    extra_in_spec = sorted(p for p in (openapi_paths - app_paths) if not p.startswith("/.well-known"))
    check("B4.1 все маршруты кода присутствуют в openapi.json (без /.well-known)",
          not extra_in_code, f"лишние в коде: {extra_in_code[:10]}")
    check("B4.2 все пути openapi.json существуют в коде (нет мёртвой спеки)",
          not extra_in_spec, f"лишние в спеке: {extra_in_spec[:10]}")
    check("B4.3 спека не пустая (324+ путей, components есть)",
          len(openapi_paths) >= 300 and bool(spec.get("components")), f"paths={len(openapi_paths)}")


# ----------------------------------------------------------------- B5

def b5_contacts_crud(api: Api, client_id: str | None) -> None:
    print("\n▶ B5. Контакты клиента: PATCH/DELETE (ТЗ 5.10, R-05-010)")
    if not client_id:
        check("B5.0 клиент из B1 доступен", False, "client_id=None")
        return
    st, body = api.try_req("POST", f"/clients/{client_id}/contacts",
                           {"name": "Иван Тестов", "position": "Инженер", "email": "ivan@w14b.test"})
    contact_id = (body.get("data") or {}).get("id")
    check("B5.1 POST /clients/{id}/contacts → 200", st == 200 and contact_id, f"st={st}")

    st, body = api.try_req("PATCH", f"/clients/{client_id}/contacts/{contact_id}",
                           {"position": "Директор", "phone": "+7 900 000-00-00"})
    d = body.get("data") or {}
    check("B5.2 PATCH контакта → 200, поля изменены (R-05-010: ранее только создание)",
          st == 200 and d.get("position") == "Директор" and d.get("phone"), f"st={st} {str(body)[:160]}")
    audit_n = db_rows("SELECT COUNT(*) FROM audit_logs WHERE entity_type='client_contact' "
                      "AND entity_id=? AND action='UPDATE'", (contact_id,))[0][0]
    check("B5.3 PATCH аудируется", audit_n == 1, f"n={audit_n}")

    st, body = api.try_req("DELETE", f"/clients/{client_id}/contacts/{contact_id}")
    check("B5.4 DELETE контакта → 200 deleted=true", st == 200 and (body.get("data") or {}).get("deleted"),
          f"st={st} {str(body)[:120]}")
    st, body = api.try_req("GET", f"/clients/{client_id}/contacts?page=1&page_size=50")
    check("B5.5 удалённого контакта нет в списке",
          st == 200 and not any(c.get("id") == contact_id for c in body.get("data") or []), f"st={st}")
    st, body = api.try_req("PATCH", f"/clients/{client_id}/contacts/{uuid.uuid4()}", {"position": "X"})
    check("B5.6 чужой/несуществующий контакт → 404 (org-scope, ТЗ 13.50)", st == 404, f"st={st}")


# ----------------------------------------------------------------- B6

def b6_api_platform(api: Api) -> None:
    print("\n▶ B6. Точечные добивки: finance/forecast/202-job/cancel/tools-schema")

    st, body = api.try_req("GET", "/analytics/finance")
    d = body.get("data") or {}
    check("B6.1 GET /analytics/finance → 200, агрегат + methodology (R-05-045)",
          st == 200 and "costs_by_category" in d and "methodology" in d
          and "recognized_revenue" in d, f"st={st} {str(body)[:160]}")

    st, body = api.try_req("POST", "/projects", {"name": f"W14B project {TAG}"})
    project_id = (body.get("data") or {}).get("id")
    st, body = api.try_req("GET", f"/projects/{project_id}/forecast")
    d = body.get("data") or {}
    check("B6.2 GET /projects/{id}/forecast: таксономия FACT/CALCULATED/FORECAST (+ai_estimate)",
          st == 200 and (d.get("fact") or {}).get("kind") == "FACT"
          and (d.get("calculated") or {}).get("kind") == "CALCULATED"
          and d.get("kind") == "FORECAST" and "ai_estimate" in d and "forecast_confidence" in d,
          f"st={st} keys={sorted(d)[:12]}")
    check("B6.3 прогноз не выдаётся за факт: FORECAST помечен is-полями (ТЗ 5.46)",
          d.get("kind") == "FORECAST" and (d.get("ai_estimate") is None
                                           or (d.get("ai_estimate") or {}).get("is_forecast") is True),
          f"kind={d.get('kind')}")

    st, body = api.try_req("POST", "/contracts", {"name": f"W14B contract {TAG}"})
    contract_id = (body.get("data") or {}).get("id")
    st, body = api.try_req("POST", f"/contracts/{contract_id}/analyze", {})
    d = body.get("data") or {}
    check("B6.4 POST /contracts/{id}/analyze → 202 {job_id, status: QUEUED} (R-05-021/005)",
          st == 202 and d.get("job_id") and d.get("status") == "QUEUED", f"st={st} {str(body)[:160]}")

    st, body = api.try_req("POST", "/equipment", {"name": f"W14B насос {TAG}", "part_number": f"PN-{TAG}"})
    eq_id = (body.get("data") or {}).get("id")
    st, body = api.try_req("POST", f"/equipment/{eq_id}/suggest-alternatives", {})
    d = body.get("data") or {}
    check("B6.5 POST /equipment/{id}/suggest-alternatives → 202 job SUBSTITUTION_ANALYST (R-05-016)",
          st == 202 and d.get("job_id"), f"st={st} {str(body)[:160]}")
    ai_task = wait_for(lambda: db_rows(
        "SELECT status FROM ai_tasks WHERE agent_code='SUBSTITUTION_ANALYST' AND entity_id=?",
        (eq_id,)) or None, timeout=40)
    check("B6.6 SUBSTITUTION_ANALYST задача создана и обработана воркером (COMPLETED)",
          bool(ai_task) and ai_task[0][0] == "COMPLETED", f"status={ai_task}")

    # user-level cancel своей задачи: ставим живую QUEUED-job напрямую (fixture)
    org_id, user_id = smoke_user_ids()
    job_id = f"job-w14b-{uuid.uuid4().hex[:12]}"
    con = sqlite3.connect(DB_PATH)
    try:
        con.execute(
            "INSERT INTO jobs (id, organization_id, job_type, payload, status, queue, priority, "
            "progress, attempts, max_attempts, created_by, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,datetime('now'))",
            (job_id, org_id, "TEST_W14B_CANCEL", "{}", "QUEUED", "low", 50, 0, 0, 3, user_id))
        con.commit()
    finally:
        con.close()
    st, body = api.try_req("POST", f"/jobs/{job_id}/cancel", {"reason": f"W14B отмена {TAG}"})
    d = body.get("data") or {}
    check("B6.7 POST /jobs/{id}/cancel своей QUEUED-задачи → 200 CANCELLED (R-05-028)",
          st == 200 and d.get("status") == "CANCELLED", f"st={st} {str(body)[:160]}")
    st, body = api.try_req("POST", f"/jobs/{job_id}/cancel", {"reason": "повтор"})
    check("B6.8 повторный cancel → 409 JOB_NOT_DEAD", st == 409, f"st={st}")
    st, body = api.try_req("POST", f"/jobs/{job_id}/cancel", {"reason": ""})
    check("B6.9 cancel без причины → 422 (осознанность, ТЗ 10.36)", st == 422, f"st={st}")

    from app.ai.tools import TOOLS

    missing = [n for n, s in TOOLS.items() if not s.input_schema]
    check("B6.10 все ToolSpec имеют input_schema (JSON Schema, ТЗ 5.41)",
          bool(TOOLS) and not missing, f"missing={missing}")


def main() -> int:
    api = Api(register_or_login(Api()))
    client_id = b1_envelope_lists(api)
    b2_bulk(api)
    b3_imports(api)
    b4_openapi_contract(api)
    b5_contacts_crud(api, client_id)
    b6_api_platform(api)
    print()
    if failures:
        print(f"W14 BLOCK B: {len(failures)} FAIL из {CHECKS['n']}")
        for f in failures:
            print("  -", f)
        return 1
    print(f"W14 BLOCK B: ALL PASS ({CHECKS['n']} проверок)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
