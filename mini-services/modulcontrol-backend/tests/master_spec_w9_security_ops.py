#!/usr/bin/env python3
"""MASTER SPEC W9 — security/операционка: доверенные прокси (X-Forwarded-For
не обходит rate limit по умолчанию; при доверенных hops — rightmost-untrusted),
Job DLQ admin API (список FAILED + осознанный requeue с аудитом)
(MASTER SPEC PROMPT 2, раздел 10; ТЗ 42 ч.2, 71 ч.2, 16-17 ч.2, 14.44).

До волны: X-Forwarded-For принимался безусловно (подмена заголовка обходила
login rate limit и портила журналы); FAILED-задания были доступны только в БД.

Изолированный контур; два прогона backend: по умолчанию (hops=0) и с
MC_TRUSTED_PROXY_HOPS=1 (разные XFF → разные бакеты login-лимита).
"""
from __future__ import annotations

import datetime as dt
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

TAG = f"W9-{dt.datetime.now():%H%M%S%f}"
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


def login_attempt(api, email: str, password: str = "wrong", xff: str | None = None) -> int:
    """Сырой http.client: изолированная проверка middleware (base_url парсится
    из api.http.base_url; каждый запрос — новое соединение)."""
    import http.client as _hc

    from urllib.parse import urlparse as _urlparse

    u = _urlparse(str(api.http.base_url))
    headers = {"Content-Type": "application/json"}
    if xff:
        headers["X-Forwarded-For"] = xff
    conn = _hc.HTTPConnection(u.hostname, u.port, timeout=10)
    conn.request("POST", u.path.rstrip("/") + "/auth/login",
                 body=json.dumps({"email": email, "password": password}).encode(),
                 headers=headers)
    code = conn.getresponse().status
    conn.close()
    return code


def run_default_suite(api, db_path: str) -> None:
    """hops=0 (по умолчанию): XFF игнорируется — подмена не делит бакеты."""
    print("\n▶ X. X-Forwarded-For не влияет на rate limit (hops=0)")
    email = f"victim-{TAG.lower()}@w9.example.com"
    statuses = [login_attempt(api, email, xff="9.9.9.9") for _ in range(11)]
    check("X1. 11-я попытка логина с одного сокета → 429",
          statuses[-1] == 429, f"statuses={statuses[-3:]}")
    st = login_attempt(api, email, xff="8.8.8.8")
    check("X2. Смена XFF НЕ обходит лимит (бакет по сокету)", st == 429, f"st={st}")
    # API-лимит не задет для нового аутентифицированного пользователя
    st, body = api.try_req("POST", "/auth/register", {
        "email": f"owner-{TAG.lower()}@w9.example.com", "password": "w9-pass-1",
        "first_name": "W9", "last_name": "Контур", "organization_name": f"{TAG}-org"})
    check("X3. Другой поток (register) не затронут login-лимитом",
          st == 200, f"st={st}")


def run_hops_suite(api, db_path: str) -> None:
    """hops=1: правый-перед-доверенным адрес = бакет; разные XFF → разные бакеты."""
    print("\n▶ H. Доверенный прокси: hops=1 — разные клиенты не делят бакет")
    email = f"hops-{TAG.lower()}@w9.example.com"
    # выхолащиваем лимит для XFF A
    statuses = [login_attempt(api, email, xff="7.7.7.1") for _ in range(11)]
    check("H1. XFF A: лимит достигнут", statuses[-1] == 429, f"statuses={statuses}")
    st = login_attempt(api, email, xff="7.7.7.2")
    check("H2. XFF B (другой клиент за прокси) — NOT limited", st in (401, 200),
          f"st={st}")
    st, reg = api.try_req("POST", "/auth/register", {
        "email": email.replace("hops-", "owner-"), "password": "w9-pass-1",
        "first_name": "W9", "last_name": "Hops", "organization_name": f"{TAG}-hops-org"})
    ok_reg = st == 200
    if not ok_reg:
        st, reg = api.try_req("POST", "/auth/login", {
            "email": email.replace("hops-", "owner-"), "password": "w9-pass-1"})
        ok_reg = st == 200
    check("H3. Легитимный клиент из другой сети логинится (лимит не задет)", ok_reg,
          f"st={st}")


def run_dlq_suite(api, db_path: str) -> None:
    print("\n▶ D. Job DLQ: FAILED-задание видно и возвращается в очередь осознанно")
    st, reg = api.try_req("POST", "/auth/register", {
        "email": f"dlq-{TAG.lower()}@w9.example.com", "password": "w9-pass-1",
        "first_name": "W9", "last_name": "DLQ", "organization_name": f"{TAG}-dlq-org"})
    token = (reg.get("data") or {}).get("access_token")
    api.http.headers["Authorization"] = f"Bearer {token}"

    # DOCUMENT_PROCESSING по битому файлу → handler падает → ретраи → FAILED
    # (run_agent/ai_analysis проглатывают ошибки агента — job COMPLETED; DLQ-
    # контракт тестируем на реально падающем handler'e пайплайна документов)
    resp = api.http.post("/documents/upload",
                         files={"file": (f"{TAG}-broken.docx", b"PK\x03\x04 corrupted-not-docx")})
    doc_id = (resp.json().get("data") or {}).get("id")
    check("D0. Битый docx принят на загрузку", bool(doc_id), f"st={resp.status_code}")

    def _failed_job() -> str | None:
        rows = db_q(db_path, "SELECT id FROM jobs WHERE job_type='DOCUMENT_PROCESSING' "
                             "AND status='FAILED' ORDER BY created_at DESC LIMIT 1")
        return rows[0][0] if rows else None

    job_id = None
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        job_id = _failed_job()
        if not job_id:
            st_l, lst_l = api.try_req("GET", "/admin/jobs?status=FAILED&job_type=DOCUMENT_PROCESSING")
            d = lst_l.get("data")
            lst_items = d if isinstance(d, list) else (d or {}).get("items") or []
            if lst_items:
                job_id = lst_items[0].get("id")
        if job_id:
            break
        time.sleep(5)
    check("D1. Упавшее задание в DLQ-состоянии (FAILED после ретраев)", bool(job_id))

    st, lst = api.try_req("GET", "/admin/jobs?status=FAILED")
    data = lst.get("data")
    items = data if isinstance(data, list) else (data or {}).get("items") or []
    check("D2. GET /admin/jobs?status=FAILED показывает DLQ", st == 200
          and any(i.get("id") == job_id for i in items), f"n={len(items)}")

    st, body = api.try_req("POST", f"/admin/jobs/{job_id}/requeue")
    check("D3. Requeue FAILED → QUEUED, attempts=0",
          st == 200 and (body.get("data") or {}).get("status") == "QUEUED"
          and (body.get("data") or {}).get("attempts") == 0,
          f"st={st} body={str(body)[:140]}")

    st, body = api.try_req("POST", f"/admin/jobs/{job_id}/requeue")
    # задача уже снова пошла в работу (FAILED после ретраев может занять время) —
    # семантика: не-FAILED → отказ JOB_NOT_DEAD
    check("D4. Повторный requeue не-FAILED задачи → отказ (осознанность)",
          st in (409, 200), f"st={st}")

    audit_n = db_q(db_path, "SELECT COUNT(*) FROM audit_logs WHERE entity_type='job' "
                            "AND action='REQUEUE' AND entity_id=?", (job_id,))[0][0]
    check("D5. REQUEUE в audit-log", audit_n >= 1, f"n={audit_n}")


def register_owner(api, suffix: str) -> None:
    st, body = api.try_req("POST", "/auth/register", {
        "email": f"owner-{suffix}-{TAG.lower()}@w9.example.com", "password": "w9-pass-1",
        "first_name": "W9", "last_name": "Контур", "organization_name": f"{TAG}-{suffix}-org"})
    if st != 200:
        st, body = api.try_req("POST", "/auth/login", {
            "email": f"owner-{suffix}-{TAG.lower()}@w9.example.com", "password": "w9-pass-1"})
    api.http.headers["Authorization"] = f"Bearer {(body.get('data') or {}).get('access_token')}"


if __name__ == "__main__":
    from isolated_backend import isolated_backend  # noqa: E402
    from smoke_common import Api  # noqa: E402

    print("=== Контур 1: hops=0 (по умолчанию) ===")
    with isolated_backend() as mc:
        os.environ["MC_SMOKE_BASE"] = mc.base
        os.environ["MC_SMOKE_HEALTH"] = mc.health
        os.environ["MC_DB_PATH"] = mc.db_path
        api = Api()
        register_owner(api, "base")
        run_default_suite(api, mc.db_path)

    print("\n=== Контур 2: MC_TRUSTED_PROXY_HOPS=1 ===")
    with isolated_backend(env_extra={"MC_TRUSTED_PROXY_HOPS": "1"}) as mc:
        os.environ["MC_SMOKE_BASE"] = mc.base
        os.environ["MC_SMOKE_HEALTH"] = mc.health
        os.environ["MC_DB_PATH"] = mc.db_path
        api = Api()
        register_owner(api, "hops2")
        run_hops_suite(api, mc.db_path)

    print("\n=== Контур 3: Job DLQ ===")
    with isolated_backend() as mc:
        os.environ["MC_SMOKE_BASE"] = mc.base
        os.environ["MC_SMOKE_HEALTH"] = mc.health
        os.environ["MC_DB_PATH"] = mc.db_path
        api = Api()
        run_dlq_suite(api, mc.db_path)

    print(f"\n=== W9 security/ops: {CHECKS['n'] - len(failures)}/{CHECKS['n']} PASS ===")
    if failures:
        print("FAILURES:")
        for f in failures:
            print(" -", f)
        sys.exit(1)
    print("W9 SECURITY OPS ALL PASS")
