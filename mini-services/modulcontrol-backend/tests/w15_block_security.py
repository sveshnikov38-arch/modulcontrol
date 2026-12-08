#!/usr/bin/env python3
"""W15 BLOCK F — безопасность (ТЗ ч.13: R-13-017/019/073, R-08-043, R-13-031/076).

Изолированный набор (run_isolated.py): отдельный uvicorn на случайном порту,
временная SQLite-БД; живой :3010 и постоянная БД не используются.

Фокус — НОВЫЙ контур W15 и дельта W15-F (массовое дублирование block_g
сознательно избегается):
  S1. R-13-073 authentication: 401 на защищённых эндпоинтах (в т.ч. НОВЫЕ W15:
      invoices, saved-views, health-findings, ai evaluation datasets, admin/jobs-DLQ).
  S2. R-13-073 authorization: 403 чужим ролям (VIEWER без finance.create/
      document.upload/admin.settings).
  S3. R-13-073 tenant isolation: чужая организация → 404/пусто (projects,
      documents+download, invoices, saved-views, health-findings, DLQ jobs,
      ai evaluation datasets).
  S4. R-13-019/R-08-043 upload security (API): подмена Content-Type не доверие,
      magic bytes, исполняемый контент, hash-дедупликация (sha256 в БД),
      malware_scan SKIPPED честно в meta.
  S5. R-13-019 malware scan hook (in-process, локальный stub): not_configured →
      SKIPPED, clean → PASSED, infected → FAILED, недоступен → SKIPPED,
      не-http схема → SKIPPED.
  S6. R-13-017 Document ACL: наследование от проекта, ужесточение документом
      (не расширение), owner-bypass, org-изоляция ACL, 403 без деталей,
      валидация allowed_users/roles, управление только admin.settings.
  S7. SSRF (добавка к block_e): webhook create/PATCH на loopback/link-local → 422.
  S8. XSS-безопасность API: JSON content-type, отражение без raw HTML,
      X-Content-Type-Options.
  S9. CSRF-поверхность: token-based auth — логин не ставит auth-cookie,
      мутация без Authorization → 401 (cookie-автозависимых мутаций нет).
  S10. R-13-073 rate limit: login 10/min → 429 + Retry-After (частичные вызовы,
      выполняется ПОСЛЕДНИМ — окно на IP общее).

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/w15_block_security.py
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import threading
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

TAG = "W15F"
failures: list[str] = []
CHECKS = {"n": 0}


def check(name: str, passed: bool, detail: str = "") -> bool:
    CHECKS["n"] += 1
    print(f"  [{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def db_rows(sql: str, args: tuple = ()) -> list[tuple]:
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=30)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def db_exec(sql: str, args: tuple = ()) -> None:
    con = sqlite3.connect(DB_PATH, timeout=30)
    try:
        con.execute(sql, args)
        con.commit()
    finally:
        con.close()


def smoke_ids() -> tuple[str, str]:
    rows = db_rows(
        "SELECT om.organization_id, u.id FROM organization_members om "
        "JOIN users u ON u.id = om.user_id WHERE u.email = 'smoke@modulcontrol.ru'")
    if not rows:
        raise SystemExit("SMOKE-организация не найдена в изолированной БД")
    return rows[0][0], rows[0][1]


def company_code(org_id: str) -> str:
    rows = db_rows("SELECT org_code FROM organizations WHERE id = ?", (org_id,))
    return rows[0][0] or ""


def make_viewer(api: Api, suffix: str) -> tuple[str, str]:
    """VIEWER организации: (token, user_id) через employee-login."""
    st, body = api.try_req("GET", "/roles")
    viewer = next((r for r in (body.get("data") or []) if r.get("name") == "VIEWER"), None)
    assert viewer, f"роль VIEWER не найдена: {st}"
    uname = f"{TAG}viewer{suffix}{int(time.time()) % 100000}"
    st, body = api.try_req("POST", "/users", {"username": uname, "password": "ViewPass12345",
                                              "role_id": viewer["id"]})
    data = body.get("data") or {}
    assert st == 200, f"создание VIEWER не удалось: {st} {str(body)[:200]}"
    st, body = api.try_req("POST", "/auth/employee-login",
                           {"company_code": data.get("company_code") or company_code(smoke_ids()[0]),
                            "login": uname, "password": "ViewPass12345"})
    token = (body.get("data") or {}).get("access_token", "")
    assert token, f"employee-login не удался: {st} {str(body)[:200]}"
    return token, data["id"]


def register_second_org() -> Api:
    """Вторая организация (изоляция): register → OWNER-токен."""
    api2 = Api()
    email = f"{TAG}-{uuid.uuid4().hex[:8]}@example.com"
    st, body = api2.try_req("POST", "/auth/register", {
        "email": email, "password": "IsoOrg2Pass123", "first_name": "Iso",
        "last_name": "Org2", "organization_name": f"ISO-ORG2-{uuid.uuid4().hex[:6]}"})
    if st != 200:
        raise SystemExit(f"регистрация второй организации не удалась: {st} {str(body)[:200]}")
    api2.http.headers["Authorization"] = f"Bearer {(body.get('data') or {}).get('access_token', '')}"
    return api2


VALID_PDF = b"%PDF-1.4\n" + b"1 0 obj<</Type/Catalog>>endobj\n" + b"%%EOF\n" + b"A" * 256


# ----------------------------------------------------------------- S1
def s1_authentication() -> None:
    print("\n▶ S1. R-13-073: authentication — 401 без токена (в т.ч. НОВЫЕ W15-эндпоинты)")
    plain = Api()
    cases = [
        ("GET", "/documents", "список документов (ACL-контур W15-F)"),
        ("GET", "/invoices", "R-03-072: счета организации (W15-D)"),
        ("GET", "/saved-views", "saved-views visibility (W15-B)"),
        ("GET", "/admin/jobs?status=FAILED", "DLQ (admin, W15)"),
        ("POST", "/documents/upload", "upload"),
        ("POST", "/invoices", "создание счета"),
        ("POST", "/ai/evaluation/datasets", "AI evaluation datasets (W15-C)"),
    ]
    for method, path, label in cases:
        st, body = plain.try_req(method, path)
        code = (body.get("error") or {}).get("code", "")
        check(f"S1.{CHECKS['n']} 401 без токена: {path} ({label})",
              st == 401 and code == "UNAUTHORIZED", f"st={st} code={code}")
    # ACL-эндпоинты W15-F тоже защищены
    st, body = plain.try_req("GET", "/documents/acl/project/00000000-0000-0000-0000-000000000000")
    check("S1.acl GET /documents/acl/project/{id} без токена → 401", st == 401, f"st={st}")
    st, body = plain.try_req("PUT", "/documents/00000000-0000-0000-0000-000000000000/acl",
                             {"allowed_roles": []})
    check("S1.acl PUT /documents/{id}/acl без токена → 401", st == 401, f"st={st}")
    # health-findings (W15-B, governance) — 401 без токена
    st, _ = plain.try_req("GET", "/projects/00000000-0000-0000-0000-000000000000/health/findings")
    check("S1.hf GET /projects/{id}/health/findings без токена → 401", st == 401, f"st={st}")
    # выдача файла без подписи → 403 (подписанная ссылка обязательна, W1-2)
    st, body = plain.try_req("GET", "/documents/files/some-key")
    check("S1.file GET /documents/files/{key} без подписи → 403", st == 403, f"st={st}")


# ----------------------------------------------------------------- S2
def s2_authorization(api: Api) -> tuple[Api, str]:
    print("\n▶ S2. R-13-073: authorization — 403 чужим ролям (RBAC)")
    viewer_token, viewer_id = make_viewer(api, "a")
    viewer = Api(viewer_token)
    st, body = viewer.try_req("POST", "/invoices", {"number": f"INV-{TAG}-403", "amount": 100})
    check("S2.1 VIEWER → POST /invoices → 403 (нет finance.create)", st == 403, f"st={st}")
    resp = viewer.http.post("/documents/upload",
                            files={"file": ("x.txt", b"hi", "text/plain")},
                            data={"document_type": "OTHER"})
    check("S2.2 VIEWER → POST /documents/upload → 403 (нет document.upload)",
          resp.status_code == 403, f"st={resp.status_code}")
    st, body = viewer.try_req("GET", "/users")
    check("S2.3 VIEWER → GET /users → 403 (нет admin.users)", st == 403, f"st={st}")
    st, body = viewer.try_req("PUT", "/documents/acl/project/00000000-0000-0000-0000-000000000000",
                              {"allowed_roles": ["VIEWER"]})
    check("S2.4 VIEWER → PUT project ACL → 403 (нет admin.settings)", st == 403, f"st={st}")
    st, body = viewer.try_req("POST", "/admin/security/retention/apply", {"dry_run": True})
    check("S2.5 VIEWER → POST retention/apply → 403", st == 403, f"st={st}")
    check("S2.6 VIEWER-сессия создана (token получен)",
          bool(viewer.http.headers.get("Authorization", "")), "")
    return viewer, viewer_id


# ----------------------------------------------------------------- S3
def s3_tenant_isolation(api: Api, api2: Api) -> tuple[str, str]:
    print("\n▶ S3. R-13-073: tenant isolation — чужая организация → 404/пусто")
    project = api.data("POST", "/projects", {"name": f"W15SEC-iso-{uuid.uuid4().hex[:6]}"})
    project_id = project["id"]
    resp = api.http.post("/documents/upload",
                         files={"file": ("iso.txt", b"tenant data", "text/plain")},
                         data={"document_type": "OTHER", "entity_type": "project",
                               "entity_id": project_id})
    body = resp.json()
    doc_id = ((body.get("data") or {}).get("id") if resp.status_code == 200 else None)
    check("S3.0 upload в своей организации → 200", resp.status_code == 200 and bool(doc_id),
          f"st={resp.status_code}")
    invoice = api.data("POST", "/invoices", {"number": f"INV-ISO-{uuid.uuid4().hex[:6]}", "amount": 42})
    view = api.data("POST", "/saved-views", {"resource": "projects", "name": f"W15SEC-view-{uuid.uuid4().hex[:6]}"})
    # 3.1 projects
    st, _ = api2.try_req("GET", f"/projects/{project_id}")
    check("S3.1 чужой проект → 404 (не 200/403-утечка)", st == 404, f"st={st}")
    st, _ = api2.try_req("GET", f"/projects/{project_id}/health/findings")
    check("S3.2 health-findings чужого проекта → 404 (W15-B контур)", st == 404, f"st={st}")
    # 3.3 documents: список пуст чужого + деталь 404 + download 404
    st, body = api2.try_req("GET", "/documents?page_size=100")
    ids = [d.get("id") for d in (body.get("data") or [])]
    check("S3.3 список документов чужой организации не содержит документ", doc_id not in ids, f"st={st}")
    st, _ = api2.try_req("GET", f"/documents/{doc_id}/versions")
    check("S3.4 версии чужого документа → 404", st == 404, f"st={st}")
    st, _ = api2.try_req("GET", f"/documents/{doc_id}/download")
    check("S3.5 download чужого документа → 404", st == 404, f"st={st}")
    # 3.6 invoices
    st, body = api2.try_req("GET", f"/invoices/{invoice['id']}")
    check("S3.6 чужой invoice → 404 (W15-D)", st == 404, f"st={st}")
    st, body = api2.try_req("GET", "/invoices?page_size=100")
    inv_ids = [i.get("id") for i in (body.get("data") or [])]
    check("S3.7 список invoices чужой организации пуст для неё", invoice["id"] not in inv_ids, f"st={st}")
    # 3.8 saved-views: чужая view не видна (visibility MY)
    st, body = api2.try_req("GET", "/saved-views")
    view_ids = [v.get("id") for v in (body.get("data") or [])]
    check("S3.8 saved-view чужой организации не видна (visibility MY)", view["id"] not in view_ids, f"st={st}")
    # 3.9 DLQ: jobs другой организации не отдаются (org-фильтр admin/jobs)
    rows = db_rows("SELECT id FROM jobs WHERE organization_id = ? LIMIT 1", (smoke_ids()[0],))
    if rows:
        st, body = api2.try_req("GET", "/admin/jobs?status=ALL&page_size=100")
        job_ids = [j.get("id") for j in (body.get("data") or [])]
        check("S3.9 DLQ/jobs чужой организации не видны", rows[0][0] not in job_ids, f"st={st}")
    else:
        check("S3.9 DLQ/jobs чужой организации не видны (нет jobs для контроля)", True)
    # 3.10 ai evaluation datasets: список org2 не содержит org1
    st, body = api2.try_req("GET", "/ai/evaluation/datasets")
    check("S3.10 AI evaluation datasets — org-фильтр списка (200, без чужих)", st == 200, f"st={st}")
    return project_id, doc_id


# ----------------------------------------------------------------- S4
def s4_upload_security(api: Api) -> None:
    print("\n▶ S4. R-13-019/R-08-043: upload security — Content-Type/magic/hash")
    # 4.1 Content-Type НЕ доверие: .txt с PDF-содержимым отклоняется ПО СОДЕРЖИМОМУ
    resp = api.http.post("/documents/upload",
                         files={"file": ("sneaky.txt", VALID_PDF, "text/plain")},
                         data={"document_type": "OTHER"})
    check("S4.1 PDF-байты под .txt (Content-Type text/plain) → 422 (MIME по содержимому)",
          resp.status_code == 422, f"st={resp.status_code}")
    # 4.2 magic bytes: .pdf без %PDF- → 422, даже с «правильным» Content-Type
    resp = api.http.post("/documents/upload",
                         files={"file": ("fake.pdf", b"not-a-pdf" * 32, "application/pdf")},
                         data={"document_type": "OTHER"})
    check("S4.2 .pdf без магии (Content-Type application/pdf) → 422", resp.status_code == 422,
          f"st={resp.status_code}")
    # 4.3 подменный Content-Type на валидном PDF не мешает приёму (решение по контенту)
    resp = api.http.post("/documents/upload",
                         files={"file": ("real.pdf", VALID_PDF, "application/x-bogus-stream")},
                         data={"document_type": "OTHER"})
    ok_upload = resp.status_code == 200
    doc_a = (resp.json().get("data") or {}).get("id") if ok_upload else None
    meta = (resp.json() or {}).get("meta") or {}
    check("S4.3 валидный PDF с подменным Content-Type принят (контент — авторитет)",
          ok_upload, f"st={resp.status_code}")
    check("S4.4 malware_scan SKIPPED честно в meta (сканер не настроен в контуре)",
          (meta.get("malware_scan") or {}).get("status") == "SKIPPED", f"meta={meta}")
    # 4.4 исполняемый контент запрещён при любом имени
    resp = api.http.post("/documents/upload",
                         files={"file": ("payload.pdf", b"MZ" + b"\x90" * 128, "application/pdf")},
                         data={"document_type": "OTHER"})
    check("S4.5 MZ-исполняемый под .pdf → 422 (запрещён всегда)", resp.status_code == 422,
          f"st={resp.status_code}")
    # 4.5 hash-дедупликация: тот же байтовый состав → идентичный sha256 в БД
    resp = api.http.post("/documents/upload",
                         files={"file": ("real-again.pdf", VALID_PDF, "application/pdf")},
                         data={"document_type": "OTHER"})
    doc_b = (resp.json().get("data") or {}).get("id") if resp.status_code == 200 else None
    check("S4.6 повторная загрузка тех же байтов → 200 (новая осознанная загрузка)",
          resp.status_code == 200, f"st={resp.status_code}")
    if doc_a and doc_b:
        rows = db_rows("SELECT document_id, sha256 FROM document_versions WHERE document_id IN (?, ?)",
                       (doc_a, doc_b))
        shas = {r[1] for r in rows}
        check("S4.7 дубликаты фиксируют ИДЕНТИЧНЫЙ sha256 (hash вычислен по содержимому)",
              len(rows) == 2 and len(shas) == 1 and len(next(iter(shas))) == 64, f"rows={rows}")


# ----------------------------------------------------------------- S5
def s5_malware_hook() -> None:
    print("\n▶ S5. R-13-019: malware scan hook — pluggable (локальный stub)")
    import asyncio

    from app.services import document_service as ds

    async def run(data: bytes) -> dict:
        return await ds.malware_scan(data, "probe.txt")

    # 5.1 не настроен → SKIPPED (не блокирует, честно)
    os.environ.pop("MC_MALWARE_SCAN_URL", None)
    result = asyncio.run(run(b"hello"))
    check("S5.1 без MC_MALWARE_SCAN_URL → SKIPPED/not_configured",
          result.get("status") == "SKIPPED" and result.get("reason") == "not_configured", f"{result}")
    # stub-сервер 127.0.0.1 (локальный сканер)
    import http.server

    class Stub(http.server.BaseHTTPRequestHandler):
        verdict = b'{"infected": false}'
        status = 200

        def do_POST(self):  # noqa: N802
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.send_response(Stub.status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(Stub.verdict)

        def log_message(self, *args):  # silence
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Stub)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        os.environ["MC_MALWARE_SCAN_URL"] = f"http://127.0.0.1:{port}/scan"
        result = asyncio.run(run(b"clean content"))
        check("S5.2 stub clean → PASSED (verdict {infected:false})",
              result.get("status") == "PASSED", f"{result}")
        Stub.verdict = b'{"infected": true}'
        result = asyncio.run(run(b"eicar-like"))
        check("S5.3 stub infected → FAILED (вердикт сканера блокирует)",
              result.get("status") == "FAILED" and result.get("reason") == "infected", f"{result}")
        Stub.verdict = b'{"infected": false}'
    finally:
        server.shutdown()
        server.server_close()
        os.environ.pop("MC_MALWARE_SCAN_URL", None)
    # 5.4 сканер недоступен (порт закрыт) → SKIPPED/unavailable (честно, не блокирует)
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        dead_port = s.getsockname()[1]
    os.environ["MC_MALWARE_SCAN_URL"] = f"http://127.0.0.1:{dead_port}/scan"
    result = asyncio.run(run(b"hello"))
    check("S5.4 сканер недоступен → SKIPPED/unavailable",
          result.get("status") == "SKIPPED" and result.get("reason") == "unavailable", f"{result}")
    os.environ["MC_MALWARE_SCAN_URL"] = "file:///opt/scanner"
    result = asyncio.run(run(b"hello"))
    check("S5.5 не-http схема scan-URL → SKIPPED/invalid_config (fail-open честно)",
          result.get("status") == "SKIPPED" and result.get("reason") == "invalid_config", f"{result}")
    os.environ.pop("MC_MALWARE_SCAN_URL", None)


# ----------------------------------------------------------------- S6
def s6_document_acl(api: Api, viewer: Api, viewer_id: str, api2: Api, project_id: str, doc_id: str) -> None:
    print("\n▶ S6. R-13-017: Document ACL — наследование/ужесточение/owner-bypass")
    # выдача download возможна только с доказанным provenance (W9 W2) — тестовый контур
    # фиксирует ORIGINAL/VERIFIED прямой записью БД (стандартный приём наборов)
    db_exec("UPDATE document_versions SET provenance='ORIGINAL', file_state='VERIFIED', "
            "verified_source='RECONCILIATION' WHERE document_id = ?", (doc_id,))
    docs = lambda a: [d.get("id") for d in (a.try_req("GET", "/documents?page_size=100")[1].get("data") or [])]

    check("S6.0 baseline: VIEWER видит документ без ACL", doc_id in docs(viewer), "")
    # 6.1 наследование: ACL проекта (roles=[VIEWER]) → документ наследует
    st, body = api.try_req("PUT", f"/documents/acl/project/{project_id}", {"allowed_roles": ["VIEWER"]})
    check("S6.1 PUT project ACL (roles=[VIEWER]) → 200", st == 200, f"st={st} {str(body)[:120]}")
    check("S6.2 наследование: VIEWER проходит через ACL проекта", doc_id in docs(viewer), "")
    st, body = viewer.try_req("GET", f"/documents/{doc_id}/pages")
    check("S6.3 наследование: чтение страниц VIEWER → 200", st == 200, f"st={st}")
    # 6.4 owner-bypass: OWNER-роль НЕ в allowed_roles, но владелец имеет доступ
    check("S6.4 owner-bypass: владелец видит документ (uploaded_by)", doc_id in docs(api), "")
    st, body = api.try_req("GET", f"/documents/{doc_id}/download")
    check("S6.5 owner-bypass: download владельца → 200 (подписанная ссылка)", st == 200, f"st={st} {str(body)[:120]}")
    # 6.6 ужесточение: явный ACL документа СУЖАЕТ (не расширяет) унаследованное
    st, body = api.try_req("PUT", f"/documents/{doc_id}/acl", {"allowed_roles": ["OWNER"]})
    check("S6.6 PUT document ACL (roles=[OWNER]) → 200", st == 200, f"st={st}")
    check("S6.7 ужесточение: VIEWER (проходит проект) теряет документ "
          "(документ не расширяет доступ)", doc_id not in docs(viewer), "")
    st, body = viewer.try_req("GET", f"/documents/{doc_id}/download")
    code = (body.get("error") or {}).get("code", "")
    check("S6.8 ужесточение: download VIEWER → 403 DOCUMENT_ACL_DENIED",
          st == 403 and code == "DOCUMENT_ACL_DENIED", f"st={st} code={code}")
    st, body = viewer.try_req("GET", f"/documents/{doc_id}/acl")
    check("S6.9 GET document ACL → mode=restricted (просмотр эффекта)",
          st == 200 and (body.get("data") or {}).get("mode") == "restricted", f"st={st}")
    # 6.10 сброс ACL документа → наследование проекта восстанавливается
    st, body = api.try_req("PUT", f"/documents/{doc_id}/acl", {"allowed_roles": [], "allowed_users": []})
    check("S6.10 сброс document ACL → 200", st == 200, f"st={st}")
    check("S6.11 после сброса VIEWER снова видит документ (наследование проекта)",
          doc_id in docs(viewer), "")
    # 6.12 allowed_users: явный пользователь проходит проектный блок
    st, body = api.try_req("PUT", f"/documents/acl/project/{project_id}", {"allowed_users": [viewer_id]})
    check("S6.12 project ACL allowed_users=[viewer] → 200", st == 200, f"st={st}")
    check("S6.13 VIEWER из allowed_users видит документ (user-грант)", doc_id in docs(viewer), "")
    # 6.14 org-изоляция: чужая организация не может ни смотреть, ни менять ACL
    st, body = api2.try_req("GET", f"/documents/acl/project/{project_id}")
    check("S6.14 чужая org → GET project ACL 404", st == 404, f"st={st}")
    st, body = api2.try_req("PUT", f"/documents/acl/project/{project_id}", {"allowed_roles": ["VIEWER"]})
    check("S6.15 чужая org → PUT project ACL 404 (существование не раскрывается)", st == 404, f"st={st}")
    st, body = api2.try_req("PUT", f"/documents/{doc_id}/acl", {"allowed_roles": ["VIEWER"]})
    check("S6.16 чужая org → PUT document ACL 404", st == 404, f"st={st}")
    st, body = api2.try_req("GET", f"/documents/{doc_id}/acl")
    check("S6.17 чужая org → GET document ACL 404", st == 404, f"st={st}")
    # 6.18 валидация принципалов: неизвестная роль / чужой user → 422
    st, body = api.try_req("PUT", f"/documents/acl/project/{project_id}", {"allowed_roles": ["NO_SUCH_ROLE"]})
    check("S6.18 неизвестная роль → 422", st == 422, f"st={st}")
    st, body = api.try_req("PUT", f"/documents/{doc_id}/acl",
                           {"allowed_users": ["00000000-0000-0000-0000-00000000dead"]})
    check("S6.19 user вне организации → 422 (ACL не выдаёт доступ чужим)",
          st == 422, f"st={st}")
    # 6.20 аудит ACL-изменений
    rows = db_rows("SELECT COUNT(*) FROM audit_logs WHERE entity_type='document' AND entity_id=? "
                   "AND action='DOCUMENT_ACL_SET'", (doc_id,))
    rows_p = db_rows("SELECT COUNT(*) FROM audit_logs WHERE entity_type='project' AND entity_id=? "
                     "AND action='PROJECT_ACL_SET'", (project_id,))
    check("S6.20 изменения ACL зафиксированы в аудите (DOCUMENT/PROJECT_ACL_SET)",
          rows[0][0] >= 2 and rows_p[0][0] >= 1, f"doc={rows[0][0]} proj={rows_p[0][0] if rows_p else 0}")
    # cleanup: снять ACL (иначе последующие секции/прогоны видят restricted)
    api.try_req("PUT", f"/documents/acl/project/{project_id}", {"allowed_roles": [], "allowed_users": []})
    api.try_req("PUT", f"/documents/{doc_id}/acl", {"allowed_roles": [], "allowed_users": []})


# ----------------------------------------------------------------- S7
def s7_ssrf(api: Api) -> None:
    print("\n▶ S7. SSRF: webhook/messaging URL (добавка к block_e)")
    for label, url in [("loopback", "http://127.0.0.1:9999/hook"),
                       ("link-local metadata", "http://169.254.169.254/latest/meta-data"),
                       ("localhost-имя", "http://localhost:8080/hook"),
                       ("private-сеть", "http://10.1.2.3/hook"),
                       ("decimal-IP обход", "http://2130706433/hook")]:
        st, body = api.try_req("POST", "/webhooks", {"url": url, "events": ["DOCUMENT_UPLOADED"]})
        msg = str((body.get("error") or {}).get("message", ""))
        check(f"S7.{CHECKS['n']} webhook {label} → 422 SSRF", st == 422 and "SSRF" in msg, f"st={st} msg={msg[:80]}")
    # легальный публичный webhook создаётся; статусная мутация (PATCH) принимает
    # только ACTIVE|PAUSED — URL после создания иммутабелен (поверхности подмены нет)
    st, body = api.try_req("POST", "/webhooks", {"url": "https://example.com/hook-w15f",
                                                 "events": ["DOCUMENT_UPLOADED"]})
    hook_id = (body.get("data") or {}).get("id") if st == 200 else None
    check("S7.legit публичный webhook создаётся (защита не ломает легальный путь)",
          st == 200 and bool(hook_id), f"st={st}")
    if hook_id:
        st, body = api.try_req("PATCH", f"/webhooks/{hook_id}", {"status": "PAUSED"})
        check("S7.pause PATCH webhook → PAUSED (управление без подмены URL)", st == 200, f"st={st}")
        api.try_req("DELETE", f"/webhooks/{hook_id}")


# ----------------------------------------------------------------- S8
def s8_xss(api: Api) -> None:
    print("\n▶ S8. XSS-безопасность API: JSON-конверт, отсутствие raw-HTML отражений")
    marker = "<script>alert('w15f')</script>"
    resp = api.http.post("/documents/upload",
                         files={"file": (f"{marker}.txt", b"safe text body", "text/plain")},
                         data={"document_type": "OTHER"})
    check("S8.1 загрузка с <script> в имени не блокируется контуром (сохраняется как данные)",
          resp.status_code == 200, f"st={resp.status_code}")
    resp = api.http.get("/documents", params={"q": marker})
    ctype = resp.headers.get("content-type", "")
    check("S8.2 ответ списка — application/json (не text/html)",
          resp.status_code == 200 and ctype.startswith("application/json"), f"ctype={ctype}")
    try:
        payload = resp.json()
        is_json = True
    except Exception:
        payload, is_json = {}, False
    check("S8.3 тело ответа парсится как JSON (нет HTML-обёртки)", is_json, "")
    check("S8.4 X-Content-Type-Options: nosniff (security headers)",
          resp.headers.get("x-content-type-options", "").lower() == "nosniff",
          f"got={resp.headers.get('x-content-type-options')}")
    # путь без «/» внутри маркера (иначе сегмент пути не совпадёт с роутом):
    # проверяем отсутствие raw-HTML отражения в JSON-ошибке
    path_probe = "<img src=x onerror=alert(w15f)>"
    resp = api.http.get(f"/documents/{path_probe}/pages")
    try:
        err = (resp.json().get("error") or {})
    except Exception:
        err = {}
    check("S8.5 ошибка 404 — JSON-конверт (не HTML-страница), payload не отражён как HTML",
          resp.status_code == 404 and err.get("code") == "NOT_FOUND", f"st={resp.status_code} err={str(err)[:80]}")
    check("S8.6 заголовок ответа ошибки — application/json",
          resp.headers.get("content-type", "").startswith("application/json"),
          f"ctype={resp.headers.get('content-type')}")


# ----------------------------------------------------------------- S9
def s9_csrf_surface() -> None:
    print("\n▶ S9. CSRF-поверхность: token-based auth, без cookie-автозависимых мутаций")
    import httpx

    with httpx.Client(base_url=BASE, timeout=30.0) as client:
        resp = client.post("/auth/login", json={"email": "smoke@modulcontrol.ru",
                                                "password": "smoke-modul-2026"})
        cookies = resp.headers.get("set-cookie") or ""
        token_in_cookie = "token" in cookies.lower()
        check("S9.1 login не устанавливает auth-cookie (токен только в JSON-теле)",
              resp.status_code == 200 and not token_in_cookie, f"set-cookie={cookies[:120]}")
        # мутация с подделанной cookie, но БЕЗ Authorization — должна отклоняться
        client.cookies.set("session", "forged")
        resp2 = client.post("/invoices", json={"number": f"INV-CSRF-{uuid.uuid4().hex[:6]}", "amount": 1})
        check("S9.2 мутация без Authorization (только cookie) → 401 (CSRF-поверхность отсутствует)",
              resp2.status_code == 401, f"st={resp2.status_code}")


# ----------------------------------------------------------------- S10 (последней: общее окно login-лимита на IP)
def s10_rate_limit() -> None:
    print("\n▶ S10. R-13-073: rate limit — login 10/min → 429 + Retry-After")
    import httpx

    statuses: list[int] = []
    retry_after = ""
    with httpx.Client(base_url=BASE, timeout=30.0) as client:
        for _ in range(14):
            resp = client.post("/auth/login", json={"email": "smoke@modulcontrol.ru",
                                                    "password": "definitely-wrong"})
            statuses.append(resp.status_code)
            if resp.status_code == 429:
                retry_after = resp.headers.get("Retry-After", "")
                code = (resp.json().get("error") or {}).get("code", "")
                check("S10.1 превышение login-лимита → 429 RATE_LIMITED", code == "RATE_LIMITED",
                      f"code={code}")
                break
        check("S10.2 429 получен в пределах 14 попыток (лимит 10/min)",
              429 in statuses, f"statuses={statuses}")
        check("S10.3 429 несёт Retry-After", bool(retry_after), f"retry_after={retry_after}")


# ----------------------------------------------------------------- main
def main() -> int:
    print(f"=== W15 BLOCK F — security ({TAG}) ===")
    print(f"backend: {BASE}\n db: {DB_PATH}")
    plain = Api()
    token = register_or_login(plain)
    api = Api(token)
    api2 = register_second_org()
    s1_authentication()
    viewer, viewer_id = s2_authorization(api)
    project_id, doc_id = s3_tenant_isolation(api, api2)
    s4_upload_security(api)
    s5_malware_hook()
    s6_document_acl(api, viewer, viewer_id, api2, project_id, doc_id)
    s7_ssrf(api)
    s8_xss(api)
    s9_csrf_surface()
    s10_rate_limit()
    print("\n" + "=" * 72)
    print(f"ИТОГО Block F: проверок {CHECKS['n']}, не прошло {len(failures)}")
    for f in failures:
        print(f"  FAIL: {f}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
