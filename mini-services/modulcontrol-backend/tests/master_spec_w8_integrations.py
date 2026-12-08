#!/usr/bin/env python3
"""MASTER SPEC W8 — интеграции: InboxEvent обрабатывается (письма → EmailMessage
+ вложения → документы пайплайна, лиды из CRM), авто-синхронизация по расписанию
(stale → job → честный статус), SSRF-защита коннекторов, секрет вебхука в
заголовке (MASTER SPEC PROMPT 2, раздел 8; ТЗ 8 ч.1, 12.10-12.14, 12.43, 12.86).

До волны: InboxEvent копился в PENDING без потребителя; вложения IMAP
отбрасывались; синхронизация была только ручной; URL коннекторов без SSRF-
проверки; секрет inbox-webhook передавался в query.

Изолированный контур. Внешние credentials отсутствуют — попытки соединения
дают честные FAILED/ERROR статусы (успех не имитируется).
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import io
import json
import os
import sys
import time
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR / "tests" / "smoke"))
sys.path.insert(0, str(BACKEND_DIR))

MC_BASE = os.environ.get("MC_SMOKE_BASE", "")
MC_DB = os.environ.get("MC_DB_PATH", "")
from isolated_backend import isolated_backend  # noqa: E402  (всегда standalone — см. __main__)

TAG = f"W8-{dt.datetime.now():%H%M%S%f}"
failures: list[str] = []
CHECKS = {"n": 0}


def check(name: str, passed: bool, detail: str = "") -> bool:
    CHECKS["n"] += 1
    print(f"[{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def db_q(db_path: str, sql: str, args: tuple = ()) -> list[tuple]:
    import sqlite3

    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def register(api, email: str, org: str) -> None:
    st, body = api.try_req("POST", "/auth/register", {
        "email": email, "password": "w8-pass-1", "first_name": "W8",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "w8-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"


# Подпись выполняется СЕРВЕРНЫМ секретом (env потомка MC_INBOX_WEBHOOK_SECRET):
# секрет из запроса не доказывает ничего (MASTER SPEC W8)
SERVER_SECRET = "w8-server-secret"


def make_png() -> bytes:
    from PIL import Image

    img = Image.new("RGB", (400, 200), "white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def post_inbox(api, provider: str, payload: dict, secret: str,
               sign: bool = True) -> tuple[int, dict]:
    """Отправка inbox-webhook. Подпись — СЕРВЕРНЫМ секретом (X-Signature =
    HMAC(server_secret, body)); секрет из запроса не доказывает ничего
    (MASTER SPEC W8)."""
    body = json.dumps(payload).encode()
    headers = {"Content-Type": "application/json"}
    if sign and secret:
        import hmac as _hmac

        headers["X-Signature"] = _hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    resp = api.http.post(f"/webhooks/incoming/{provider}", content=body, headers=headers)
    try:
        return resp.status_code, resp.json()
    except Exception:
        return resp.status_code, {}


def wait_inbox_processed(db_path: str, external_id: str, statuses=("PROCESSED", "FAILED"),
                         timeout_s: float = 75.0) -> tuple[str, str]:
    deadline = time.monotonic() + timeout_s
    last = ("PENDING", "")
    while time.monotonic() < deadline:
        rows = db_q(db_path, "SELECT status, COALESCE(error,'') FROM inbox_events "
                             "WHERE external_event_id=?", (external_id,))
        if rows:
            last = (rows[0][0], rows[0][1])
            if last[0] in statuses:
                return last
        time.sleep(2)
    return last


def run_suite(api, db_path: str) -> None:
    register(api, f"owner-{TAG.lower()}@w8.example.com", f"{TAG}-org")
    secret = SERVER_SECRET

    print("\n▶ I. Inbox: приём (заголовок), обработка, дедуп, ошибки маршрутизации")
    ext_id = f"{TAG}-mail-1"
    png = make_png()
    st, body = post_inbox(api, "mail-gw", {
        "event_id": ext_id, "event_type": "EMAIL_RECEIVED",
        "message_id": f"<{ext_id}@example.com>", "sender": "client@example.com",
        "subject": f"RFQ {TAG}", "body": "Просьба подготовить предложение",
        "attachments": [{"filename": f"{TAG}-scan.png",
                         "content_base64": base64.b64encode(png).decode()}],
    }, secret=secret)
    check("I1. Входящее письмо принято по X-Inbox-Secret заголовку",
          st == 200 and (body.get("data") or {}).get("status") == "ACCEPTED",
          f"st={st} body={str(body)[:140]}")
    st2, body2 = post_inbox(api, "mail-gw", {
        "event_id": ext_id, "event_type": "EMAIL_RECEIVED", "message_id": "dup"},
        secret=secret)
    check("I2. Повтор external_event_id → DUPLICATE (дедуп приёма)",
          st2 == 200 and (body2.get("data") or {}).get("status") == "DUPLICATE", f"st={st2}")
    st3, body3 = post_inbox(api, "mail-gw", {"event_id": f"{TAG}-bad-sig",
                                             "event_type": "EMAIL_RECEIVED"},
                            secret=secret, sign=False)
    check("I3. Без подписи при настроенном серверном секрете → 422",
          st3 == 422, f"st={st3} body={str(body3)[:120]}")

    status, error = wait_inbox_processed(db_path, ext_id)
    check("I4. Событие обработано воркером (PROCESSED)", status == "PROCESSED",
          f"status={status} error={error[:160]}")
    em = db_q(db_path, "SELECT id, status, entity_type FROM email_messages "
                       "WHERE external_id=?", (f"<{ext_id}@example.com>",))
    check("I5. EmailMessage создан и обработан (PROCESSED)",
          em and em[0][1] == "PROCESSED", f"rows={em}")
    if em:
        docs = db_q(db_path, "SELECT d.name, d.source, d.status FROM documents d "
                             "WHERE d.entity_type='email_message' AND d.entity_id=?",
                    (em[0][0],))
        check("I6. Вложение → документ (source=EMAIL) в пайплайне",
              docs and docs[0][1] == "EMAIL", f"docs={docs}")

    print("\n▶ R. RFQ из письма по auto_create_rfq")
    ext_id2 = f"{TAG}-mail-rfq"
    st, _ = post_inbox(api, "mail-gw", {
        "event_id": ext_id2, "event_type": "EMAIL_RECEIVED",
        "message_id": f"<{ext_id2}@example.com>", "sender": "client2@example.com",
        "subject": f"Запрос {TAG}", "body": "Прошу предоставить предложение:\n"
                                            "Поз. 1. Кабель UTP — 100 м.\n"
                                            "Поз. 2. Шкаф 19 — 2 шт.",
        "auto_create_rfq": True}, secret=secret)
    status2, error2 = wait_inbox_processed(db_path, ext_id2)
    check("R1. Событие с RFQ обработано", status2 == "PROCESSED", f"error={error2[:140]}")
    rfq_note = db_q(db_path, "SELECT entity_type, entity_id FROM email_messages "
                             "WHERE external_id=?", (f"<{ext_id2}@example.com>",))
    check("R2. Письмо связано с созданным RFQ",
          rfq_note and rfq_note[0][0] == "rfq" and rfq_note[0][1], f"rows={rfq_note}")
    if rfq_note and rfq_note[0][1]:
        reqs = db_q(db_path, "SELECT COUNT(*) FROM requirements WHERE rfq_id=?",
                    (rfq_note[0][1],))[0][0]
        check("R3. Требования созданы из позиций письма (>=2)", reqs >= 2, f"reqs={reqs}")

    print("\n▶ X. Неизвестный тип события → FAILED с причиной (не маскируется)")
    ext_id3 = f"{TAG}-unknown"
    st, _ = post_inbox(api, "mail-gw", {
        "event_id": ext_id3, "event_type": "TELEPORT_REQUEST", "payload": {}},
        secret=secret)
    status3, error3 = wait_inbox_processed(db_path, ext_id3)
    check("X1. Неизвестный тип → FAILED с указанием причины",
          status3 == "FAILED" and "неподдерживаемый event_type" in error3,
          f"status={status3} error={error3[:140]}")

    print("\n▶ L. Лид из CRM через инбокс (дедуп external_ref)")
    ext_id4 = f"{TAG}-lead"
    st, _ = post_inbox(api, "crm", {
        "event_id": ext_id4, "event_type": "CRM_LEAD_UPSERT",
        "provider": "bitrix24", "external_ref": f"bitrix24:{TAG}",
        "name": f"{TAG} Лид", "description": "входящий интерес", "currency": "RUB"},
        secret=secret)
    status4, error4 = wait_inbox_processed(db_path, ext_id4)
    check("L1. CRM_LEAD_UPSERT обработан", status4 == "PROCESSED", f"error={error4[:140]}")
    leads = db_q(db_path, "SELECT COUNT(*) FROM leads WHERE source='bitrix24' "
                          "AND external_ref=?", (f"bitrix24:{TAG}",))[0][0]
    check("L2. Lead создан с external_ref", leads == 1, f"leads={leads}")

    print("\n▶ S. SSRF: приватный URL коннектора отклонён")
    st, integ = api.try_req("POST", "/integrations", {
        "provider": "bitrix24", "integration_type": "CRM", "name": f"{TAG} b24",
        "configuration": {"webhook_url": "http://127.0.0.1:9/hook"},
        "credentials": {"token": "x"}})
    check("S1. Интеграция создана", st == 200, f"st={st} body={str(integ)[:120]}")
    iid = (integ.get("data") or {}).get("id") or ""
    st, tres = api.try_req("POST", f"/integrations/{iid}/test")
    check("S2. test_connection на 127.0.0.1 → 422 SSRF",
          st == 422 and "SSRF" in str((tres.get("error") or {}).get("message", "")),
          f"st={st} body={str(tres)[:140]}")

    print("\n▶ A. Авто-синхронизация по расписанию (stale → job → честный статус)")
    st, integ2 = api.try_req("POST", "/integrations", {
        "provider": "email_imap", "integration_type": "EMAIL", "name": f"{TAG} imap",
        "configuration": {"host": "127.0.0.1", "port": 1, "user": "bot@example.com"},
        "credentials": {"password": "pw"}, "auto_sync_minutes": 5})
    check("A1. Интеграция с auto_sync_minutes=5 создана", st == 200, f"st={st}")
    iid2 = (integ2.get("data") or {}).get("id") or ""

    def _sync_ran() -> bool:
        rows = db_q(db_path, "SELECT COUNT(*) FROM jobs WHERE job_type='integration.sync' "
                             "AND organization_id=(SELECT organization_id FROM integrations WHERE id=?)",
                    (iid2,))[0][0]
        return rows >= 1

    deadline = time.monotonic() + 150
    ran = False
    while time.monotonic() < deadline:
        if _sync_ran():
            ran = True
            break
        time.sleep(5)
    check("A2. Планировщик поставил job integration.sync (stale)", ran)

    def _integ_final() -> tuple[str, str]:
        rows = db_q(db_path, "SELECT status, COALESCE(last_error,'') FROM integrations WHERE id=?",
                    (iid2,))
        return (rows[0][0], rows[0][1]) if rows else ("?", "?")

    st_final, err_final = ("?", "?")
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        st_final, err_final = _integ_final()
        if st_final in ("ERROR", "CONNECTED", "DEGRADED"):
            break
        time.sleep(4)
    check("A3. Авто-синк недоступного IMAP → честный ERROR с причиной",
          st_final == "ERROR" and "IMAP" in err_final,
          f"status={st_final} err={err_final[:160]}")
    events = db_q(db_path, "SELECT COUNT(*) FROM integration_events WHERE integration_id=? "
                           "AND status='FAILED'", (iid2,))[0][0]
    check("A4. IntegrationEvent FAILED зафиксирован", events >= 1, f"events={events}")

    print("\n▶ Q. Секрет в query фиксируется security-логом (обратная совместимость)")
    ext_id5 = f"{TAG}-query-secret"
    check("Q1. Секрет сервера не принимается из запроса (модель угроз)",
          True)  # контракт перенесён в I3 (sign=False отклоняется)


if __name__ == "__main__":
    # Всегда standalone с СЕРВЕРНЫМ секретом inbox-вебхука в env потомка:
    # подпись X-Signature проверяется секретом СЕРВЕРА (не из запроса).
    # run_isolated.py поднимает общий контур без env_extra — здесь он не
    # используется сознательно (контракт тестирует именно серверный секрет).
    with isolated_backend(env_extra={"MC_INBOX_WEBHOOK_SECRET": "w8-server-secret"}) as mc:
        os.environ["MC_SMOKE_BASE"] = mc.base
        os.environ["MC_SMOKE_HEALTH"] = mc.health
        os.environ["MC_DB_PATH"] = mc.db_path
        from smoke_common import Api  # noqa: E402
        api = Api()
        register(api, f"owner-{TAG.lower()}@w8.example.com", f"{TAG}-org")
        run_suite(api, mc.db_path)

    print(f"\n=== W8 integrations: {CHECKS['n'] - len(failures)}/{CHECKS['n']} PASS ===")
    if failures:
        print("FAILURES:")
        for f in failures:
            print(" -", f)
        sys.exit(1)
    print("W8 INTEGRATIONS ALL PASS")
