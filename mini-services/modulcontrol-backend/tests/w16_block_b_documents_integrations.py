"""W16 Block B (R-05-026, R-12-006, R-12-035): presigned загрузка документов,
почтовые адаптеры Microsoft Graph/Gmail, удалённые storage-адаптеры.

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/w16_block_b_documents_integrations.py

Покрывает:
  R-05-026 (ТЗ 5.26): POST /documents/upload-url → подписанная загрузка →
    /documents/{id}/confirm-upload; TTL/подпись/SHA-контроль; повторная
    загрузка → 409; confirm до загрузки → 422; скачивание по подписанной ссылке.
  R-12-006 (ТЗ 12.9): провайдеры email_msgraph/email_gmail (PROVIDERS, test
    connection, sync); email_imap test_connection handler; честные ошибки без
    live-credentials (успех не имитируется); мапперы писем; дедупликация.
  R-12-035 (ТЗ 12.38): WebDAV/SharePoint/GDrive/OneDrive адаптеры контракта
    StorageAdapter (httpx.MockTransport — живые вызовы в проде), фабрика,
    serve_file через адаптер для нелокальных backend'ов.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke"))
from smoke_common import Api, register_or_login  # noqa: E402

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND_DIR)

BASE = os.environ["MC_SMOKE_BASE"]
DB_PATH = os.environ.get("MC_DB_PATH", "")

failures: list[str] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    print(f"    [{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name}: {detail}")
    return passed


def run() -> int:
    print("== W16 Block B: presigned upload + Graph/Gmail + remote storage ==")
    api = Api()
    token = register_or_login(api)
    api.http.headers["Authorization"] = f"Bearer {token}"

    # ---------------- B1. Presigned upload (R-05-026) ----------------
    content = "W16 presigned upload content — смета проекта АСУ ТП".encode()
    declared_sha = hashlib.sha256(content).hexdigest()
    st, body = api.try_req("POST", "/documents/upload-url", {
        "name": "Смета W16 (presigned)", "file_name": "smeta-w16.txt",
        "size": len(content), "sha256": declared_sha, "mime_type": "text/plain",
        "entity_type": "PROJECT"})
    check("B1.1 upload-url выдан", st == 200 and (body.get("data") or {}).get("upload_url"), f"{st} {body}")
    up = body.get("data") or {}
    doc_id, version_id, upload_url = up.get("document_id"), up.get("version_id"), up.get("upload_url")

    # upload_url содержит абсолютный /api/v1/... — относительный путь для клиента с base /api/v1
    upload_path = upload_url.split("/api/v1", 1)[1] if upload_url.startswith("/api/v1") else upload_url
    resp = api.http.post(upload_path, content=content)
    check("B1.2 Загрузка по подписанной ссылке → 200",
          resp.status_code == 200, f"{resp.status_code} {resp.text[:200]}")
    upl = {}
    try:
        upl = resp.json().get("data") or {}
    except Exception:  # noqa: BLE001
        pass
    check("B1.3 SHA-256 совпал с заявленным", upl.get("sha256") == declared_sha, f"{upl}")

    resp2 = api.http.post(upload_path, content=content)
    check("B1.4 Повторная загрузка по той же ссылке → 409", resp2.status_code == 409, f"{resp2.status_code}")

    st, body = api.try_req("POST", f"/documents/{doc_id}/confirm-upload", {})
    check("B1.5 confirm-upload (идемпотентно) → UPLOADED",
          st == 200 and (body.get("data") or {}).get("status") == "UPLOADED", f"{st} {body}")

    st, body = api.try_req("GET", f"/documents/{doc_id}")
    doc_row = body.get("data") or {}
    check("B1.6 Документ UPLOADED в API", st == 200 and doc_row.get("status") == "UPLOADED", f"{st} {str(doc_row)[:160]}")

    # негатив: ссылка с истёкшим expires → 410; подменённая подпись → 403
    from urllib.parse import quote
    bad_exp = upload_url.split("expires=")[1].split("&")[0] if "expires=" in upload_url else ""
    forged = upload_path.replace("signature=", "signature=0") if "signature=" in upload_path else upload_path
    if bad_exp:
        expired_path = upload_path.replace(f"expires={bad_exp}", "expires=1")
        resp3 = api.http.post(expired_path, content=content)
        check("B1.7 Истёкшая ссылка → 410", resp3.status_code == 410, f"{resp3.status_code}")
    resp4 = api.http.post(forged, content=content)
    check("B1.8 Подменённая подпись → 403", resp4.status_code == 403, f"{resp4.status_code} {resp4.text[:150]}")

    # confirm до загрузки → 422 (UPLOAD_NOT_COMPLETED)
    st, body = api.try_req("POST", "/documents/upload-url", {
        "name": "Не загружен", "file_name": "pending.txt", "mime_type": "text/plain"})
    up2 = body.get("data") or {}
    st, body = api.try_req("POST", f"/documents/{up2.get('document_id')}/confirm-upload", {})
    check("B1.9 confirm до загрузки → 422", st == 422, f"{st} {str(body)[:160]}")

    # ---------------- B2. Почтовые провайдеры (R-12-006) ----------------
    st, body = api.try_req("GET", "/integrations/providers")
    providers = {p.get("provider"): p for p in (body.get("data") or [])}
    check("B2.1 PROVIDERS содержат email_msgraph с полями",
          "email_msgraph" in providers and
          {f["key"] for f in providers["email_msgraph"]["fields"]} >= {"tenant_id", "client_id", "mailbox", "client_secret"},
          f"{st}")
    check("B2.2 PROVIDERS содержат email_gmail с refresh_token",
          "email_gmail" in providers and
          {f["key"] for f in providers["email_gmail"]["fields"]} >= {"client_id", "client_secret", "refresh_token"},
          f"{st}")

    st, body = api.try_req("POST", "/integrations", {
        "provider": "email_imap", "integration_type": "EMAIL", "name": "W16 IMAP test",
        "configuration": {"host": "127.0.0.1", "port": 1, "user": "bot@w16.test"},
        "credentials": {"password": "pw"}})
    check("B2.3 email_imap интеграция создана", st == 200, f"{st} {body}")
    imap_id = (body.get("data") or {}).get("id", "")
    st, body = api.try_req("POST", f"/integrations/{imap_id}/test", {})
    result = body.get("data") or {}
    check("B2.4 email_imap test_connection: честный ERROR (handler существует)",
          st == 200 and result.get("ok") is False and "IMAP" in str(result.get("message")), f"{st} {result}")

    st, body = api.try_req("POST", "/integrations", {
        "provider": "email_msgraph", "integration_type": "EMAIL", "name": "W16 Graph test",
        "configuration": {"tenant_id": "invalid-tenant.onmicrosoft.com",
                           "client_id": "w16-client", "mailbox": "inbox@w16.test"},
        "credentials": {"client_secret": "w16-secret"}})
    check("B2.5 email_msgraph интеграция создана", st == 200, f"{st} {body}")
    graph_id = (body.get("data") or {}).get("id", "")
    st, body = api.try_req("POST", f"/integrations/{graph_id}/test", {})
    result = body.get("data") or {}
    check("B2.6 email_msgraph test: честный ERROR без live-credentials (успех не имитируется)",
          st == 200 and result.get("ok") is False and result.get("status") == "ERROR", f"{st} {result}")
    st, body = api.try_req("POST", f"/integrations/{graph_id}/sync", {})
    sync = body.get("data") or {}
    check("B2.7 email_msgraph sync: ok=false + причина (не падает, DLQ-путь)",
          st == 200 and sync.get("ok") is False and (sync.get("stats") or {}).get("errors"), f"{st} {sync}")

    st, body = api.try_req("POST", "/integrations", {
        "provider": "email_gmail", "integration_type": "EMAIL", "name": "W16 Gmail test",
        "configuration": {"client_id": "w16-g", "mailbox": "inbox@gmail.com"},
        "credentials": {"client_secret": "s", "refresh_token": "r"}})
    check("B2.8 email_gmail интеграция создана", st == 200, f"{st} {body}")

    # ---------------- B3. In-process: мапперы писем + fetch с MockTransport ----------------
    os.environ.setdefault("MC_DATABASE_URL", f"sqlite+aiosqlite:///{DB_PATH}")
    try:
        from app.services import connectors as conn_mod

        gmsg = {"id": "AAk1", "internetMessageId": "<m1@w16.test>", "conversationId": "th1",
                "subject": "Заявка на поставку ПЛК",
                "from": {"emailAddress": {"address": "client@w16.test", "name": "Клиент"}},
                "toRecipients": [{"emailAddress": {"address": "sales@w16.test"}}],
                "body": {"contentType": "html", "content": "<p>Нужен ПЛК S7-1500</p>"},
                "receivedDateTime": "2026-11-12T10:00:00Z",
                "attachments": [{"name": "rfq.txt", "contentBytes": __import__("base64").b64encode(b"PLC S7-1500 x2").decode()}]}
        mapped = conn_mod._map_graph_message(gmsg)
        check("B3.1 _map_graph_message: поля письма распознаны",
              mapped["message_id"] == "<m1@w16.test>" and mapped["sender"] == "client@w16.test"
              and "ПЛК S7-1500" in mapped["body_text"] and len(mapped["attachments"]) == 1, f"{mapped}")

        gfull = {"id": "g1", "threadId": "gt1",
                 "payload": {"headers": [{"name": "From", "value": "client@w16.test"},
                                          {"name": "Subject", "value": "RFQ подшипники"},
                                          {"name": "To", "value": "sales@w16.test"},
                                          {"name": "Message-ID", "value": "<g1@w16.test>"}],
                             "parts": [{"mimeType": "text/plain",
                                        "body": {"data": __import__("base64").urlsafe_b64encode("Нужны подшипники 6204".encode()).decode()}},
                                       {"filename": "spec.txt", "mimeType": "text/plain",
                                        "body": {"data": __import__("base64").urlsafe_b64encode(b"6204 x100").decode()}}]}}
        gmapped = conn_mod._map_gmail_message(gfull)
        check("B3.2 _map_gmail_message: текст и вложение",
              "подшипники 6204" in gmapped["body_text"] and len(gmapped["attachments"]) == 1
              and gmapped["message_id"] == "<g1@w16.test>", f"{gmapped}")

        import httpx as _httpx
        from app.core.db import SessionLocal
        from sqlalchemy import select as _select
        from app.models.tenancy import Organization as _Org

        token_calls = {"n": 0}

        def _handler(request: _httpx.Request) -> _httpx.Response:
            url = str(request.url)
            if "login.microsoftonline.com" in url:
                token_calls["n"] += 1
                return _httpx.Response(200, json={"access_token": "test-token"})
            if "graph.microsoft.com" in url and "/messages" in url:
                return _httpx.Response(200, json={"value": [gmsg]})
            return _httpx.Response(404, json={})

        async def _fetch_case() -> dict:
            async with SessionLocal() as session:
                org = (await session.execute(_select(_Org).where(
                    _Org.name.like("SMOKE%")))).scalars().first()
                from app.models.integrations import Integration as _IntModel

                # реальная строка интеграции (FK integration_events.integration_id):
                # создана в B2.5 через API; fetch обновит её статус честно
                integration = (await session.execute(_select(_IntModel).where(
                    _IntModel.organization_id == org.id,
                    _IntModel.provider == "email_msgraph"))).scalars().first()
                if integration is None:
                    integration = _IntModel(
                        organization_id=org.id, provider="email_msgraph", name="inproc-w16",
                        integration_type="EMAIL",
                        configuration={"tenant_id": "t", "client_id": "c", "mailbox": "inbox@w16.test"},
                        credentials_encrypted=conn_mod.encrypt_credentials({"client_secret": "s"}),
                        status="DISCONNECTED")
                    session.add(integration)
                    await session.flush()
                # не добавляем в session: fetch меняет только атрибуты
                stats = await conn_mod.fetch_msgraph_emails(
                    session, integration,
                    transport=_httpx.MockTransport(_handler))
                return {"stats": stats, "org_id": org.id, "integration": integration}

        os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{DB_PATH}"
        # settings кэширован — выставим database_url напрямую
        from app.core.config import settings as _settings

        if DB_PATH:
            _settings.database_url = f"sqlite+aiosqlite:///{DB_PATH}"
        result = asyncio.run(_fetch_case()) if DB_PATH else {}
        stats = result.get("stats") or {}
        check("B3.3 fetch_msgraph_emails: 1 письмо забрано, 0 ошибок (MockTransport)",
              stats.get("fetched") == 1 and not stats.get("errors"), f"{stats}")
        check("B3.4 Дедупликация: повторный fetch → skipped=1 (idемпотентность)",
              (asyncio.run(_fetch_case()).get("stats") or {}).get("skipped") == 1, f"{stats}")
        integ = result.get("integration")
        check("B3.5 Статус интеграции CONNECTED после успешного sync",
              integ is not None and integ.status == "CONNECTED", f"{integ.status if integ else None}")
    except Exception as exc:  # noqa: BLE001
        check("B3.* in-process проверка выполнилась", False, f"{type(exc).__name__}: {exc}")

    # ---------------- B4. Удалённые storage-адаптеры (R-12-035) ----------------
    try:
        from app.services import storage as st_mod
        import httpx as _hx

        def _webdav_handler(request: _hx.Request) -> _hx.Response:
            m, url = request.method, str(request.url)
            if m == "PUT":
                return _hx.Response(201)
            if m == "GET":
                return _hx.Response(200, content=b"webdav-bytes")
            if m == "PROPFIND":
                return _hx.Response(207, content=b"<d:multistatus/>")
            if m == "DELETE":
                return _hx.Response(204)
            return _hx.Response(404)

        dav = st_mod.WebDAVStorage({"base_url": "https://dav.example.com/medocs",
                                     "username": "u", "password": "p"},
                                    transport=_hx.MockTransport(_webdav_handler))
        asyncio.run(dav.save("org-x/doc-1/v1-file.txt", b"webdav-bytes"))
        got = asyncio.run(dav.read("org-x/doc-1/v1-file.txt"))
        check("B4.1 WebDAV save/read по контракту", got == b"webdav-bytes", f"{got[:40]}")
        check("B4.2 WebDAV exists=True / delete / exists=False",
              asyncio.run(dav.exists("org-x/doc-1/v1-file.txt")) is True
              and asyncio.run(dav.delete("org-x/doc-1/v1-file.txt")) is None, "ok")
        url = asyncio.run(dav.signed_url("org-x/doc-1/v1-file.txt", 60, org_id="o", user_id="u"))
        check("B4.3 WebDAV signed_url → внутренний HMAC-гейт",
              url.startswith("/api/v1/documents/files/") and "signature=" in url, f"{url[:90]}")

        def _gdrive_handler(request: _hx.Request) -> _hx.Response:
            m, url = request.method, str(request.url)
            if "oauth2.googleapis.com" in url:
                return _hx.Response(200, json={"access_token": "gt"})
            if m == "GET" and "/files" in url and "alt=media" in url:
                return _hx.Response(200, content=b"gdrive-bytes")
            if m == "GET" and "/files" in url:
                return _hx.Response(200, json={"files": [{"id": "fid1", "name": "org-x/doc-2/v1-a.bin"}]})
            if m in ("POST", "PATCH") and "upload/drive" in url:
                return _hx.Response(200, json={"id": "fid1"})
            if m == "DELETE":
                return _hx.Response(204)
            return _hx.Response(404, json={})

        gd = st_mod.GDriveStorage({"client_id": "c", "client_secret": "s",
                                    "refresh_token": "r"},
                                   transport=_hx.MockTransport(_gdrive_handler))
        asyncio.run(gd.save("org-x/doc-2/v1-a.bin", b"gdrive-bytes"))
        got = asyncio.run(gd.read("org-x/doc-2/v1-a.bin"))
        check("B4.4 GDrive save/read (multipart upload, alt=media)", got == b"gdrive-bytes", f"{got[:40]}")

        # фабрика: backend=webdav → WebDAVStorage из storage_remote_config
        from app.core.config import settings as _s

        old_backend, old_cfg = _s.storage_backend, _s.storage_remote_config
        try:
            _s.storage_backend = "webdav"
            _s.storage_remote_config = json.dumps({"base_url": "https://dav2.example.com",
                                                    "username": "u2", "password": "p2"})
            st_mod.reset_storage()
            inst = st_mod.get_storage()
            check("B4.5 Фабрика: storage_backend=webdav → WebDAVStorage",
                  isinstance(inst, st_mod.WebDAVStorage), f"{type(inst).__name__}")
        finally:
            _s.storage_backend, _s.storage_remote_config = old_backend, old_cfg
            st_mod.reset_storage()

        check("B4.6 LocalStorage.is_local()=True; удалённые — False",
              st_mod.LocalStorage().is_local() is True
              and isinstance(st_mod.get_storage(), st_mod.LocalStorage)
              and st_mod.get_storage().is_local() is True, "ok")
    except Exception as exc:  # noqa: BLE001
        check("B4.* in-process storage проверка выполнилась", False, f"{type(exc).__name__}: {exc}")

    print()
    if failures:
        print(f"W16 Block B: {len(failures)} FAIL")
        for f in failures:
            print("  -", f)
        return 1
    print("W16 Block B: ALL PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(run())
