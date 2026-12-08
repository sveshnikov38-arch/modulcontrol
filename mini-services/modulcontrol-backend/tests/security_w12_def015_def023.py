#!/usr/bin/env python3
"""W1-2 — security-тесты DEF-015 (GAP-043) и DEF-023 (GAP-045).

DEF-015: файловые ссылки подписаны ОТДЕЛЬНЫМ ключом и привязаны к org+user;
         чужая org/uid/подмена/истечение/старый формат — отказ + security_logs.
DEF-023: admin.*-скоупы запрещены для API-ключей (создание → 422; существующий
         ключ с admin.* нейтрализуется на аутентификации — 403 на /admin/users),
         попытки журналируются в security_logs.

Запуск (изолированно): /home/z/.venv/bin/python3 tests/run_isolated.py tests/security_w12_def015_def023.py
"""
from __future__ import annotations

import hashlib
import hmac
import os
import sqlite3
import sys
import time

BACKEND_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, BACKEND_DIR)

os.environ["MC_DATABASE_URL"] = "sqlite+aiosqlite:///" + os.path.join(
    BACKEND_DIR, "data", "modulcontrol.db")

import httpx  # noqa: E402

sys.path.insert(0, os.path.join(BACKEND_DIR, "tests", "smoke"))
from smoke_common import Api, register_or_login  # noqa: E402

failures: list[str] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


BASE = os.environ.get("MC_SMOKE_BASE", "")
DB_PATH = os.environ.get("MC_DB_PATH", "")
if not BASE:
    raise SystemExit("запуск только через tests/run_isolated.py")

JWT_SECRET_FALLBACK = "change-me-in-production-modulcontrol"


def doc_link_key() -> str:
    secret = os.environ.get("MC_JWT_SECRET", "") or JWT_SECRET_FALLBACK
    return hmac.new(secret.encode(), b"modulcontrol:document-links:v2", hashlib.sha256).hexdigest()


def db_query(sql: str, params: tuple = ()) -> list:
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


def main() -> int:
    api = Api()
    token = register_or_login(api)
    api.http.headers["Authorization"] = f"Bearer {token}"
    H = None  # auth в api.http.headers
    client = api.http  # httpx.Client с base_url=изолированный backend

    # ============================================================ DEF-023
    print("\n▶ DEF-023 / GAP-045: запрет admin.*-скоупов API-ключей")

    status, body = _req(client, "POST", "/api-keys", H,
                        {"name": "w12-admin-attempt", "scopes": ["admin.users"]})
    check("создание ключа с admin.users → 422", status == 422, f"{status} {str(body)[:200]}")
    rows = db_query("SELECT count(*) FROM security_logs WHERE event_type='API_KEY_ADMIN_SCOPE_REJECTED'")
    check("попытка журналирована (security_logs)", rows and rows[0][0] >= 1, str(rows))

    status, body = _req(client, "POST", "/api-keys", H,
                        {"name": "w12-admin-mixed", "scopes": ["project.read", "admin.settings"]})
    check("смешанный скоуп с admin.* → 422", status == 422, f"{status} {str(body)[:200]}")

    status, body = _req(client, "POST", "/api-keys", H,
                        {"name": "w12-legal-key", "scopes": ["project.read", "document.read"]})
    check("ключ без admin.* → 200", status == 200, f"{status} {str(body)[:200]}")

    # Существующий (до-запретный) ключ с admin.* — вставка напрямую в ИЗОЛИРОВАННУЮ БД
    plaintext = "mc_w12preexisting_admin_key_" + str(int(time.time()))
    key_hash = hashlib.sha256(plaintext.encode()).hexdigest()
    org_id = db_query("SELECT id FROM organizations ORDER BY created_at LIMIT 1")[0][0]
    user_id = db_query("SELECT id FROM users ORDER BY created_at LIMIT 1")[0][0]
    con = sqlite3.connect(DB_PATH)
    con.execute(
        "INSERT INTO api_keys (id, organization_id, name, key_hash, key_prefix, scopes, status, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        ("w12-legacy-admin-key", org_id, "w12-preexisting-admin", key_hash, plaintext[:12],
         '["admin.users","project.read"]', "ACTIVE", "2026-10-17 00:00:00", "2026-10-17 00:00:00"))
    con.commit()
    con.close()

    kh = {"X-API-Key": plaintext}
    # Отдельный клиент БЕЗ Bearer — иначе get_auth отдаёт приоритет токену
    # и тест проверял бы не ключ, а SMOKE-пользователя
    key_client = httpx.Client(base_url=BASE, timeout=60)
    status, body = _req(key_client, "GET", "/users", kh, None)
    check("существующий ключ с admin.users → 403 на /users (fail-closed strip)",
          status == 403, f"{status} {str(body)[:200]}")
    status, body = _req(key_client, "GET", "/projects", kh, None)
    key_client.close()
    check("не-админский скоуп того же ключа работает (project.read → 200)",
          status == 200, f"{status} {str(body)[:160]}")
    rows = db_query("SELECT count(*) FROM security_logs WHERE event_type='API_KEY_ADMIN_SCOPE_STRIPPED'")
    check("strip существующего ключа журналирован", rows and rows[0][0] >= 1, str(rows))

    status, body = _req(client, "GET", "/api-keys", H, None)
    keys_list = (body or {}).get("data", []) if status == 200 else []
    legacy = [k for k in keys_list if k.get("id") == "w12-legacy-admin-key"]
    check("список ключей маскированный (hash/ключ не отдаётся)",
          not legacy or ("key_hash" not in legacy[0] and "key" not in legacy[0]), str(legacy)[:200])

    # ============================================================ DEF-015
    print("\n▶ DEF-015 / GAP-043: изоляция файловых ссылок (отдельный ключ + org/uid)")

    content = b"W1-2 DEF-015 test payload " + os.urandom(8)
    status, body = _upload(client, "w12-doc.txt", content)
    check("upload документа → 200/202", status in (200, 202), f"{status} {str(body)[:200]}")
    doc_id = (body or {}).get("data", {}).get("id")

    status, body = _req(client, "GET", f"/documents/{doc_id}/download", H, None)
    check("download-ссылка выдана", status == 200, f"{status} {str(body)[:200]}")
    url = (body or {}).get("data", {}).get("url", "")
    check("ссылка содержит org и uid (привязка)", "org=" in url and "uid=" in url, url[:160])

    status = client.get(url.removeprefix("/api/v1")).status_code
    check("валидная ссылка → 200 и содержимое совпадает",
          status == 200 and client.get(url.removeprefix("/api/v1")).content == content, f"{status}")

    # подмена org → подпись не сходится → 403
    tampered = url.replace("org=", "org=X", 1)
    status = client.get(tampered.removeprefix("/api/v1")).status_code
    check("подмена org → 403", status == 403, f"{status}")

    # подмена uid → 403
    tampered_uid = url.replace("uid=", "uid=X", 1)
    status = client.get(tampered_uid.removeprefix("/api/v1")).status_code
    check("подмена uid → 403", status == 403, f"{status}")

    # валидная подпись на ЧУЖОЙ org (подписываем payload org2) → файл не найден для этой org → 404
    key_part = url.split("/documents/files/", 1)[1].split("?")[0]
    exp = int(time.time()) + 120
    sig = hmac.new(doc_link_key().encode(), f"OTHER-ORG:{user_id}:{key_part}:{exp}".encode(),
                   hashlib.sha256).hexdigest()[:32]
    foreign = f"/documents/files/{key_part}?expires={exp}&signature={sig}&org=OTHER-ORG&uid={user_id}"
    fresp = client.get(foreign)
    fevents = [r[0] for r in db_query("SELECT event_type FROM security_logs WHERE event_type LIKE 'FILE_LINK_%' ORDER BY created_at DESC LIMIT 3")]
    check("валидная подпись чужой org → 404 (файл чужой организации не раскрывается)",
          fresp.status_code == 404 and "FILE_LINK_FOREIGN_ORG" in fevents,
          f"{fresp.status_code} events={fevents}")

    # истечение → 410
    exp_past = int(time.time()) - 10
    sig_past = hmac.new(doc_link_key().encode(), f"{org_id}:{user_id}:{key_part}:{exp_past}".encode(),
                        hashlib.sha256).hexdigest()[:32]
    expired = f"/documents/files/{key_part}?expires={exp_past}&signature={sig_past}&org={org_id}&uid={user_id}"
    status = client.get(expired).status_code
    check("истёкшая ссылка → 410", status == 410, f"{status}")

    # старый формат (до W1-2: подпись jwt_secret, без org/uid) → 403 (плановая инвалидация)
    legacy_sig = hmac.new(JWT_SECRET_FALLBACK.encode(), f"{key_part}:{exp}".encode(),
                          hashlib.sha256).hexdigest()[:32]
    legacy_url = f"/documents/files/{key_part}?expires={exp}&signature={legacy_sig}"
    status = client.get(legacy_url).status_code
    check("ссылка старого формата → 403", status == 403, f"{status}")

    # без подписи → 403
    status = client.get(f"/documents/files/{key_part}").status_code
    check("без подписи → 403", status == 403, f"{status}")

    events = [r[0] for r in db_query(
        "SELECT DISTINCT event_type FROM security_logs WHERE event_type LIKE 'FILE_LINK_%'")]
    need = {"FILE_LINK_EXPIRED", "FILE_LINK_BAD_SIGNATURE", "FILE_LINK_FOREIGN_ORG",
            "FILE_LINK_LEGACY_REJECTED", "FILE_LINK_DENIED"}
    check("security_logs содержит все классы отказов файловых ссылок", need.issubset(set(events)),
          f"events={events}")

    api.http.close()
    print()
    if failures:
        print(f"ИТОГО W1-2: FAIL ({len(failures)}): {failures}")
        return 1
    print("ИТОГО W1-2: PASS — DEF-015/DEF-023 закрыты поведенчески (не «наличием конструкции»)")
    return 0


def _req(client: httpx.Client, method: str, path: str, headers: dict | None, payload) -> tuple:
    r = client.request(method, path, headers=headers or None, json=payload)
    try:
        return r.status_code, r.json()
    except Exception:  # noqa: BLE001
        return r.status_code, {"raw": r.text[:200]}


def _upload(client: httpx.Client, name: str, content: bytes) -> tuple:
    r = client.post("/documents/upload",
                    files={"file": (name, content, "text/plain")}, data={"document_type": "OTHER"})
    try:
        return r.status_code, r.json()
    except Exception:  # noqa: BLE001
        return r.status_code, {"raw": r.text[:200]}


if __name__ == "__main__":
    raise SystemExit(main())
