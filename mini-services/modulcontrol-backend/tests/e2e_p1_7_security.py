#!/usr/bin/env python3
"""E2E (P1-7): SECURITY BLOCK — реальные негативные запросы (не «наличие middleware»).

Проверки:
  1. Production fail-fast: production + дефолтный JWT / без Fernet key /
     seed on / CORS "*" → RuntimeError при старте (конфигурация, не middleware);
  2. Fernet key отдельно от JWT secret: блоб, зашифрованный с MC_FERNET_KEY,
     не расшифровывается с другим ключом;
  3. Token в query отвергнут: GET /api/v1/quotes?access_token=... → 401
     (JWT принимается только в Authorization);
  4. Revocation: logout отзывает refresh → повторный refresh 401;
  5. SSE ticket: JWT в query для /realtime/stream не принимается; ticket
     одноразовый (повторное использование → 401);
  6. SSRF: webhook на 127.0.0.1/169.254.169.254/localhost → 422 (SSRF-защита);
  7. Object-level authorization: объект чужой организации → 404 (не 200/403-утечка);
  8. MIME/content validation: .pdf с не-PDF содержимым → 422 (магические байты).

Запуск: /home/z/.venv/bin/python3 tests/e2e_p1_7_security.py (нужен живой backend :3010)
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke"))
BACKEND_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, BACKEND_DIR)

# P1-7: конфигурация БД для импортов app.* — НЕ наследуем мусорный DATABASE_URL
# песочницы (в production fail-fast-тестах создаются собственные Settings)
os.environ["MC_DATABASE_URL"] = "sqlite+aiosqlite:///" + os.path.join(
    BACKEND_DIR, "data", "modulcontrol.db")

import datetime as dt  # noqa: E402

from smoke_common import Api, register_or_login  # noqa: E402

TAG = f"P17-{dt.datetime.now():%Y%m%d-%H%M%S}"
failures: list[str] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def config_production_fail_fast() -> None:
    print("\n▶ 1. Production fail-fast (конфигурация)")
    from app.core.config import Settings

    def make(**kw):
        base = {"environment": "production", "jwt_secret": "strong-secret-x",
                "fernet_key": "fernet-secret-y", "seed_demo_on_start": False,
                "cors_origins": "https://mc.example.com"}
        base.update(kw)
        return Settings(**base)

    ok_cfg = make()
    ok_cfg.validate_production_security()
    check("корректная production-конфигурация проходит", True)
    for name, kw in [
        ("дефолтный JWT", {"jwt_secret": "change-me-in-production-modulcontrol"}),
        ("нет отдельного Fernet key", {"fernet_key": ""}),
        ("demo seed включён", {"seed_demo_on_start": True}),
        ("CORS *", {"cors_origins": "*"}),
    ]:
        try:
            make(**kw).validate_production_security()
            check(f"production + {name} → fail-fast (RuntimeError)", False, "проверка не сработала")
        except RuntimeError:
            check(f"production + {name} → fail-fast (RuntimeError)", True)


def fernet_key_separation() -> None:
    print("\n▶ 2. Fernet key отдельный от JWT secret")
    from app.core.config import settings
    from app.services import connectors

    original_fernet, original_jwt = settings.fernet_key, settings.jwt_secret
    try:
        settings.fernet_key = "separate-fernet-key-for-p17"
        blob = connectors.encrypt_secret("webhook-secret-abc")
        check("шифрование с отдельным Fernet key работает",
              connectors.decrypt_secret(blob) == "webhook-secret-abc")
        settings.fernet_key = "другой-ключ-не-тот-что-шифровал"
        check("чужим Fernet key блоб не расшифровывается (пусто, не ошибка)",
              connectors.decrypt_secret(blob) == "")
    finally:
        settings.fernet_key, settings.jwt_secret = original_fernet, original_jwt


def main() -> int:
    plain = Api()
    token = register_or_login(plain)
    authed = Api(token)

    config_production_fail_fast()
    fernet_key_separation()

    print("\n▶ 3. Token в query отвергнут (только Authorization header)")
    st, _ = authed.try_req("GET", "/quotes?page_size=1")
    check("Authorization header работает (200)", st == 200, f"status={st}")
    # чистый клиент БЕЗ заголовка: только query-токен → обязан получить 401
    resp = plain.http.get("/quotes?page_size=1", params={"access_token": token})
    check("GET /quotes?access_token=... → 401 (token в query запрещён)", resp.status_code == 401,
          f"status={resp.status_code}")

    print("\n▶ 4. Revocation: logout отзывает refresh")
    login = authed.try_req("POST", "/auth/login",
                           {"email": "smoke@modulcontrol.ru", "password": "smoke-modul-2026"})
    refresh_token = (login[1].get("data") or {}).get("refresh_token", "")
    check("login возвращает refresh_token", bool(refresh_token))
    st, _ = authed.try_req("POST", "/auth/refresh", {"refresh_token": refresh_token})
    check("refresh до logout работает", st == 200, f"status={st}")
    authed.try_req("POST", "/auth/logout", {"refresh_token": refresh_token})
    st, body = authed.try_req("POST", "/auth/refresh", {"refresh_token": refresh_token})
    check("refresh после logout → 401 (сессия отозвана)", st == 401, f"status={st}, body={str(body)[:100]}")

    print("\n▶ 5. SSE ticket: одноразовый, JWT в query не принимается")
    st, body = authed.try_req("POST", "/realtime/ticket")
    ticket = (body.get("data") or {}).get("ticket", "")
    check("ticket выдаётся авторизованному", st == 200 and bool(ticket), f"status={st}")
    with authed.http.stream("GET", f"/realtime/stream?ticket={ticket}") as resp:
        first_frame = next(resp.iter_lines(), "")
        opened_ok = (resp.status_code == 200
                     and "text/event-stream" in resp.headers.get("content-type", ""))
    check("stream с ticket открывается (text/event-stream)", opened_ok,
          f"ct={resp.headers.get('content-type')}")
    check("первый кадр стрима получен (SSE живой)", bool(first_frame), repr(first_frame[:40]))
    resp2 = authed.http.get(f"/realtime/stream?ticket={ticket}")
    check("повторное использование ticket → 401 (одноразовость)", resp2.status_code == 401,
          f"status={resp2.status_code}")
    resp3 = authed.http.get("/realtime/stream")
    check("stream без ticket → 401", resp3.status_code == 401, f"status={resp3.status_code}")

    print("\n▶ 6. SSRF-защита webhook endpoints")
    for label, url in [("loopback 127.0.0.1", "http://127.0.0.1:9000/hook"),
                       ("link-local метаданные", "http://169.254.169.254/latest/meta-data"),
                       ("localhost по имени", "http://localhost:8080/hook")]:
        st, body = authed.try_req("POST", "/webhooks", {
            "name": f"{TAG} {label}", "url": url, "events": ["*"]})
        msg = str((body.get("error") or {}).get("message", ""))
        check(f"webhook на {label} → 422 (SSRF)", st == 422 and "SSRF" in msg,
              f"status={st}, msg={msg[:100]}")

    print("\n▶ 7. Object-level authorization: чужая организация не видит объект")
    quote = authed.data("POST", "/quotes", {"title": f"{TAG} КП чужой организации"})
    # P1-7: register с УНИКАЛЬНЫМ email создаёт НОВУЮ организацию (не логин в SMOKE-org)
    outsider = Api()
    out_email = f"p17-outsider-{dt.datetime.now():%H%M%S%f}@modulcontrol.ru"
    st_reg, body_reg = outsider.try_req("POST", "/auth/register", {
        "email": out_email, "password": "outsider-pass-2026", "first_name": "Out",
        "last_name": "Sider", "organization_name": f"{TAG} Чужая организация"})
    if st_reg != 200:  # гонка email — fallback на login
        st_reg, body_reg = outsider.try_req("POST", "/auth/login",
                                            {"email": out_email, "password": "outsider-pass-2026"})
    out_token = (body_reg.get("data") or {}).get("access_token", "")
    check("внешняя организация зарегистрирована", st_reg == 200 and bool(out_token),
          f"status={st_reg}")
    outsider.http.headers["Authorization"] = f"Bearer {out_token}"
    st, _ = outsider.try_req("GET", f"/quotes/{quote['id']}")
    check("объект другой организации → 404 (не 200)", st == 404, f"status={st}")
    st, _ = outsider.try_req("PATCH", f"/quotes/{quote['id']}", {"title": "взлом"})
    check("PATCH объекта чужой организации → 404", st == 404, f"status={st}")

    print("\n▶ 8. MIME/content validation: контент должен соответствовать формату")
    resp_pdf = authed.http.post("/documents/upload",
                                files={"file": ("fake.pdf", b"definitely not a pdf body", "application/pdf")})
    msg = str((resp_pdf.json() or {}).get("error", {}).get("message", ""))
    check(".pdf без %PDF- магии → 422", resp_pdf.status_code == 422 and "соответствует" in msg,
          f"status={resp_pdf.status_code}, msg={msg[:100]}")
    resp_exe = authed.http.post("/documents/upload",
                                files={"file": ("evil.pdf", b"MZ fake executable", "application/pdf")})
    check("исполняемый контент → 422", resp_exe.status_code == 422, f"status={resp_exe.status_code}")

    print("\n" + "=" * 72)
    if failures:
        for f in failures:
            print(f"  FAILED: {f}")
        print(f"ИТОГО P1-7: FAILED ({len(failures)})")
        return 1
    print("E2E P1-7: ALL CHECKS PASSED ✓")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
