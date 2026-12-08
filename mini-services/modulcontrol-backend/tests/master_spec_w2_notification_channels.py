#!/usr/bin/env python3
"""MASTER SPEC W2 — каналы уведомлений: EMAIL/TELEGRAM/WEBHOOK, H-5
(MASTER SPEC PROMPT 2; ТЗ 52 ч.1/ч.2, 6.43, 60 ч.1).

Пробел из карты: модель NotificationChannel существовала, но не использовалась
— канал был только in-app. Реализовано:
  - notify() ставит Job notification.deliver активным внешним каналам орг-ции
    (вне бизнес-транзакции; фильтр по categories канала);
  - воркер доставляет адаптерами (SMTP/Telegram Bot API/webhook с HMAC и
    SSRF-проверкой) и пишет ЧЕСТНЫЙ журнал NotificationDelivery:
    SENT / FAILED (ошибка) / SKIPPED (не настроено). Отсутствие credentials —
    НЕ успех (SKIPPED с причиной, внешняя зависимость видна);
  - API /notification-channels: CRUD (integration.read/manage), секреты
    шифруются Fernet и маскируются в ответах; журнал доставок на канале.

Изолированный контур: isolated_backend (tempdir БД/storage), живой :3010 и
lockdown не затрагиваются. SMTP-хост 127.0.0.1:1 — намеренно недоступен (честный
FAILED, не фабрикация SENT).
"""
from __future__ import annotations

import datetime as dt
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
    from isolated_backend import isolated_backend  # noqa: E402

TAG = f"W2-{dt.datetime.now():%H%M%S%f}"
failures: list[str] = []
CHECKS = {"n": 0}


def check(name: str, passed: bool, detail: str = "") -> bool:
    CHECKS["n"] += 1
    print(f"[{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def db_q(db_path: str, sql: str, args: tuple = ()) -> list[tuple]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def register(api, email: str, org: str) -> dict:
    st, body = api.try_req("POST", "/auth/register", {
        "email": email, "password": "w2-pass-1", "first_name": "W2",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "w2-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"
    st, me = api.try_req("GET", "/auth/me")
    return (me.get("data") or {}) if st == 200 else {}


def wait_for(predicate, timeout_s: float = 90.0, interval: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


def run_suite(api, db_path: str) -> None:
    me = register(api, f"owner-{TAG.lower()}@w2.example.com", f"{TAG}-org")
    user_id = ((me.get("user") or {}).get("id")) or me.get("id") or ""

    print("\n▶ N. Создание каналов: валидация, шифрование секретов, маскирование")
    st, body = api.try_req("POST", "/notification-channels", {"type": "FAX"})
    check("N1. Неподдерживаемый тип канала → 422", st == 422, f"st={st}")

    st, body = api.try_req("POST", "/notification-channels", {"type": "EMAIL"})
    check("N2. EMAIL без host/to_addrs и без integration_id → 422", st == 422, f"st={st}")

    st, ch_email = api.try_req("POST", "/notification-channels", {
        "type": "EMAIL",
        "configuration": {"host": "127.0.0.1", "port": 1, "security": "STARTTLS",
                          "username": "bot@example.com", "password": "top-secret-pw",
                          "from_email": "bot@example.com",
                          "to_addrs": ["pm@example.com"]},
        "categories": ["CRITICAL_ISSUE", "ISSUE", "CRITICAL"]})
    check("N3. EMAIL-канал создан", st == 200 and (ch_email.get("data") or {}).get("id"),
          f"st={st} body={str(ch_email)[:140]}")
    email_id = (ch_email.get("data") or {}).get("id") or ""

    st, ch_tg = api.try_req("POST", "/notification-channels", {
        "type": "TELEGRAM",
        "configuration": {"chat_id": "424242", "bot_token": "tg-token-abcd1234"}})
    tg_id = (ch_tg.get("data") or {}).get("id") or ""
    check("N4. TELEGRAM-канал создан (chat_id есть)", st == 200 and tg_id, f"st={st}")
    # канал доставки БЕЗ bot_token — внешний вызов не имитируется (честный SKIPPED)
    st, ch_tg2 = api.try_req("POST", "/notification-channels", {
        "type": "TELEGRAM", "configuration": {"chat_id": "424242"}})
    tg2_id = (ch_tg2.get("data") or {}).get("id") or ""
    check("N4b. TELEGRAM-канал без bot_token создан", st == 200 and tg2_id, f"st={st}")
    tg_id = tg2_id

    st, ch_wh = api.try_req("POST", "/notification-channels", {
        "type": "WEBHOOK",
        "configuration": {"url": "http://127.0.0.1:9/hook", "secret": "wh-sec"}})
    wh_id = (ch_wh.get("data") or {}).get("id") or ""
    check("N5. WEBHOOK-канал создан", st == 200 and wh_id, f"st={st}")

    st, lst = api.try_req("GET", "/notification-channels")
    items = (lst.get("data") or []) if isinstance(lst.get("data"), list) else []
    cfg_by_id = {c.get("id"): c for c in items}
    email_masked = (cfg_by_id.get(email_id) or {}).get("configuration") or {}
    check("N6. Маскирование секретов в ответе API: password не раскрывается",
          "top-secret-pw" not in str(email_masked)
          and str(email_masked.get("password", "")).startswith("•••"),
          f"cfg={email_masked}")
    raw_cfg = db_q(db_path, "SELECT configuration FROM notification_channels WHERE id=?",
                   (email_id,))
    check("N7. Пароль шифрован в БД (Fernet gAAAA), не plaintext",
          raw_cfg and "top-secret-pw" not in raw_cfg[0][0] and "gAAAA" in raw_cfg[0][0],
          f"raw={raw_cfg[:1]}")

    print("\n▶ D. Доставка: событие ISSUE_CREATED → notify → job → журнал")
    prj = api.data("POST", "/projects", {"name": f"Проект W2 {TAG}"})
    if user_id:
        api.data("PATCH", f"/projects/{prj['id']}",
                 {"project_manager_id": user_id})
    st, issue = api.try_req("POST", "/issues", {
        "project_id": prj["id"], "type": "QUANTITY_MISMATCH", "severity": "CRITICAL",
        "title": f"{TAG} расхождение", "description": "проверка каналов W2"})
    check("D1. Issue создан (триггер ISSUE_CREATED)", st == 200,
          f"st={st} body={str(issue)[:140]}")

    def _deliveries_present() -> bool:
        rows = db_q(db_path, "SELECT COUNT(*) FROM notification_deliveries "
                             "WHERE notification_type='CRITICAL_ISSUE'")[0][0]
        return rows >= 3

    check("D2. Журнал доставок наполняется воркером (3 канала)",
          wait_for(_deliveries_present, timeout_s=120))

    rows = db_q(db_path, """
        SELECT channel_id, status, error FROM notification_deliveries
        WHERE notification_type='CRITICAL_ISSUE'
          AND organization_id=(SELECT organization_id FROM notification_channels WHERE id=?)""",
                         (email_id,))
    by_channel: dict[str, list[tuple[str, str]]] = {}
    for cid, status, error in rows:
        by_channel.setdefault(cid, []).append((status, error or ""))
    email_rows = by_channel.get(email_id, [])
    check("D3. EMAIL (127.0.0.1:1 недоступен) → FAILED с ошибкой (не SENT)",
          email_rows and email_rows[0][0] == "FAILED"
          and len(email_rows[0][1]) > 5,
          f"rows={email_rows[:2]}")
    tg_rows = by_channel.get(tg_id, [])
    check("D4. TELEGRAM без bot_token → SKIPPED с причиной (успех не имитируется)",
          tg_rows and tg_rows[0][0] == "SKIPPED"
          and "не настроен" in tg_rows[0][1],
          f"rows={tg_rows[:2]}")
    wh_rows = by_channel.get(wh_id, [])
    check("D5. WEBHOOK на приватный 127.0.0.1 → SKIPPED (SSRF-защита)",
          wh_rows and wh_rows[0][0] == "SKIPPED"
          and "SSRF" in wh_rows[0][1],
          f"rows={wh_rows[:2]}")

    st, dl = api.try_req("GET", f"/notification-channels/{email_id}/deliveries")
    dl_items = dl.get("data") if isinstance(dl.get("data"), list) else (dl.get("data") or {}).get("items") or []
    check("D6. Журнал доставок доступен по API канала",
          st == 200 and len(dl_items) >= 1 and dl_items[0].get("status") in ("SENT", "FAILED", "SKIPPED"),
          f"st={st} items={str(dl_items)[:140]}")

    print("\n▶ F. Фильтр по категориям: канал без совпадения не доставляет")
    st, ch_f = api.try_req("POST", "/notification-channels", {
        "type": "TELEGRAM", "configuration": {"chat_id": "777"},
        "categories": ["NEW_RFQ"]})
    f_id = (ch_f.get("data") or {}).get("id") or ""
    check("F1. Канал с categories=[NEW_RFQ] создан", st == 200 and f_id, f"st={st}")
    st, issue2 = api.try_req("POST", "/issues", {
        "project_id": prj["id"], "type": "PRICE_DEVIATION", "severity": "HIGH",
        "title": f"{TAG} цена", "description": "фильтр категорий"})
    check("F2. Вторая issue создана (не дедуплицирована — другой тип)",
          st == 200, f"st={str(issue2)[:120]}")

    def _no_filtered_delivery() -> bool:
        rows2 = db_q(db_path, "SELECT COUNT(*) FROM notification_deliveries WHERE channel_id=?",
                      (f_id,))[0][0]
        return rows2 == 0

    time.sleep(25)
    check("F3. ISSUE-уведомление не поставлено в канал NEW_RFQ (фильтр категорий)",
          _no_filtered_delivery())

    print("\n▶ I. Идемпотентность/интеграционность: задания не дублируют доставки")
    st, issue3 = api.try_req("POST", "/issues", {
        "project_id": prj["id"], "type": "QUANTITY_MISMATCH", "severity": "CRITICAL",
        "title": f"{TAG} расхождение", "description": "дедуп fingerprint"})
    check("I1. Повторная идентичная issue дедуплицируется (occurrence+1)",
          st == 200 and (issue3.get("data") or {}).get("deduplicated") is True,
          f"st={st} body={str(issue3)[:120]}")


if __name__ == "__main__":
    if STANDALONE:
        with isolated_backend() as mc:
            os.environ["MC_SMOKE_BASE"] = mc.base
            os.environ["MC_SMOKE_HEALTH"] = mc.health
            os.environ["MC_DB_PATH"] = mc.db_path
            from smoke_common import Api  # noqa: E402
            api = Api()
            run_suite(api, mc.db_path)
    else:
        from smoke_common import Api  # noqa: E402
        api = Api()
        run_suite(api, MC_DB)

    print(f"\n=== W2 notification channels: {CHECKS['n'] - len(failures)}/{CHECKS['n']} PASS ===")
    if failures:
        print("FAILURES:")
        for f in failures:
            print(" -", f)
        sys.exit(1)
    print("W2 NOTIFICATION CHANNELS ALL PASS")
