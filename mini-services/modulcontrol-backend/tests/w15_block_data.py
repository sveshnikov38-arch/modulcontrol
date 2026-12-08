#!/usr/bin/env python3
"""W15 BLOCK D — модели/retention/Invoice/приватность/AI-политика/saved-views
(реестр W15: R-09-006, R-09-033, R-02-061, R-03-061, R-13-067, R-03-072,
R-13-071, R-06-049).

Секции (изолированный контур, живой backend :3010 и рабочая БД не используются):
  D1  R-09-006: created_by/updated_by — общий миксин, центральный стамповщик:
      создание через API → created_by = текущий пользователь; старые строки →
      NULL без падений; PATCH → updated_by.
  D2  R-09-033: персистентные ProjectHealthFinding: синхронизация при
      пересчёте health, идемпотентность, lazy-бэкфилл из кэшированных
      компонентов (once-флаг в settings организации).
  D3  R-02-061: multi-company изоляция: данные компании A не видны
      пользователю компании B (projects/documents/purchase-orders: списки и
      детали).
  D4  R-03-061 + R-13-067: доменная retention-политика (валидация доменов,
      dry_run/apply/идемпотентность, documents → soft-delete, per-classification
      overrides — приватный класс защищён от базового срока).
  D5  R-03-072: Invoice: жизненный цикл DRAFT→ISSUED→PAID/VOID, уникальность
      номера per org, права (finance.*), org-изоляция.
  D6  R-13-071: AI provider policy enforcement: blocked/allowed → POLICY_BLOCKED,
      max_context → POLICY_CONTEXT_EXCEEDED, budget → POLICY_BUDGET_EXCEEDED;
      e2e на детерминированном провайдере (assistant/chat → task FAILED).
  D7  R-06-049: saved_views visibility: MY/TEAM/COMPANY, фильтрация списков,
      права записи (MY — автор; TEAM/COMPANY — автор или admin), валидация.

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/w15_block_data.py
"""
from __future__ import annotations

import asyncio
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
sys.path.insert(0, str(BACKEND_DIR / "tests"))

from smoke_common import Api, register_or_login  # noqa: E402

DB_PATH = os.environ.get("MC_DB_PATH", "")
BASE = os.environ.get("MC_SMOKE_BASE", "")
if not BASE or not DB_PATH:
    raise SystemExit("запуск только через tests/run_isolated.py")
# In-process обращения к app.* (unit-вызовы gateway/retention) должны смотреть
# в ту же изолированную БД, что и изолированный backend.
os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{DB_PATH}"
os.environ["DATABASE_URL"] = os.environ["MC_DATABASE_URL"]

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


def db_exec(sql: str, args: tuple = ()) -> None:
    """Прямая запись в изолированную БД (подготовка fixture-строк: backdating и пр.)."""
    con = sqlite3.connect(DB_PATH)
    try:
        con.execute(sql, args)
        con.commit()
    finally:
        con.close()


def _days_ago(days: int) -> str:
    return (dt.datetime.utcnow() - dt.timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S.%f")


def _now() -> str:
    return dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S.%f")


def _items(body: dict) -> list[dict]:
    data = body.get("data")
    return data if isinstance(data, list) else (data or {}).get("items", [])


def _set_org_setting(org_id: str, key: str, value) -> None:
    """Полная замена ключа в settings организации (каждый вызов передаёт полный config)."""
    row = db_rows("SELECT settings FROM organizations WHERE id = ?", (org_id,))
    settings = json.loads(row[0][0]) if row and row[0][0] else {}
    settings[key] = value
    db_exec("UPDATE organizations SET settings = ? WHERE id = ?",
            (json.dumps(settings, ensure_ascii=False), org_id))


# ----------------------------------------------------------------- D1

def d1_audit_by(api: Api, org: dict, user_id: str) -> str:
    print("\n▶ D1. R-09-006: created_by/updated_by — общий миксин + центральный стамповщик")
    # 1.1 Колонки физически существуют у ключевых таблиц-наследников миксина
    # (Notification/AuditLog — журналы НЕ наследуют Timestamps: только created_at —
    # созд_by там не требуется контрактом ТЗ 9.6)
    for table in ("projects", "documents", "quotes", "organizations", "saved_views",
                  "users", "clients"):
        cols = {r[1] for r in db_rows(f"PRAGMA table_info({table})")}
        check(f"D1.cols {table}.created_by/updated_by", {"created_by", "updated_by"} <= cols)
    vis = {r[1] for r in db_rows("PRAGMA table_info(saved_views)")}
    check("D1.cols saved_views.visibility (R-06-049)", "visibility" in vis)

    # 1.2 Старые объекты (созданы до/вне контекста пользователя) → NULL без падений
    users_created = db_rows("SELECT created_by, updated_by FROM users LIMIT 1")[0]
    check("D1.legacy users.created_by/updated_by NULL (без падений)",
          users_created == (None, None), str(users_created))

    # 1.3 Создание через API → created_by = текущий пользователь
    project = api.data("POST", "/projects", {"name": "W15D audit-by", "number": "PRJ-D1"})
    project_id = project["id"]
    row = db_rows("SELECT created_by, updated_by FROM projects WHERE id = ?", (project_id,))[0]
    check("D1.api project.created_by = текущий пользователь", row[0] == user_id, f"{row} vs {user_id}")
    check("D1.api project.updated_by тоже проставлен при создании", row[1] == user_id, str(row))

    # 1.4 PATCH → updated_by = текущий пользователь
    api.data("PATCH", f"/projects/{project_id}", {"description": "updated by D1"})
    row = db_rows("SELECT created_by, updated_by FROM projects WHERE id = ?", (project_id,))[0]
    check("D1.patch project.updated_by = текущий пользователь",
          row[1] == user_id, f"{row} vs {user_id}")
    check("D1.patch created_by не перетёрт", row[0] == user_id, str(row))
    return project_id


# ----------------------------------------------------------------- D2

def d2_health_findings(api: Api, org: dict, project_id: str) -> None:
    print("\n▶ D2. R-09-033: персистентные health-findings + lazy-бэкфилл")
    api.data("GET", f"/projects/{project_id}/health")
    body = api.data("GET", f"/projects/{project_id}/health-findings")
    check("D2.health-findings 200 + findings", isinstance(body.get("findings"), list))
    findings = body.get("findings") or []
    check("D2.findings непусты после пересчёта health", len(findings) >= 1,
          f"total={body.get('total')}")
    if findings:
        first = findings[0]
        check("D2.finding структура (category/severity/reason/evidence)",
              all(k in first for k in ("category", "severity", "reason", "evidence")))
        check("D2.finding severity валиден",
              first["severity"] in ("HEALTHY", "WARNING", "CRITICAL", "UNKNOWN"), str(first["severity"]))
    db_count = db_rows("SELECT COUNT(*) FROM project_health_findings WHERE project_id = ?",
                       (project_id,))[0][0]
    check("D2.findings персистентны в БД", db_count == len(findings),
          f"db={db_count} api={len(findings)}")
    ev = db_rows("SELECT evidence FROM project_health_findings WHERE project_id = ? LIMIT 1",
                 (project_id,))
    check("D2.finding evidence JSON", ev and isinstance(json.loads(ev[0][0]), dict))

    # Идемпотентность: повторный пересчёт не плодит дублей
    api.data("GET", f"/projects/{project_id}/health")
    body2 = api.data("GET", f"/projects/{project_id}/health-findings")
    check("D2.повторный пересчёт — без дублей", len(body2.get("findings") or []) == len(findings),
          f"{len(body2.get('findings') or [])} vs {len(findings)}")

    # Lazy-бэкфилл: проект B с кэшированными компонентами (без вызова /health)
    pb = api.data("POST", "/projects", {"name": "W15D backfill", "number": "PRJ-D2B"})
    db_exec("INSERT INTO project_health_components (id, project_id, dimension, status, explanation, reasons, calculated_at) "
            "VALUES (?, ?, 'FINANCIAL', 'WARNING', 'кэшированное объяснение', ?, ?)",
            (str(uuid.uuid4()), pb["id"],
             json.dumps([{"source_type": "SYSTEM", "source_id": "FINANCIAL",
                          "text": "backfill reason: запас бюджета 4%"}], ensure_ascii=False),
             _now()))
    body_b = api.data("GET", f"/projects/{pb['id']}/health-findings")
    reasons = [f["reason"] for f in (body_b.get("findings") or [])]
    check("D2.lazy-бэкфилл: находка создана из кэшированного компонента",
          any("backfill reason" in r for r in reasons), str(reasons)[:200])
    flag = db_rows("SELECT settings FROM organizations WHERE id = ?", (org["id"],))[0][0]
    flag_ok = pb["id"] in ((json.loads(flag) or {}).get("health_findings_backfill") or []) if flag else False
    check("D2.once-флаг бэкфилла в settings организации", flag_ok)
    body_b2 = api.data("GET", f"/projects/{pb['id']}/health-findings")
    check("D2.повторное чтение после бэкфилла идемпотентно",
          len(body_b2.get("findings") or []) == len(body_b.get("findings") or []))


# ----------------------------------------------------------------- D3

def d3_multi_company(api_a: Api, org_a: dict, project_id: str) -> None:
    print("\n▶ D3. R-02-061: multi-company изоляция (компания A ≠ компания B)")
    # Компания B: отдельная регистрация = отдельная организация
    suffix = uuid.uuid4().hex[:8]
    api_b_root = Api()
    st, body = api_b_root.try_req("POST", "/auth/register", {
        "email": f"w15d-orgb-{suffix}@example.com", "password": "w15d-Pass-2026",
        "first_name": "Org", "last_name": "B", "organization_name": "W15D Компания B"})
    check("D3.регистрация компании B", st == 200, str(body)[:200])
    token_b = body["data"]["access_token"]
    api_b = Api(token_b)

    # Фикстуры компании A: документ (прямая вставка) + purchase-order (API:
    # PO требует supplier_id — создаём поставщика через API, закупочный канон
    # проходит штатный путь _po_finance_sync)
    doc_id = str(uuid.uuid4())
    db_exec("INSERT INTO documents (id, organization_id, document_type, name, status, source, "
            "review_required, created_at, updated_at) VALUES (?,?,?,?,?,?,0,?,?)",
            (doc_id, org_a["id"], "OTHER", "W15D-D3 secret doc", "READY", "UPLOAD", _now(), _now()))
    supplier = api_a.data("POST", "/suppliers", {"name": f"W15D Supplier {suffix}"})
    po = api_a.data("POST", "/purchase-orders", {
        "supplier_id": supplier["id"], "number": f"PO-D3-{suffix}"})
    po_id = po["id"]

    # 3.1 Список проектов B не содержит проект A
    projects_b = _items(api_b.req("GET", "/projects")[1])
    check("D3.projects B без данных A", project_id not in [p["id"] for p in projects_b],
          f"n={len(projects_b)}")
    # 3.2 Детали проекта A для B → 404
    st, _ = api_b.try_req("GET", f"/projects/{project_id}")
    check("D3.project A detail для B → 404", st == 404, str(st))
    # 3.3 Документы A не видны B (список + деталь)
    docs_b = _items(api_b.req("GET", "/documents")[1])
    check("D3.documents B без данных A", doc_id not in [d["id"] for d in docs_b],
          f"n={len(docs_b)}")
    st, _ = api_b.try_req("GET", f"/documents/{doc_id}")
    check("D3.document A detail для B → 404", st == 404, str(st))
    # 3.4 Purchase orders A не видны B (список + деталь)
    pos_b = _items(api_b.req("GET", "/purchase-orders")[1])
    check("D3.purchase-orders B без данных A", po_id not in [p["id"] for p in pos_b],
          f"n={len(pos_b)}")
    st, _ = api_b.try_req("GET", f"/purchase-orders/{po_id}")
    check("D3.purchase-order A detail для B → 404", st == 404, str(st))
    # 3.5 Обратное: у A данные видны (санити — фильтр не «съел» свои данные)
    docs_a = _items(api_a.req("GET", "/documents")[1])
    check("D3.saniti: свои данные A видны A", doc_id in [d["id"] for d in docs_a])


# ----------------------------------------------------------------- D4

def d4_retention(api: Api, org: dict, user_id: str) -> None:
    print("\n▶ D4. R-03-061 + R-13-067: доменная retention-политика (dry_run/apply/overrides)")
    # 4.1 Валидация доменов
    st, _ = api.try_req("PUT", "/admin/retention-policy",
                        {"policy": {"unknown_domain": {"days": 10, "enabled": True}}})
    check("D4.неизвестный домен → 422", st == 422, str(st))
    st, _ = api.try_req("PUT", "/admin/retention-policy",
                        {"policy": {"logs": {"days": 0, "enabled": True}}})
    check("D4.days=0 → 422", st == 422, str(st))
    st, body = api.try_req("PUT", "/admin/retention-policy", {"policy": {
        "documents": {"days": 365, "enabled": True,
                      "overrides": {"CONTRACT": {"days": 3000, "enabled": True}}},
        "logs": {"days": 180, "enabled": True},
        "notifications": {"days": 90, "enabled": True},
        "emails": {"days": 365, "enabled": False},
    }})
    check("D4.валидная политика сохранена", st == 200 and body["data"]["policy"]["logs"]["days"] == 180,
          str(body)[:200])

    got = api.data("GET", "/admin/retention-policy")
    check("D4.GET policy отражает домены", set(got["policy"]) >= {"documents", "logs", "emails",
                                                                  "notifications", "audit"})

    # Фикстуры: старое/свежее уведомление, старый AiRun, старые документы
    owner_user = db_rows("SELECT id FROM users WHERE id = ?", (user_id,))
    user_fk = owner_user[0][0] if owner_user else None
    notif_old, notif_new = str(uuid.uuid4()), str(uuid.uuid4())
    for nid, created in ((notif_old, _days_ago(200)), (notif_new, _now())):
        db_exec("INSERT INTO notifications (id, organization_id, user_id, type, severity, title, "
                "priority, created_at) VALUES (?,?,?,?,?,?,?,?)",
                (nid, org["id"], user_fk, "SYSTEM_ALERT", "INFO", f"retention {nid[:6]}", "NORMAL", created))
    run_old = str(uuid.uuid4())
    db_exec("INSERT INTO ai_runs (id, organization_id, provider, model, status, started_at, cost) "
            "VALUES (?,?,?,?,?,?,1.0)", (run_old, org["id"], "mock", "test-model", "COMPLETED", _days_ago(400)))

    doc_plain, doc_contract = str(uuid.uuid4()), str(uuid.uuid4())
    db_exec("INSERT INTO documents (id, organization_id, document_type, name, status, source, "
            "review_required, created_at, updated_at) VALUES (?,?,?,?,?,?,0,?,?)",
            (doc_plain, org["id"], "OTHER", "old plain doc", "READY", "UPLOAD", _days_ago(400), _now()))
    db_exec("INSERT INTO documents (id, organization_id, document_type, name, status, source, "
            "review_required, classification, created_at, updated_at) VALUES (?,?,?,?,?,?,0,?,?,?)",
            (doc_contract, org["id"], "CONTRACT", "old contract doc", "READY", "UPLOAD",
             json.dumps({"type": "CONTRACT", "confidence": 0.9}), _days_ago(400), _now()))

    # 4.2 dry_run: кандидаты считаются, ничего не удаляется
    dry = api.data("POST", "/admin/retention/apply?dry_run=true")
    dom = dry["domains"]
    check("D4.dry_run notifications = 1", dom["notifications"]["candidates"] == 1, str(dom["notifications"]))
    check("D4.dry_run logs (ai_runs) = 1", dom["logs"]["candidates"] == 1, str(dom["logs"]))
    check("D4.dry_run documents = 1 (CONTRACT защищён override)",
          dom["documents"]["candidates"] == 1, str(dom["documents"]))
    check("D4.dry_run emails = 0 (enabled=false)", dom["emails"]["candidates"] == 0, str(dom["emails"]))
    check("D4.dry_run не удаляет", dry["total_deleted"] == 0)
    check("D4.dry_run: строки на месте",
          len(db_rows("SELECT 1 FROM notifications WHERE id = ?", (notif_old,))) == 1 and
          len(db_rows("SELECT 1 FROM ai_runs WHERE id = ?", (run_old,))) == 1)

    # 4.3 apply: мягкое/жёсткое удаление по типу
    applied = api.data("POST", "/admin/retention/apply?dry_run=false")
    check("D4.apply notifications hard = 1", applied["domains"]["notifications"]["deleted"] == 1)
    check("D4.apply logs hard = 1", applied["domains"]["logs"]["deleted"] == 1)
    check("D4.apply documents soft = 1", applied["domains"]["documents"]["deleted"] == 1)
    check("D4.apply: уведомление удалено",
          len(db_rows("SELECT 1 FROM notifications WHERE id = ?", (notif_old,))) == 0)
    check("D4.apply: свежее уведомление не тронуто",
          len(db_rows("SELECT 1 FROM notifications WHERE id = ?", (notif_new,))) == 1)
    check("D4.apply: ai_run удалён", len(db_rows("SELECT 1 FROM ai_runs WHERE id = ?", (run_old,))) == 0)
    doc_row = db_rows("SELECT deleted_at FROM documents WHERE id = ?", (doc_plain,))
    check("D4.documents → мягкое удаление (deleted_at проставлен, строка на месте)",
          doc_row and doc_row[0][0] is not None)
    contract_row = db_rows("SELECT deleted_at FROM documents WHERE id = ?", (doc_contract,))
    check("D4.R-13-067 override: CONTRACT-документ защищён (deleted_at NULL)",
          contract_row and contract_row[0][0] is None, str(contract_row))

    # 4.4 Идемпотентность повторного apply
    again = api.data("POST", "/admin/retention/apply?dry_run=true")
    check("D4.идемпотентность: повторный dry_run = 0 кандидатов",
          again["total_candidates"] == 0, str(again["domains"]))

    # 4.5 Аудит применения
    audit_rows = db_rows("SELECT COUNT(*) FROM audit_logs WHERE entity_type='organization' "
                         "AND action='RETENTION_DOMAIN_APPLY' AND organization_id = ?", (org["id"],))
    check("D4.audit RETENTION_DOMAIN_APPLY зафиксирован", audit_rows and audit_rows[0][0] >= 1)


# ----------------------------------------------------------------- D5

def d5_invoices(api: Api, org: dict, user_id: str, viewer_api: Api | None) -> None:
    print("\n▶ D5. R-03-072: Invoice — жизненный цикл, права, изоляция")
    inv = api.data("POST", "/invoices", {"number": "INV-D5-001", "amount": 2990.0,
                                         "plan": "PRO_MONTHLY", "currency": "RUB",
                                         "period_start": "2026-11-01T00:00:00",
                                         "period_end": "2026-11-30T00:00:00",
                                         "meta": {"source": "w15d-test"}})
    check("D5.create DRAFT", inv["status"] == "DRAFT" and inv["number"] == "INV-D5-001", str(inv)[:160])
    row = db_rows("SELECT created_by, organization_id, amount FROM invoices WHERE id = ?",
                  (inv["id"],))[0]
    check("D5.created_by = создатель (R-09-006 сквозная)", row[0] == user_id, str(row))
    check("D5.amount Numeric", abs(float(row[2]) - 2990.0) < 0.001, str(row))

    st, body = api.try_req("POST", "/invoices", {"number": "INV-D5-001"})
    check("D5.дубль номера → 409 INVOICE_NUMBER_EXISTS",
          st == 409 and body.get("error", {}).get("code") == "INVOICE_NUMBER_EXISTS", f"{st} {str(body)[:120]}")

    lst = _items(api.req("GET", "/invoices?status=DRAFT")[1])
    check("D5.list filter status=DRAFT", inv["id"] in [i["id"] for i in lst])
    st, _ = api.try_req("GET", f"/invoices/{uuid.uuid4()}")
    check("D5.detail чужого/несуществующего id → 404", st == 404, str(st))

    patched = api.data("PATCH", f"/invoices/{inv['id']}", {"amount": 23900.0, "plan": "PRO_YEARLY"})
    check("D5.patch DRAFT (amount/plan)", float(patched["amount"]) == 23900.0 and patched["plan"] == "PRO_YEARLY")

    issued = api.data("POST", f"/invoices/{inv['id']}/transition", {"to_status": "ISSUED"})
    check("D5.DRAFT → ISSUED, issued_at", issued["status"] == "ISSUED" and issued["issued_at"], str(issued)[:160])
    st, _ = api.try_req("PATCH", f"/invoices/{inv['id']}", {"amount": 1.0})
    check("D5.patch после выпуска → 409 INVOICE_IMMUTABLE", st == 409, str(st))
    paid = api.data("POST", f"/invoices/{inv['id']}/transition", {"to_status": "PAID"})
    check("D5.ISSUED → PAID, paid_at", paid["status"] == "PAID" and paid["paid_at"])
    st, _ = api.try_req("POST", f"/invoices/{inv['id']}/transition", {"to_status": "VOID", "reason": "x"})
    check("D5.PAID → VOID → 409 (терминальный)", st == 409, str(st))

    inv2 = api.data("POST", "/invoices", {"number": "INV-D5-002", "amount": 100.0})
    st, body = api.try_req("POST", f"/invoices/{inv2['id']}/transition", {"to_status": "VOID"})
    check("D5.VOID без reason → 422", st == 422, f"{st} {str(body)[:120]}")
    voided = api.data("POST", f"/invoices/{inv2['id']}/transition",
                      {"to_status": "VOID", "reason": "ошибочно создан"})
    check("D5.DRAFT → VOID с reason", voided["status"] == "VOID" and voided["void_reason"])

    inv3 = api.data("POST", "/invoices", {"number": "INV-D5-003", "amount": 5.0})
    st, _ = api.try_req("POST", f"/invoices/{inv3['id']}/transition", {"to_status": "PAID"})
    check("D5.DRAFT → PAID нелегален → 409", st == 409, str(st))
    st, _ = api.try_req("DELETE", f"/invoices/{inv['id']}")
    check("D5.delete выпущенного → 409", st == 409, str(st))
    st, _ = api.try_req("DELETE", f"/invoices/{inv3['id']}")
    check("D5.delete DRAFT → 200", st == 200, str(st))
    check("D5.delete: строка удалена",
          len(db_rows("SELECT 1 FROM invoices WHERE id = ?", (inv3["id"],))) == 0)

    # Аудит перехода
    audit_rows = db_rows("SELECT COUNT(*) FROM audit_logs WHERE entity_type='invoice' "
                         "AND action='TRANSITION' AND organization_id = ?", (org["id"],))
    check("D5.audit TRANSITION зафиксирован", audit_rows and audit_rows[0][0] >= 3,
          str(audit_rows))

    # Изоляция: пользователь компании B не видит счёт A
    suffix = uuid.uuid4().hex[:8]
    api_b_root = Api()
    st, body = api_b_root.try_req("POST", "/auth/register", {
        "email": f"w15d-inv-{suffix}@example.com", "password": "w15d-Pass-2026",
        "first_name": "Inv", "last_name": "B", "organization_name": "W15D Inv B"})
    api_b = Api(body["data"]["access_token"])
    lst_b = _items(api_b.req("GET", "/invoices")[1])
    check("D5.изоляция: список B пуст", lst_b == [], str(lst_b)[:120])
    st, _ = api_b.try_req("GET", f"/invoices/{inv['id']}")
    check("D5.изоляция: detail счёта A для B → 404", st == 404, str(st))

    # Права: VIEWER читает, но не создаёт/не переводит
    if viewer_api is not None:
        st, _ = viewer_api.try_req("POST", "/invoices", {"number": "INV-VIEWER"})
        check("D5.права: VIEWER create → 403", st == 403, str(st))
        st, _ = viewer_api.try_req("POST", f"/invoices/{inv2['id']}/transition", {"to_status": "ISSUED"})
        check("D5.права: VIEWER transition → 403", st == 403, str(st))
        st, _ = viewer_api.try_req("GET", "/invoices")
        check("D5.права: VIEWER read → 200", st == 200, str(st))


# ----------------------------------------------------------------- D6

def d6_ai_policy(api: Api, org: dict) -> None:
    print("\n▶ D6. R-13-071: AI provider policy enforcement (детерминированный провайдер)")
    from app.core.config import settings as app_settings

    current_model = app_settings.ai_model_fast
    org_id = org["id"]

    async def _generate():
        from app.ai.gateway import generate
        from app.core.db import SessionLocal

        async with SessionLocal() as session:
            return await generate(session, organization_id=org_id, agent_code="TEST_AGENT",
                                  task_type="TEST", entity_type=None, entity_id=None,
                                  system_prompt="W15D policy test", user_prompt="ping",
                                  mock_value={"ok": True})

    async def _try_generate():
        from app.core.errors import BusinessRuleBlocked

        try:
            await _generate()
            return None
        except BusinessRuleBlocked as exc:
            return exc.code
        except Exception as exc:  # noqa: BLE001 — честно показать неожиданное
            return f"UNEXPECTED:{type(exc).__name__}:{exc}"[:120]

    # 6.1 без политики — вызов проходит (детерминированный mock)
    _set_org_setting(org_id, "ai_provider_policy", {})
    code = asyncio.run(_try_generate())
    check("D6.без политики generate проходит (mock)", code is None, str(code))

    # 6.2 blocked_models → POLICY_BLOCKED
    _set_org_setting(org_id, "ai_provider_policy", {"blocked_models": [current_model]})
    code = asyncio.run(_try_generate())
    check("D6.blocked → POLICY_BLOCKED", code == "POLICY_BLOCKED", str(code))

    # 6.3 allowed_models без текущей модели → POLICY_BLOCKED
    _set_org_setting(org_id, "ai_provider_policy",
                     {"blocked_models": [], "allowed_models": ["other-model-xyz"]})
    code = asyncio.run(_try_generate())
    check("D6.allowed-фильтр → POLICY_BLOCKED", code == "POLICY_BLOCKED", str(code))

    # 6.4 max_context_tokens → POLICY_CONTEXT_EXCEEDED (промпты ~5 токенов оценки)
    _set_org_setting(org_id, "ai_provider_policy",
                     {"blocked_models": [], "max_context_tokens": 3})
    code = asyncio.run(_try_generate())
    check("D6.max_context → POLICY_CONTEXT_EXCEEDED", code == "POLICY_CONTEXT_EXCEEDED", str(code))

    # 6.5 ai_budget_usd + существующий расход → POLICY_BUDGET_EXCEEDED
    db_exec("INSERT INTO ai_runs (id, organization_id, provider, model, status, started_at, cost) "
            "VALUES (?,?,?,?,?,?,5.0)",
            (str(uuid.uuid4()), org_id, "mock", current_model, "COMPLETED", _now()))
    _set_org_setting(org_id, "ai_provider_policy",
                     {"blocked_models": [], "max_context_tokens": 0, "ai_budget_usd": 1.0})
    code = asyncio.run(_try_generate())
    check("D6.budget → POLICY_BUDGET_EXCEEDED", code == "POLICY_BUDGET_EXCEEDED", str(code))

    # 6.6 e2e: assistant/chat с политикой — раннер ASSISTANT честно падает на
    # детерминированный fallback (контракт раннера), НО вызов модели не происходит:
    # ни одной новой записи ai_run (gateway отказал ДО вызова провайдера)
    _set_org_setting(org_id, "ai_provider_policy", {"blocked_models": [current_model]})
    runs_before = db_rows("SELECT COUNT(*) FROM ai_runs WHERE organization_id = ?", (org_id,))[0][0]
    st, _ = api.try_req("POST", "/assistant/chat", {"message": "проверка политики"})
    check("D6.e2e assistant/chat обработан (200, детерминированный fallback)", st == 200, str(st))
    runs_after = db_rows("SELECT COUNT(*) FROM ai_runs WHERE organization_id = ?", (org_id,))[0][0]
    check("D6.e2e вызов модели заблокирован: ai_runs не добавилось", runs_after == runs_before,
          f"before={runs_before} after={runs_after}")

    # 6.7 политика снята → модель вызывается и журналируется
    _set_org_setting(org_id, "ai_provider_policy", {})
    st, body = api.try_req("POST", "/assistant/chat", {"message": "проверка после снятия"})
    runs_final = db_rows("SELECT COUNT(*) FROM ai_runs WHERE organization_id = ?", (org_id,))[0][0]
    task2 = db_rows("SELECT status FROM ai_tasks WHERE organization_id = ? "
                    "ORDER BY created_at DESC LIMIT 1", (org_id,))
    check("D6.после снятия политики задача COMPLETED и ai_run залогирован",
          st == 200 and task2 and task2[0][0] == "COMPLETED" and runs_final == runs_after + 1,
          f"{st} {str(task2)} runs={runs_final}/{runs_after}")


# ----------------------------------------------------------------- D7

def d7_saved_views(api: Api, org: dict, viewer_api: Api | None) -> None:
    print("\n▶ D7. R-06-049: saved_views visibility (MY/TEAM/COMPANY)")
    team_view = api.data("POST", "/saved-views", {
        "resource": "projects", "name": "W15D team view", "visibility": "TEAM",
        "filters": {"status": "ACTIVE"}})
    check("D7.create TEAM", team_view.get("visibility") == "TEAM", str(team_view)[:160])
    my_view = api.data("POST", "/saved-views", {
        "resource": "projects", "name": "W15D my view", "visibility": "MY"})
    check("D7.create MY (default MY)", my_view.get("visibility") == "MY")
    company_view = api.data("POST", "/saved-views", {
        "resource": "rfqs", "name": "W15D company view", "visibility": "COMPANY"})
    check("D7.create COMPANY", company_view.get("visibility") == "COMPANY")

    st, _ = api.try_req("POST", "/saved-views", {
        "resource": "projects", "name": "W15D bad", "visibility": "WORLD"})
    check("D7.невалидная visibility → 422", st == 422, str(st))

    lst = _items(api.req("GET", "/saved-views?resource=projects")[1])
    ids = [v["id"] for v in lst]
    check("D7.свои MY+TEAM видны автору", my_view["id"] in ids and team_view["id"] in ids)

    if viewer_api is None:
        return
    v_list = _items(viewer_api.req("GET", "/saved-views")[1])
    v_ids = [v["id"] for v in v_list]
    check("D7.VIEWER видит TEAM-вид", team_view["id"] in v_ids, str(v_ids)[:160])
    check("D7.VIEWER видит COMPANY-вид", company_view["id"] in v_ids)
    check("D7.VIEWER НЕ видит чужую MY-вид", my_view["id"] not in v_ids)
    check("D7.VIEWER видит и свои views", all(v.get("visibility") in ("MY", "TEAM", "COMPANY") for v in v_list))

    # Права записи: MY — только автор; TEAM/COMPANY — автор или admin
    st, _ = viewer_api.try_req("PATCH", f"/saved-views/{my_view['id']}", {"name": "hack"})
    check("D7.VIEWER PATCH чужой MY → 404 (существование не раскрывается)", st == 404, str(st))
    st, _ = viewer_api.try_req("PATCH", f"/saved-views/{team_view['id']}", {"name": "renamed by viewer"})
    check("D7.VIEWER PATCH чужой TEAM (не admin) → 403", st == 403, str(st))
    st, _ = viewer_api.try_req("DELETE", f"/saved-views/{team_view['id']}")
    check("D7.VIEWER DELETE чужой TEAM → 403", st == 403, str(st))
    st, _ = api.try_req("PATCH", f"/saved-views/{team_view['id']}", {"name": "W15D team view v2"})
    check("D7.admin (владелец-org) PATCH чужой TEAM → 200", st == 200, str(st))

    # VIEWER создаёт свою TEAM-вид; admin меняет содержимое, но не visibility; автор — visibility
    v_team = viewer_api.data("POST", "/saved-views", {
        "resource": "issues", "name": "viewer team", "visibility": "TEAM"})
    st, _ = api.try_req("PATCH", f"/saved-views/{v_team['id']}", {"visibility": "MY"})
    check("D7.visibility меняет только автор (admin ≠ автор → 403)", st == 403, str(st))
    st, _ = api.try_req("PATCH", f"/saved-views/{v_team['id']}", {"filters": {"status": "NEW"}})
    check("D7.admin меняет содержимое TEAM-вида → 200", st == 200, str(st))
    st, _ = viewer_api.try_req("PATCH", f"/saved-views/{v_team['id']}", {"visibility": "MY"})
    check("D7.автор меняет visibility своей → 200", st == 200, str(st))
    v_list2 = _items(api.req("GET", "/saved-views?resource=issues")[1])
    check("D7.после MY-понижения вид скрыт от admin", v_team["id"] not in [v["id"] for v in v_list2])

    # Удаления: свою — любой, чужую TEAM/COMPANY — admin
    st, _ = viewer_api.try_req("DELETE", f"/saved-views/{v_team['id']}")
    check("D7.автор удаляет свою → 200", st == 200, str(st))
    st, _ = api.try_req("DELETE", f"/saved-views/{company_view['id']}")
    check("D7.admin удаляет COMPANY-вид (автор=admin) → 200", st == 200, str(st))
    st, _ = viewer_api.try_req("DELETE", f"/saved-views/{team_view['id']}")
    check("D7.VIEWER delete чужой TEAM → 403", st == 403, str(st))


# ----------------------------------------------------------------- main

def _make_viewer(api: Api, org: dict) -> Api | None:
    """VIEWER-сотрудник организации (права finance.read без create/update,
    admin.settings отсутствует) — для проверок прав D5/D7."""
    role_row = db_rows("SELECT id FROM roles WHERE name='VIEWER' AND organization_id IS NULL LIMIT 1")
    if not role_row:
        print("  [SKIP] роль VIEWER не найдена — проверки прав пропущены")
        return None
    username = f"w15dviewer{uuid.uuid4().hex[:6]}"
    st, body = api.try_req("POST", "/admin/users", {
        "username": username, "password": "w15d-Viewer-2026", "role_id": role_row[0][0],
        "first_name": "View", "last_name": "Only"})
    if st != 200:
        print(f"  [SKIP] создание VIEWER не удалось: {st} {str(body)[:160]}")
        return None
    company_code = body["data"]["company_code"]
    st, body = Api().try_req("POST", "/auth/employee-login", {
        "company_code": company_code, "login": username, "password": "w15d-Viewer-2026"})
    if st != 200:
        print(f"  [SKIP] employee-login не удался: {st} {str(body)[:160]}")
        return None
    return Api(body["data"]["access_token"])


def main() -> int:
    api = Api(register_or_login(Api()))
    me = api.data("GET", "/auth/me")
    org = me["organization"]
    user_id = me["user"]["id"]
    print(f"Изолированный контур: org={org['name']} ({org['id']})")

    project_id = d1_audit_by(api, org, user_id)
    d2_health_findings(api, org, project_id)
    d3_multi_company(api, org, project_id)
    d4_retention(api, org, user_id)
    viewer_api = _make_viewer(api, org)
    d5_invoices(api, org, user_id, viewer_api)
    d6_ai_policy(api, org)
    d7_saved_views(api, org, viewer_api)

    print()
    if failures:
        print(f"W15 BLOCK D: {len(failures)} FAIL из {CHECKS['n']}")
        for f in failures:
            print("  -", f)
        return 1
    print(f"W15 BLOCK D: ALL PASS ({CHECKS['n']} проверок)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
