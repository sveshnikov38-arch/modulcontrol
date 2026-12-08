#!/usr/bin/env python3
"""W14 BLOCK G — безопасность (ТЗ ч.13; реестр W14: R-13-006/008/010/013/015/016/
019/031/035/037/052/056/058/059/060/061/065/067/069/071/073/076).

Фиксируется изолированный контракт:
  G1. R-13-006: типы аутентификации — Email+Password, MFA (enroll/otpauth), API Keys
      (+recent auth), Service Accounts = API-принципалы, SSO = adapter-no-creds (честно).
  G2. R-13-008: refresh-ротация (повтор старого refresh → 401), revocation (logout),
      device tracking /auth/sessions.
  G3. R-13-010: re-auth — старый токен → 403 REAUTH_REQUIRED; POST /auth/reauth → новый.
  G4. R-13-061: org security settings — password policy (создание/смена пароля),
      mfa_required (логин без MFA → 403), ip_allowlist (403 + IP_BLOCKED),
      session_timeout (старый токен → 401).
  G5. R-13-013/015: ABAC + Project.visibility (PRIVATE/ORGANIZATION) — карточка,
      список, наследование на issues, ABAC_DENIED в security_logs.
  G6. R-13-016: чувствительные поля (planned_cost/planned_margin) скрыты от
      принципалов без finance.read (RBAC-классификация RESTRICTED).
  G7. R-13-052: optimistic concurrency — expected_updated_at → 409 VERSION_CONFLICT
      (project/issue/quote).
  G8. R-13-060: security alerts — multiple failed logins (on-event, дедуп), scan.
  G9. R-13-037: каждый 403 → security_logs ACCESS_DENIED (без деталей объекта).
  G10. R-13-035: audit retention — operational удаляется, критические НЕ удаляются.
  G11. R-13-056/058: backup encryption (Fernet, default OFF) + DR-restore
      (decrypt → sha verify → SQLite integrity) в изолированном контуре.
  G12. R-13-019: file upload security — контент-vs-расширение (fake pdf → 422).
  G13. R-13-067/069/071: org AI-policy в security settings (allow_external_ai=false
      по умолчанию = Private AI only; AI budget org-level уже применяется биллингом —
      стык верифицируется чтением настроек).

Tenant isolation (кросс-организация) многократно покрыт существующими наборами
(e2e_p1_7 §7, regression_p0_integrity S2, gap082) — здесь дополняется same-org
проверками видимости. R-13-031/059/065/076 — документируются (SECURITY_POSTURE /
INCIDENT_RESPONSE / SECURITY_DOD), кодовых изменений не требуют.

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/w14_block_g_security.py
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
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

# --- G11 (R-13-056): backup/maintenance-поверхность — ОБЯЗАТЕЛЬНАЯ изоляция (SIH-1/2)
# Собственный корень теста (перекрывает инъекцию харнесса), env ДО импорта app.*
_TEST_ROOT = Path(tempfile.mkdtemp(prefix="mc-w14g-iso-"))
os.environ["MC_STORAGE_DIR"] = str(_TEST_ROOT / "storage")
os.environ["MC_BACKUP_OFFSITE_DIR"] = str(_TEST_ROOT / "offsite")
sys.path.insert(0, str(BACKEND_DIR / "tests"))
from storage_isolation import require_isolated_storage  # noqa: E402

require_isolated_storage(root=_TEST_ROOT, purpose="w14_block_g_security")

TAG = "W14G"
_G5_VIEWER: dict = {}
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


def wait_for(fn, timeout: float = 30.0, interval: float = 0.5):
    deadline = time.monotonic() + timeout
    last = fn()
    while not last and time.monotonic() < deadline:
        time.sleep(interval)
        last = fn()
    return last


def smoke_ids() -> tuple[str, str]:
    rows = db_rows(
        "SELECT om.organization_id, u.id FROM organization_members om "
        "JOIN users u ON u.id = om.user_id WHERE u.email = 'smoke@modulcontrol.ru'")
    if not rows:
        raise SystemExit("SMOKE-организация не найдена в изолированной БД")
    return rows[0][0], rows[0][1]


def security_events(event_type: str, limit: int = 20) -> list[tuple]:
    return db_rows(
        "SELECT id, event_type, details, user_id FROM security_logs "
        "WHERE event_type = ? ORDER BY created_at DESC LIMIT ?", (event_type, limit))


def make_old_token(org_id: str, user_id: str) -> str:
    """Токен с iat 2 часа назад (exp в будущем) — тем же секретом, что у бэкенда."""
    import jwt

    from app.core.config import settings as app_settings

    now = int(time.time())
    return jwt.encode(
        {"sub": user_id, "org": org_id, "typ": "access", "iss": "modulcontrol",
         "iat": now - 7200, "exp": now + 1800},
        app_settings.jwt_secret, algorithm=app_settings.jwt_algorithm)


# ----------------------------------------------------------------- G1
def g1_auth_types(api: Api) -> None:
    print("\n▶ G1. R-13-006: типы аутентификации")
    st, body = api.try_req("POST", "/auth/login",
                           {"email": "smoke@modulcontrol.ru", "password": "smoke-modul-2026"})
    check("G1.1 Email+Password: login → 200 + access/refresh", st == 200
          and (body.get("data") or {}).get("access_token"), f"st={st}")
    st, body = api.try_req("POST", "/auth/mfa/enroll")
    data = body.get("data") or {}
    check("G1.2 MFA TOTP: enroll → secret + otpauth_url (otpauth://totp)",
          st == 200 and data.get("secret") and str(data.get("otpauth_url", "")).startswith("otpauth://"),
          f"st={st}")
    st, body = api.try_req("GET", "/api-keys")
    check("G1.3 API Keys: список ключей (скоуп-модель) доступен admin.users", st == 200, f"st={st}")
    # Service Accounts = API-принципалы (actor_type=API) — верифицируется в G9 (403-журнал);
    # здесь — архитектурный факт создания ключа с пользовательскими скоупами.
    st, body = api.try_req("POST", "/api-keys", {"name": f"w14g-svc-{TAG}", "scopes": ["project.read"]})
    key_body = body.get("data") or {}
    check("G1.4 Service Account (API key): создание 200, ключ/скоупы, префикс mc_",
          st == 200 and str(key_body.get("key", "")).startswith("mc_") and key_body.get("scopes") == ["project.read"],
          f"st={st}")
    # OAuth/OIDC — адаптерная заготовка с честным статусом
    from app.services.sso_adapter import OAuthOidcAdapter, SsoNotConfigured

    adapter = OAuthOidcAdapter({"sso": {"enabled": True, "issuer": "https://example.test",
                                        "client_id": "cid"}})
    try:
        adapter.exchange_code("code", "http://localhost/cb")
        raised = ""
    except NotImplementedError as exc:
        raised = str(exc)
    except SsoNotConfigured:
        raised = "sso-not-configured"
    check("G1.5 OAuth/OIDC: adapter-no-creds (fail-closed NotImplementedError, без имитации)",
          "adapter-no-creds" in raised, f"raised={raised[:80]}")
    try:
        OAuthOidcAdapter({}).authorize_url("x", "y")
        not_configured = False
    except SsoNotConfigured:
        not_configured = True
    check("G1.6 SSO без настроек → SsoNotConfigured (fail-closed)", not_configured)
    st, body = api.try_req("POST", "/auth/login", {"email": "smoke@modulcontrol.ru", "password": "wrong-pass"})
    check("G1.7 неверный пароль → 401 (EMAIL+Password fail-closed)", st == 401, f"st={st}")


# ----------------------------------------------------------------- G2
def g2_sessions() -> None:
    print("\n▶ G2. R-13-008: сессии/токены — ротация, отзыв, device tracking")
    plain = Api()
    st, body = plain.try_req("POST", "/auth/login",
                             {"email": "smoke@modulcontrol.ru", "password": "smoke-modul-2026"})
    data = body.get("data") or {}
    refresh1 = data.get("refresh_token", "")
    check("G2.1 login → refresh_token с jti (ротация возможна)", bool(refresh1))
    st, body = plain.try_req("POST", "/auth/refresh", {"refresh_token": refresh1})
    new_refresh = (body.get("data") or {}).get("refresh_token", "")
    check("G2.2 refresh → новая пара (200)", st == 200 and bool(new_refresh), f"st={st}")
    st, _ = plain.try_req("POST", "/auth/refresh", {"refresh_token": refresh1})
    check("G2.3 ПОВТОР старого refresh → 401 (ротация реально отзывает jti)", st == 401, f"st={st}")
    authed = Api((body.get("data") or {}).get("access_token", ""))
    st, body = authed.try_req("GET", "/auth/sessions")
    sessions = body.get("data") or []
    check("G2.4 device tracking: GET /auth/sessions показывает активную сессию (device/ip)",
          st == 200 and len(sessions) >= 1 and sessions[0].get("device"), f"st={st} sessions={len(sessions)}")
    check("G2.5 в реестре не утекает полный jti (маскирование 16 симв.)",
          all(len(str(s.get("jti", ""))) <= 16 for s in sessions))
    tracked_jti = sessions[0].get("jti") if sessions else None
    st, _ = authed.try_req("POST", "/auth/logout", {"refresh_token": new_refresh})
    check("G2.6 logout → 200 (revocation)", st == 200)
    st, _ = plain.try_req("POST", "/auth/refresh", {"refresh_token": new_refresh})
    check("G2.7 refresh после logout → 401 (revocation list, персистентен)", st == 401, f"st={st}")
    st, body = authed.try_req("GET", "/auth/sessions")
    left = body.get("data") or []
    check("G2.8 отозванная сессия исчезла из реестра (process-local, честный статус)",
          st == 200 and all(s.get("jti") != tracked_jti for s in left), f"st={st} left={len(left)}")


# ----------------------------------------------------------------- G3
def g3_reauth(api: Api, org_id: str, user_id: str) -> None:
    print("\n▶ G3. R-13-010: re-auth для критических операций")
    st, body = api.try_req("GET", "/admin/security/settings")
    check("G3.1 GET /admin/security/settings → эффективные настройки + overrides",
          st == 200 and isinstance((body.get("data") or {}).get("settings"), dict), f"st={st}")
    old = make_old_token(org_id, user_id)
    stale_api = Api(old)
    st, body = stale_api.try_req("PATCH", "/admin/security/settings", {"security": {"mfa_required": False}})
    code = (body.get("error") or {}).get("code", "")
    check("G3.2 PATCH security-settings старым токеном (iat 2ч) → 403 REAUTH_REQUIRED",
          st == 403 and code == "REAUTH_REQUIRED", f"st={st} code={code}")
    st, body = api.try_req("POST", "/auth/reauth", {"password": "smoke-modul-2026"})
    fresh = (body.get("data") or {}).get("access_token", "")
    check("G3.3 POST /auth/reauth (пароль) → свежий access_token", st == 200 and bool(fresh), f"st={st}")
    st, body = api.try_req("POST", "/auth/reauth", {"password": "not-the-password"})
    check("G3.4 reauth с неверным паролем → 401", st == 401, f"st={st}")
    st, body = stale_api.try_req("POST", "/api-keys", {"name": "w14g-stale", "scopes": []})
    code = (body.get("error") or {}).get("code", "")
    check("G3.5 ротация ключей (POST /api-keys) старым токеном → 403 REAUTH_REQUIRED",
          st == 403 and code == "REAUTH_REQUIRED", f"st={st} code={code}")
    reauthed = Api(fresh)
    st, body = reauthed.try_req("POST", "/api-keys", {"name": f"w14g-after-reauth", "scopes": []})
    check("G3.6 после reauth ротация ключей проходит (200)", st == 200, f"st={st} body={str(body)[:100]}")
    if st == 200:
        reauthed.try_req("DELETE", f"/api-keys/{(body.get('data') or {}).get('id')}")


# ----------------------------------------------------------------- G4
def g4_security_settings(api: Api):
    print("\n▶ G4. R-13-061: org security settings + применение")
    st, body = api.try_req("PATCH", "/admin/security/settings",
                           {"security": {"password_policy": {"min_length": 12, "require_digit": True,
                                                             "require_upper": True}}})
    check("G4.1 PATCH password_policy → 200 (merge в settings JSON)", st == 200, f"st={st}")
    st, body = api.try_req("GET", "/roles")
    roles = body.get("data") or []
    viewer = next((r for r in roles if r.get("name") == "VIEWER"), None)
    check("G4.2 системная роль VIEWER найдена (project.read без finance.read/admin.*)", bool(viewer),
          f"roles={[r.get('name') for r in roles][:8]}")
    if not viewer:
        return
    uname = f"w14gviewer{int(time.time()) % 100000}"
    st, body = api.try_req("POST", "/users", {"username": uname, "password": "weak", "role_id": viewer["id"]})
    check("G4.3 создание сотрудника со слабым паролем → 422 (политика применена)", st == 422, f"st={st}")
    st, body = api.try_req("POST", "/users", {"username": uname, "password": "WeakPass12345",
                                                    "role_id": viewer["id"]})
    check("G4.4 сильный пароль по политике → 200 (+company_code для employee-login)",
          st == 200 and (body.get("data") or {}).get("company_code"), f"st={st}")
    user_id = (body.get("data") or {}).get("id")
    company_code = (body.get("data") or {}).get("company_code", "")
    st, body = api.try_req("PATCH", f"/users/{user_id}", {"password": "short12"})
    check("G4.5 смена пароля ниже политики → 422", st == 422, f"st={st}")
    # mfa_required
    api.try_req("PATCH", "/admin/security/settings", {"security": {"mfa_required": True}})
    st, body = api.try_req("POST", "/auth/employee-login",
                           {"company_code": company_code, "login": uname, "password": "WeakPass12345"})
    code = (body.get("error") or {}).get("code", "")
    check("G4.6 mfa_required=true → вход без MFA запрещён (403 MFA_REQUIRED)",
          st == 403 and code == "MFA_REQUIRED", f"st={st} code={code}")
    api.try_req("PATCH", "/admin/security/settings", {"security": {"mfa_required": False}})
    st, body = api.try_req("POST", "/auth/employee-login",
                           {"company_code": company_code, "login": uname, "password": "WeakPass12345"})
    check("G4.7 после снятия требования — вход работает (200)", st == 200, f"st={st}")
    # ip_allowlist — применение + разблокировка через settings JSON (тестовый контур)
    api.try_req("PATCH", "/admin/security/settings", {"security": {"ip_allowlist": ["203.0.113.0/24"]}})
    st, body = api.try_req("GET", "/quotes?page_size=1")
    code = (body.get("error") or {}).get("code", "")
    check("G4.8 ip_allowlist (не наш IP) → 403 IP_NOT_ALLOWED", st == 403 and code == "IP_NOT_ALLOWED",
          f"st={st} code={code}")
    check("G4.9 IP-блок журналируется (security_logs IP_BLOCKED)",
          wait_for(lambda: len(security_events("IP_BLOCKED")) > 0))
    org_id, _ = smoke_ids()
    row = db_rows("SELECT settings FROM organizations WHERE id = ?", (org_id,))
    org_settings = json.loads(row[0][0] or "{}") if row else {}
    org_settings.setdefault("security", {})["ip_allowlist"] = []
    db_exec("UPDATE organizations SET settings = ? WHERE id = ?", (json.dumps(org_settings), org_id))
    st, body = api.try_req("GET", "/quotes?page_size=1")
    check("G4.10 снятие ограничения → доступ восстановлен (200)", st == 200, f"st={st}")
    # session_timeout
    api.try_req("PATCH", "/admin/security/settings", {"security": {"session_timeout_minutes": 1}})
    stale = Api(make_old_token(org_id, _smoke_user_id()))
    st, _ = stale.try_req("GET", "/quotes?page_size=1")
    check("G4.11 session_timeout=1мин: токен с iat 2ч назад → 401 (политика сессии)",
          st == 401, f"st={st}")
    # разблокировка: свежий логин (iat=now проходит окно) → снять timeout
    st, body = Api().try_req("POST", "/auth/login",
                             {"email": "smoke@modulcontrol.ru", "password": "smoke-modul-2026"})
    fresh_api = Api((body.get("data") or {}).get("access_token", ""))
    st, body = fresh_api.try_req("PATCH", "/admin/security/settings",
                                 {"security": {"session_timeout_minutes": 0}})
    check("G4.12 timeout снят свежей сессией (вход не заблокирован навсегда)", st == 200, f"st={st}")
    st, body = fresh_api.try_req("PATCH", "/admin/security/settings",
                                 {"security": {"unknown_key": 1}})
    check("G4.13 неизвестные ключи настроек отклоняются (whitelist, 422)", st == 422, f"st={st}")
    st, body = fresh_api.try_req("PATCH", "/admin/security/settings",
                                 {"security": {"ai": {"allow_external_ai": False,
                                                      "blocked_models": ["gpt-x-unsafe"]}}})
    check("G4.14 R-13-069/071: org AI-policy сохраняется (allow_external_ai=false = Private AI default)",
          st == 200 and (body.get("data") or {}).get("settings", {}).get("ai", {}).get("allow_external_ai") is False,
          f"st={st}")
    return fresh_api


def _smoke_user_id() -> str:
    rows = db_rows("SELECT id FROM users WHERE email='smoke@modulcontrol.ru'")
    return rows[0][0]


# ----------------------------------------------------------------- G5
def g5_abac_visibility(api: Api) -> None:
    print("\n▶ G5. R-13-013/015: ABAC + Project.visibility")
    st, body = api.try_req("GET", "/roles")
    roles = body.get("data") or []
    viewer = next((r for r in roles if r.get("name") == "VIEWER"), None)
    assert viewer, "VIEWER не найден"
    uname = f"w14gabac{int(time.time()) % 100000}"
    st, body = api.try_req("POST", "/users", {"username": uname, "password": "AbacPass1234",
                                                    "role_id": viewer["id"]})
    company_code = (body.get("data") or {}).get("company_code", "")
    st, body = api.try_req("POST", "/auth/employee-login",
                           {"company_code": company_code, "login": uname, "password": "AbacPass1234"})
    viewer_token = (body.get("data") or {}).get("access_token", "")
    viewer_api = Api(viewer_token)
    check("G5.1 второй участник организации (VIEWER) создан и вошёл", st == 200 and viewer_token, f"st={st}")
    global _G5_VIEWER
    _G5_VIEWER = {"login": uname, "password": "AbacPass1234"}
    # PRIVATE-проект (owner = PM? PM не назначен → виден только org-admin)
    st, body = api.try_req("POST", "/projects", {"name": f"W14G PRIVATE {TAG}", "visibility": "PRIVATE"})
    priv = (body.get("data") or {})
    check("G5.2 owner создаёт PRIVATE-проект (visibility принимается)", st == 200
          and priv.get("visibility") == "PRIVATE", f"st={st} {str(body)[:120]}")
    st, body = viewer_api.try_req("GET", f"/projects/{priv.get('id')}")
    check("G5.3 VIEWER читает чужой PRIVATE-проект → 404 (не раскрываем существование)",
          st == 404, f"st={st}")
    st, body = viewer_api.try_req("GET", "/projects?page_size=100")
    ids = [p.get("id") for p in (body.get("data") or [])]
    check("G5.4 PRIVATE-проект отсутствует в списке VIEWER'а (фильтр списка)", priv.get("id") not in ids,
          f"в списке: {len(ids)} проектов")
    st, body = api.try_req("GET", f"/projects/{priv.get('id')}")
    check("G5.5 owner (org-admin) видит PRIVATE-проект (200)", st == 200, f"st={st}")
    st, body = api.try_req("POST", "/issues", {"project_id": priv.get("id"), "type": "OTHER",
                                               "severity": "LOW", "title": "W14G private issue"})
    issue = (body.get("data") or {})
    check("G5.6 issue в PRIVATE-проекте создан owner'ом", st == 200 and issue.get("id"), f"st={st}")
    st, _ = viewer_api.try_req("GET", f"/issues/{issue.get('id')}")
    check("G5.7 наследование видимости: issue приватного проекта → 404 для VIEWER", st == 404, f"st={st}")
    st, body = api.try_req("PATCH", f"/projects/{priv.get('id')}", {"visibility": "ORGANIZATION"})
    check("G5.8 owner переводит проект в ORGANIZATION", st == 200, f"st={st}")
    st, _ = viewer_api.try_req("GET", f"/issues/{issue.get('id')}")
    check("G5.9 после снятия ограничений issue доступен (200)", st == 200, f"st={st}")
    check("G5.10 отказ ABAC журналируется (security_logs ABAC_DENIED, без ID объекта)",
          wait_for(lambda: len(security_events("ABAC_DENIED")) > 0))
    if security_events("ABAC_DENIED"):
        details = security_events("ABAC_DENIED")[0][2]
        check("G5.11 ABAC_DENIED не содержит деталей объекта (только action/resource_type)",
              "title" not in str(details) and priv.get("id", "—") not in str(details), f"details={details}")


# ----------------------------------------------------------------- G6
def g6_sensitive(api: Api) -> None:
    print("\n▶ G6. R-13-016: классификация чувствительных данных")
    st, body = api.try_req("POST", "/projects",
                           {"name": f"W14G SENSITIVE {TAG}", "planned_cost": 777.0, "planned_margin": 111.0})
    proj = body.get("data") or {}
    check("G6.1 owner (finance.read) видит planned_cost/planned_margin",
          st == 200 and proj.get("planned_cost") == 777.0 and proj.get("planned_margin") == 111.0,
          f"st={st} {str(body)[:140]}")
    st, body = api.try_req("GET", "/roles")
    roles = body.get("data") or []
    # ВАЖНО: VIEWER в этой системе включает finance.read (демо-режим, read-only все контуры)
    # → для маскирования берём ENGINEER (project.read, БЕЗ finance.read)
    viewer = next((r for r in roles if r.get("name") == "ENGINEER"), None)
    check("G6.1b роль ENGINEER найдена (project.read без finance.read)", bool(viewer),
          f"roles={[r.get('name') for r in roles][:8]}")
    uname = f"w14gsens{int(time.time()) % 100000}"
    st, body = api.try_req("POST", "/users", {"username": uname, "password": "SensPass1234",
                                                    "role_id": viewer["id"]})
    company_code = (body.get("data") or {}).get("company_code", "")
    st, body = api.try_req("POST", "/auth/employee-login",
                           {"company_code": company_code, "login": uname, "password": "SensPass1234"})
    viewer_api = Api((body.get("data") or {}).get("access_token", ""))
    st, body = viewer_api.try_req("GET", f"/projects/{proj.get('id')}")
    data = body.get("data") or {}
    check("G6.2 без finance.read: planned_cost/planned_margin скрыты в карточке",
          st == 200 and "planned_cost" not in data and "planned_margin" not in data,
          f"st={st} keys={sorted(data.keys())[:14]}")
    st, body = viewer_api.try_req("GET", "/projects?page_size=5")
    leaked = [item for item in (body.get("data") or []) if "planned_cost" in item or "planned_margin" in item]
    check("G6.3 в списке тоже скрыты (ни одной утечки на странице)", not leaked, f"leaked={len(leaked)}")
    # запись RESTRICTED без права — поле не изменяется
    st, body = api.try_req("GET", "/roles")
    roles = body.get("data") or []
    st, body = api.try_req("POST", "/roles",
                           {"name": f"W14G_NOFIN_{int(time.time()) % 100000}",
                            "permissions": ["project.read", "project.update"],
                            "description": "block G: update без finance.read"})
    custom_role = (body.get("data") or {}).get("id")
    check("G6.4 кастомная роль project.update без finance.read создана", st == 200 and custom_role,
          f"st={st} {str(body)[:100]}")
    if custom_role:
        uname2 = f"w14gwr{int(time.time()) % 100000}"
        st, body = api.try_req("POST", "/users", {"username": uname2, "password": "WrPass123456",
                                                        "role_id": custom_role})
        company_code2 = (body.get("data") or {}).get("company_code", "")
        st, body = api.try_req("POST", "/auth/employee-login",
                               {"company_code": company_code2, "login": uname2, "password": "WrPass123456"})
        wr_api = Api((body.get("data") or {}).get("access_token", ""))
        st, body = wr_api.try_req("PATCH", f"/projects/{proj.get('id')}",
                                  {"planned_cost": 9999.0, "name": "W14G renamed ok"})
        st2, body2 = api.try_req("GET", f"/projects/{proj.get('id')}")
        check("G6.5 запись planned_cost без finance.read отклоняется (поле не изменилось, имя изменилось)",
              st == 200 and (body2.get("data") or {}).get("planned_cost") == 777.0
              and (body2.get("data") or {}).get("name") == "W14G renamed ok",
              f"st={st} planned_cost={(body2.get('data') or {}).get('planned_cost')}")


# ----------------------------------------------------------------- G7
def g7_concurrency(api: Api) -> None:
    print("\n▶ G7. R-13-052: optimistic concurrency (expected_updated_at → 409)")
    st, body = api.try_req("POST", "/projects", {"name": f"W14G OCC {TAG}"})
    proj = body.get("data") or {}
    st, body = api.try_req("GET", f"/projects/{proj.get('id')}")
    updated_at = (body.get("data") or {}).get("updated_at")
    check("G7.1 project отдаёт updated_at (токен версии, без миграций)", bool(updated_at), f"{updated_at}")
    stale = "2000-01-01T00:00:00" if "2000" not in str(updated_at) else "2001-01-01T00:00:00"
    st, body = api.try_req("PATCH", f"/projects/{proj.get('id')}",
                           {"name": "W14G stale", "expected_updated_at": stale})
    code = (body.get("error") or {}).get("code", "")
    check("G7.2 PATCH с устаревшим expected_updated_at → 409 VERSION_CONFLICT",
          st == 409 and code == "VERSION_CONFLICT", f"st={st} code={code}")
    st, body = api.try_req("PATCH", f"/projects/{proj.get('id')}",
                           {"name": "W14G fresh", "expected_updated_at": updated_at})
    check("G7.3 PATCH с актуальным токеном → 200", st == 200, f"st={st}")
    # quote
    st, body = api.try_req("POST", "/quotes", {"title": f"W14G OCC quote {TAG}"})
    quote = body.get("data") or {}
    st, body = api.try_req("GET", f"/quotes/{quote.get('id')}")
    q_updated = (body.get("data") or {}).get("updated_at")
    st, body = api.try_req("PATCH", f"/quotes/{quote.get('id')}",
                           {"title": "stale", "expected_updated_at": "2000-01-01T00:00:00"})
    code = (body.get("error") or {}).get("code", "")
    check("G7.4 quote: устаревший токен → 409 VERSION_CONFLICT", st == 409 and code == "VERSION_CONFLICT",
          f"st={st} code={code}")
    st, body = api.try_req("PATCH", f"/quotes/{quote.get('id')}",
                           {"title": "W14G fresh quote", "expected_updated_at": q_updated})
    check("G7.5 quote: актуальный токен → 200", st == 200, f"st={st}")
    # issue (updated_at из БД — без раскрытия в payload)
    st, body = api.try_req("POST", "/issues", {"project_id": proj.get("id"), "type": "OTHER",
                                               "severity": "LOW", "title": "W14G occ issue"})
    issue = (body.get("data") or {})
    rows = db_rows("SELECT updated_at FROM issues WHERE id = ?", (issue.get("id"),))
    i_updated = str(rows[0][0]).replace(" ", "T") if rows else ""
    st, body = api.try_req("PATCH", f"/issues/{issue.get('id')}",
                           {"title": "stale issue", "expected_updated_at": "2000-01-01T00:00:00"})
    code = (body.get("error") or {}).get("code", "")
    check("G7.6 issue: устаревший токен → 409 VERSION_CONFLICT", st == 409 and code == "VERSION_CONFLICT",
          f"st={st} code={code}")
    st, body = api.try_req("PATCH", f"/issues/{issue.get('id')}",
                           {"title": "W14G fresh issue", "expected_updated_at": i_updated})
    check("G7.7 issue: актуальный токен → 200", st == 200, f"st={st}")


# ----------------------------------------------------------------- G8
def g8_alerts(api: Api) -> None:
    print("\n▶ G8. R-13-060: security alerts (multiple failed logins + scan)")
    st, body = api.try_req("PATCH", "/admin/security/settings",
                           {"security": {"alert_thresholds": {"failed_logins": 2}, "alert_window_minutes": 60}})
    check("G8.1 порог алертов понижен (org settings)", st == 200, f"st={st}")
    plain = Api()
    for _ in range(3):
        plain.try_req("POST", "/auth/login", {"email": "smoke@modulcontrol.ru", "password": "definitely-wrong"})
    check("G8.2 on-event детектор: SECURITY_ALERT MULTIPLE_FAILED_LOGINS в security_logs",
          wait_for(lambda: any("MULTIPLE_FAILED_LOGINS" in str(r[2] or "") for r in security_events("SECURITY_ALERT"))))
    st, body = api.try_req("GET", "/admin/security/alerts")
    alerts = body.get("data") or []
    types = [str((a.get("details") or {}).get("alert_type")) for a in alerts]
    check("G8.3 GET /admin/security/alerts показывает алерт", st == 200 and "MULTIPLE_FAILED_LOGINS" in types,
          f"types={types}")
    check("G8.4 дедупликация: не более одного алерта типа на окно",
          types.count("MULTIPLE_FAILED_LOGINS") <= 1, f"types={types}")
    st, body = api.try_req("POST", "/admin/security/alerts/scan")
    raised = (body.get("data") or {}).get("raised") or []
    check("G8.5 POST scan отрабатывает (детектор по 5 классам: failed logins/export/download/escalation/AI)",
          st == 200 and isinstance(raised, list), f"st={st} raised={raised}")
    api.try_req("PATCH", "/admin/security/settings",
                {"security": {"alert_thresholds": {"failed_logins": 5}, "alert_window_minutes": 15}})


# ----------------------------------------------------------------- G9
def g9_access_denied() -> None:
    print("\n▶ G9. R-13-037: каждый ACCESS_DENIED → security log (без утечки деталей)")
    viewer_creds = _G5_VIEWER or {"login": _any_viewer_login(), "password": "AbacPass1234"}
    st, body = Api().try_req("POST", "/auth/employee-login",
                             {"company_code": _company_code(), "login": viewer_creds["login"],
                             "password": viewer_creds["password"]})
    token = (body.get("data") or {}).get("access_token", "")
    if not token:
        check("G9.0 VIEWER-сессия для проверки 403", False, f"st={st} body={str(body)[:100]}")
        return
    viewer_api = Api(token)
    st, body = viewer_api.try_req("GET", "/users")
    check("G9.1 VIEWER → GET /admin/users → 403 (RBAC)", st == 403, f"st={st}")
    ok_logged = wait_for(lambda: len(security_events("ACCESS_DENIED")) > 0)
    check("G9.2 403 → security_logs ACCESS_DENIED записан middleware", ok_logged)
    if ok_logged:
        rows = security_events("ACCESS_DENIED")
        details = str(rows[0][2])
        check("G9.3 в записи нет ID объектов/деталей (только route/method/request_id)",
              "first_name" not in details and "password" not in details, f"details={details[:160]}")


def _company_code() -> str:
    org_id, _ = smoke_ids()
    rows = db_rows("SELECT org_code FROM organizations WHERE id = ?", (org_id,))
    return rows[0][0] or ""


def _any_viewer_login() -> str:
    org_id, _ = smoke_ids()
    rows = db_rows(
        "SELECT u.username FROM users u JOIN organization_members om ON om.user_id = u.id "
        "JOIN user_roles ur ON ur.user_id = u.id AND ur.organization_id = om.organization_id "
        "JOIN roles r ON r.id = ur.role_id AND r.name = 'VIEWER' WHERE om.organization_id = ? "
        "ORDER BY u.created_at DESC LIMIT 1", (org_id,))
    return rows[0][0] if rows and rows[0][0] else ""


# ----------------------------------------------------------------- G10
def g10_retention(api: Api, org_id: str) -> None:
    print("\n▶ G10. R-13-035: audit retention (критические не удаляются)")
    api.try_req("PATCH", "/admin/security/settings",
                {"security": {"audit_retention_days": 365, "audit_critical_keep_days": 0}})
    old_ts = "2020-01-01 00:00:00"
    op_id, crit_id, s_op_id, s_crit_id = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    db_exec("INSERT INTO audit_logs (id, organization_id, actor_type, entity_type, entity_id, action, "
            "source, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (op_id, org_id, "USER", "project", str(uuid.uuid4()), "UPDATE", "WEB_UI", old_ts))
    db_exec("INSERT INTO audit_logs (id, organization_id, actor_type, entity_type, entity_id, action, "
            "source, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (crit_id, org_id, "USER", "project", str(uuid.uuid4()), "CREATE", "WEB_UI", old_ts))
    db_exec("INSERT INTO security_logs (id, organization_id, event_type, details, created_at) "
            "VALUES (?,?,?,?,?)", (s_op_id, org_id, "LOGIN", "{}", old_ts))
    db_exec("INSERT INTO security_logs (id, organization_id, event_type, details, created_at) "
            "VALUES (?,?,?,?,?)", (s_crit_id, org_id, "LOGIN_FAILED", "{}", old_ts))
    st, body = api.try_req("POST", "/admin/security/retention/apply", {"dry_run": True})
    d = body.get("data") or {}
    check("G10.1 dry_run: operational к удалению = 1, критические = 0, security operational = 1",
          st == 200 and d.get("audit_operational_deleted") == 1 and d.get("audit_critical_deleted") == 0
          and d.get("security_operational_deleted") == 1, f"{d}")
    st, body = api.try_req("POST", "/admin/security/retention/apply", {"dry_run": False})
    d = body.get("data") or {}
    left_op = db_rows("SELECT COUNT(*) FROM audit_logs WHERE id = ?", (op_id,))[0][0]
    left_crit = db_rows("SELECT COUNT(*) FROM audit_logs WHERE id = ?", (crit_id,))[0][0]
    left_sop = db_rows("SELECT COUNT(*) FROM security_logs WHERE id = ?", (s_op_id,))[0][0]
    left_scrit = db_rows("SELECT COUNT(*) FROM security_logs WHERE id = ?", (s_crit_id,))[0][0]
    check("G10.2 apply: operational audit удалён (5 лет), критический CREATE остался",
          left_op == 0 and left_crit == 1, f"op={left_op} crit={left_crit}")
    check("G10.3 security_logs: LOGIN удалён, LOGIN_FAILED (критический) остался",
          left_sop == 0 and left_scrit == 1, f"login={left_sop} login_failed={left_scrit}")
    st, body = api.try_req("GET", "/admin/security/settings")
    eff = (body.get("data") or {}).get("settings") or {}
    check("G10.4 retention-политика читается из org settings (org policy + legal)",
          eff.get("audit_retention_days") == 365 and eff.get("audit_critical_keep_days") == 0,
          f"ret={eff.get('audit_retention_days')}")
    api.try_req("PATCH", "/admin/security/settings",
                {"security": {"audit_retention_days": 0}})


# ----------------------------------------------------------------- G11
def g11_backup_encryption_dr() -> None:
    print("\n▶ G11. R-13-056/058: backup encryption (default OFF) + DR restore")
    from cryptography.fernet import Fernet

    from app.services import maintenance_service

    # 1) default OFF — plaintext-конвейер не изменён (совместимость W13-конвейера)
    r_plain = maintenance_service.create_full_backup("w14g-plain")
    plain_dir = Path(r_plain["dir"])
    check("G11.1 default OFF: database.db plaintext существует, encrypted=False",
          r_plain.get("encrypted") is False and (plain_dir / "database.db").exists(),
          f"{ {k: r_plain.get(k) for k in ('encrypted', 'db_bytes')} }")
    # 2) шифрование включено (Fernet, ключ вне кода)
    key = Fernet.generate_key().decode()
    r_enc = maintenance_service.create_full_backup("w14g-encrypted", encryption_key=key)
    enc_dir = Path(r_enc["dir"])
    manifest = json.loads((enc_dir / "manifest.json").read_text(encoding="utf-8"))
    check("G11.2 R-13-056: encryption.enabled=true в манифесте, артефакты .enc",
          manifest.get("encryption", {}).get("enabled") is True
          and (enc_dir / "database.db.enc").exists() and (enc_dir / "storage.tar.gz.enc").exists(),
          f"manifest.encryption={manifest.get('encryption')}")
    check("G11.3 plaintext НЕ остаётся рядом с шифртекстом (database.db/storage.tar.gz удалены)",
          not (enc_dir / "database.db").exists() and not (enc_dir / "storage.tar.gz").exists())
    check("G11.4 манифест содержит sha256 шифртекста (integrity на restore-шаге)",
          len(str(manifest.get("database", {}).get("sha256", ""))) == 64, "")
    try:
        maintenance_service.decrypt_full_backup(enc_dir, _TEST_ROOT / "restore-wrong",
                                                encryption_key=Fernet.generate_key().decode())
        wrong_failed = False
    except RuntimeError:
        wrong_failed = True
    check("G11.5 неверный ключ → fail-closed RuntimeError (данные не выдаются)", wrong_failed)
    restore = maintenance_service.decrypt_full_backup(enc_dir, _TEST_ROOT / "restore-dr",
                                                      encryption_key=key)
    check("G11.6 R-13-058 DR: decrypt_full_backup → sha256 БД и storage сходятся с манифестом",
          restore["verified"].get("database") is True and restore["verified"].get("storage") is True,
          f"{restore['verified']}")
    import sqlite3

    con = sqlite3.connect(str(_TEST_ROOT / "restore-dr" / "database.db"))
    integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
    tables = con.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
    con.close()
    check("G11.7 восстановленная БД: integrity_check=ok, таблиц > 50 (проверенная копия)",
          integrity == "ok" and tables > 50, f"integrity={integrity} tables={tables}")
    check("G11.8 retention признаёт зашифрованный бэкап верифицированным (sha шифртекста)",
          maintenance_service._full_backup_is_verified(enc_dir), "")
    check("G11.9 изолированный контур G: backup/restore не коснулись живого контура",
          str(restore["target"]).startswith(str(_TEST_ROOT)), f"{restore['target']}")


# ----------------------------------------------------------------- G12
def g12_upload_security(api: Api) -> None:
    print("\n▶ G12. R-13-019: file upload security (MIME/магические байты/hash)")
    fake = ("not-a-real-pdf " * 64).encode()
    resp = api.http.post("/documents/upload",
                         files={"file": ("w14g-fake.pdf", fake, "application/pdf")},
                         data={"document_type": "OTHER"})
    check("G12.1 подделка: .pdf без %PDF-магии → 422 (контент vs расширение)",
          resp.status_code == 422, f"st={resp.status_code}")
    real = b"%PDF-1.4\n" + b"1 0 obj<</Type/Catalog>>endobj\n" + b"%%EOF\n" + b"A" * 512
    resp = api.http.post("/documents/upload",
                         files={"file": ("w14g-real.pdf", real, "application/pdf")},
                         data={"document_type": "OTHER"})
    ok = resp.status_code == 200
    doc_id = (resp.json().get("data") or {}).get("id") if ok else None
    check("G12.2 валидный PDF принят (MIME whitelist + магия)", ok, f"st={resp.status_code}")
    if doc_id:
        row = db_rows("SELECT sha256, mime_type, file_size FROM document_versions WHERE document_id = ?",
                      (doc_id,))
        check("G12.3 sha256/mime/size зафиксированы при загрузке (не доверяем filename)",
              bool(row and row[0][0] and row[0][1] and (row[0][2] or 0) > 0), f"row={row}")


# ----------------------------------------------------------------- main
def main() -> int:
    print(f"=== W14 BLOCK G — безопасность ({TAG}) ===")
    print(f"backend: {BASE}\n db: {DB_PATH}\n iso root: {_TEST_ROOT}")
    plain = Api()
    token = register_or_login(plain)
    api = Api(token)
    org_id, user_id = smoke_ids()
    g1_auth_types(api)
    g2_sessions()
    g3_reauth(api, org_id, user_id)
    api = g4_security_settings(api) or Api(register_or_login(Api()))
    g5_abac_visibility(api)
    g6_sensitive(api)
    g7_concurrency(api)
    g8_alerts(api)
    g9_access_denied()
    g10_retention(api, org_id)
    g11_backup_encryption_dr()
    g12_upload_security(api)
    print("\n" + "=" * 72)
    print(f"ИТОГО Block G: проверок {CHECKS['n']}, не прошло {len(failures)}")
    for f in failures:
        print(f"  FAIL: {f}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
