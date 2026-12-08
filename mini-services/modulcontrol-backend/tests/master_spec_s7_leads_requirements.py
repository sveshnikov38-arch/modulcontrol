#!/usr/bin/env python3
"""MASTER SPEC S7 — Lead→RFQ, матрица требований, rebind КП (группа C).

Новый промпт §7: непрерывная связь запрос→требования→уточнения→КП; §7.4:
«не допускай создания несвязанных дубликатов сущностей вследствие повторной
обработки одного источника»; §7.1: приоритет и комментарий ответственного.

Изолированный контур (FINAL HARDENING §5). Фиксируется:
  A. POST /leads/{id}/to-rfq — связанное преобразование (lead_id/client_id/
     source_channel=LEAD, номер RFQ-, событие RFQ_CREATED); повторный вызов →
     409 с существующим RFQ (без несвязанных дублей); после терминального
     статуса RFQ — преобразование снова доступно.
  B. Матрица требований: PATCH priority (1..5, вне диапазона 422) и
     owner_comment — с аудитом old→new; поля ручные (AI не пишет).
  C. Rebind КП: подтверждение extract-link (CONFIRM) перепривязывает позиции
     ТЕКУЩИХ версий КП со старого требования на преемника; исторические
     версии не изменяются; аудит перечисляет moved.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import sys
import uuid
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR / "tests" / "smoke"))
sys.path.insert(0, str(BACKEND_DIR))

MC_BASE = os.environ.get("MC_SMOKE_BASE", "")
MC_DB = os.environ.get("MC_DB_PATH", "")
STANDALONE = not (MC_BASE and MC_DB)
if STANDALONE:
    from isolated_backend import isolated_backend  # noqa: E402

TAG = f"MS7-{dt.datetime.now():%H%M%S%f}"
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


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None).isoformat(sep=" ")


def insert_row(db_path: str, table: str, row: dict) -> None:
    """Вставка фикс-строки в ИЗОЛИРОВАННУЮ БД с автозаполнением NOT NULL
    колонок типовыми дефолтами (симуляция данных, не обход валидации живого API)."""
    con = sqlite3.connect(db_path)
    try:
        info = con.execute(f"PRAGMA table_info({table})").fetchall()
        cols = {}
        for cid, name, ctype, notnull, dflt, pk in info:
            if name in row:
                cols[name] = row[name]
            elif notnull and dflt is None and pk == 0:
                u = ctype.upper()
                if "INT" in u:
                    cols[name] = 0
                elif "REAL" in u or "NUMERIC" in u or "DOUB" in u or "FLOA" in u:
                    cols[name] = 0.0
                elif "DATETIME" in u or "DATE" in u:
                    cols[name] = _now()
                elif "BOOL" in u:
                    cols[name] = 0
                else:
                    cols[name] = ""
        placeholders = ",".join("?" * len(cols))
        con.execute(f"INSERT INTO {table} ({','.join(cols)}) VALUES ({placeholders})",
                    tuple(cols.values()))
        con.commit()
    finally:
        con.close()


def register(api, email: str, org: str) -> str:
    st, body = api.try_req("POST", "/auth/register", {
        "email": email, "password": "ms7-pass-1", "first_name": "MS7",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "ms7-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"
    return token


def run_suite(api, db_path: str) -> None:
    print("\n▶ A. Lead → RFQ (связанное преобразование с дедупом)")
    lead = api.data("POST", "/leads", {"name": f"Лид MS7 {TAG}",
                                       "estimated_value": 1500000})
    st, body = api.try_req("POST", f"/leads/{lead['id']}/to-rfq", {"title": f"RFQ из лида {TAG}"})
    check("A1. to-rfq → 200, статус NEW", st == 200 and body["data"]["status"] == "NEW",
          f"status={st} body={str(body)[:140]}")
    rfq1 = body["data"]
    check("A2. RFQ связан с лидом (lead_id + source_channel=LEAD)",
          rfq1["lead_id"] == lead["id"]
          and db_q(db_path, "SELECT source_channel FROM rfqs WHERE id=?", (rfq1["id"],))[0][0] == "LEAD",
          f"rfq={rfq1}")
    check("A3. Номер по префиксу RFQ-", str(rfq1["number"]).startswith("RFQ-"),
          f"number={rfq1['number']}")

    st, body = api.try_req("POST", f"/leads/{lead['id']}/to-rfq", {})
    check("A4. Повторное преобразование при активном RFQ → 409 с существующим id",
          st == 409 and (body.get("error", {}).get("details") or {}).get("rfq_id") == rfq1["id"],
          f"status={st} body={str(body)[:160]}")
    rfq_count = db_q(db_path, "SELECT COUNT(*) FROM rfqs WHERE lead_id=?", (lead["id"],))[0][0]
    check("A5. Несвязанных дублей не создано (ровно 1 RFQ)", rfq_count == 1, f"n={rfq_count}")

    api.data("POST", f"/rfqs/{rfq1['id']}/transition", {"to_status": "QUALIFICATION"})
    api.data("POST", f"/rfqs/{rfq1['id']}/transition", {"to_status": "LOST"})
    st, body = api.try_req("POST", f"/leads/{lead['id']}/to-rfq", {})
    check("A6. После терминального RFQ преобразование снова доступно",
          st == 200 and body["data"]["id"] != rfq1["id"], f"status={st}")
    rfq2 = body["data"] if st == 200 else {}

    st, body = api.try_req("POST", f"/leads/{uuid.uuid4()}/to-rfq", {})
    check("A7. Несуществующий лид → 404", st == 404, f"status={st}")

    print("\n▶ B. Матрица требований: priority/owner_comment")
    org_id = db_q(db_path, "SELECT organization_id FROM leads WHERE id=?", (lead["id"],))[0][0]
    rfq2_id = rfq2["id"]
    r1 = "ms7r1" + TAG.lower().replace("-", "")[:20]
    insert_row(db_path, "requirements", {
        "id": r1, "organization_id": org_id, "rfq_id": rfq2_id,
        "name": f"Требование MS7 {TAG}", "status": "EXTRACTED", "quantity": 5,
    })
    st, body = api.try_req("PATCH", f"/rfqs/{rfq2_id}/requirements/{r1}", {"priority": 9})
    check("B1. priority вне 1..5 → 422", st == 422, f"status={st}")
    st, body = api.try_req("PATCH", f"/rfqs/{rfq2_id}/requirements/{r1}",
                           {"priority": 2, "owner_comment": "Критично для линии №3"})
    check("B2. PATCH priority=2 + комментарий → 200", st == 200, f"status={st}")
    row = db_q(db_path, "SELECT priority, owner_comment FROM requirements WHERE id=?", (r1,))[0]
    check("B3. Значения сохранены", row[0] == 2 and row[1] == "Критично для линии №3",
          f"row={row}")
    audits = db_q(db_path, "SELECT action, new_value FROM audit_logs WHERE entity_id=? AND action='UPDATE'", (r1,))
    check("B4. Аудит old→new содержит priority",
          any("priority" in (a[1] or "") for a in audits),
          f"audits={[(a[0], str(a[1])[:80]) for a in audits]}")

    print("\n▶ C. Rebind КП при подтверждении extract-link")
    r2 = "ms7r2" + TAG.lower().replace("-", "")[:20]
    # преемник (новое требование после повторного извлечения)
    insert_row(db_path, "requirements", {
        "id": r2, "organization_id": org_id, "rfq_id": rfq2_id,
        "name": f"Требование MS7 (преемник) {TAG}", "status": "MATCHED", "quantity": 5,
    })
    # КП: quote + ДВЕ версии; позиция в ОБЕИХ версиях связана со старым r1
    quote_id = "ms7q" + TAG.lower().replace("-", "")[:20]
    v1_id, v2_id = "ms7q1" + TAG.lower().replace("-", "")[:18], "ms7q2" + TAG.lower().replace("-", "")[:18]
    qi1_id, qi2_id = "ms7i1" + TAG.lower().replace("-", "")[:18], "ms7i2" + TAG.lower().replace("-", "")[:18]
    insert_row(db_path, "quotes", {"id": quote_id, "organization_id": org_id,
                                   "rfq_id": rfq2_id, "number": f"Q-{TAG}",
                                   "title": f"КП MS7 {TAG}", "status": "DRAFT"})
    insert_row(db_path, "quote_versions", {"id": v1_id, "organization_id": org_id,
                                           "quote_id": quote_id, "version_number": 1,
                                           "status": "APPROVED"})
    insert_row(db_path, "quote_versions", {"id": v2_id, "organization_id": org_id,
                                           "quote_id": quote_id, "version_number": 2,
                                           "status": "DRAFT"})
    insert_row(db_path, "quote_items", {"id": qi1_id, "quote_version_id": v1_id,
                                        "requirement_id": r1, "quantity": 4, "unit_price": 1000,
                                        "description": "историческая позиция"})
    insert_row(db_path, "quote_items", {"id": qi2_id, "quote_version_id": v2_id,
                                        "requirement_id": r1, "quantity": 4, "unit_price": 1000,
                                        "description": "текущая позиция"})
    link_id = "ms7l" + TAG.lower().replace("-", "")[:20]
    insert_row(db_path, "requirement_extract_links", {
        "id": link_id, "organization_id": org_id,
        "old_requirement_id": r1, "new_requirement_id": r2,
        "basis": "ARTICLE_EXACT", "decision": "SUPERSEDED",
        "status": "NEEDS_REVIEW",
    })
    st, body = api.try_req("POST", f"/rfqs/extract-links/{link_id}/review",
                           {"action": "CONFIRM", "note": "преемник подтверждён"})
    moved = body["data"].get("moved") if st == 200 else []
    check("C1. CONFIRM → 200, moved содержит quote_item текущей версии",
          st == 200 and any(str(m).startswith("quote_item:") for m in moved),
          f"status={st} moved={moved}")
    qi2 = db_q(db_path, "SELECT requirement_id FROM quote_items WHERE id=?", (qi2_id,))
    qi1 = db_q(db_path, "SELECT requirement_id FROM quote_items WHERE id=?", (qi1_id,))
    check("C2. Позиция ТЕКУЩЕЙ версии перепривязана на преемника (r2)",
          qi2 and qi2[0][0] == r2, f"qi2={qi2}")
    check("C3. Позиция ИСТОРИЧЕСКОЙ версии не изменена (r1)",
          qi1 and qi1[0][0] == r1, f"qi1={qi1}")
    check("C4. Уточнения/классификация: moved содержит минимум один тип переноса",
          bool(moved), f"moved={moved}")


if __name__ == "__main__":
    if STANDALONE:
        with isolated_backend() as mc:
            os.environ["MC_SMOKE_BASE"] = mc.base
            os.environ["MC_SMOKE_HEALTH"] = mc.health
            os.environ["MC_DB_PATH"] = mc.db_path
            from smoke_common import Api  # noqa: E402
            api = Api()
            register(api, f"owner-{TAG.lower()}@ms7.example.com", f"{TAG}-org")
            run_suite(api, mc.db_path)
    else:
        from smoke_common import Api  # noqa: E402
        api = Api()
        register(api, f"owner-{TAG.lower()}@ms7.example.com", f"{TAG}-org")
        run_suite(api, MC_DB)

    print(f"\n=== MS7 S7: {CHECKS['n'] - len(failures)}/{CHECKS['n']} PASS ===")
    if failures:
        print("FAILURES:")
        for f in failures:
            print(" -", f)
        sys.exit(1)
    print("MS7 S7 ALL PASS")
