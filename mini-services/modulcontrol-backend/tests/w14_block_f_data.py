#!/usr/bin/env python3
"""W14 BLOCK F — модель данных (реестр W14: R-04-007, R-04-065, R-09-006,
R-09-084, R-09-085, R-09-086, R-09-092, R-09-095, R-09-104, R-09-106, R-09-033,
R-04-057).

Честный изолированный контракт (ТЗ ч.4 §4.2/4.5/4.56, ч.9 §9.6/9.7/9.35/
9.92/9.93/9.94/9.100/9.103/9.112/9.114):
  F1. DB-уникальности (R-04-007/R-04-065): uq_users_email и uq_suppliers_org_name —
      PRAGMA index_list (unique=1) + прямой INSERT дубликата → IntegrityError;
      API-дубликат поставщика → 409 SUPPLIER_NAME_EXISTS (не 500).
  F2. Теги (R-09-084, ТЗ 9.92): CRUD /tags (org-scope, UNIQUE(org,name)),
      assign/unassign к projects/clients/issues/equipment, фильтрация списков
      ?tag_id=, org-изоляция тегов.
  F3. Пользовательские поля (R-09-085, ТЗ 9.93): определения (типы, SELECT
      options), запись значений с валидацией типов, включение custom_fields
      в ответы сущности.
  F4. Data Quality (R-09-104, ТЗ 9.112): VALID/INCOMPLETE/CONFLICT/UNKNOWN —
      обязательные custom fields + открытые sync-конфликты (Block E).
  F5. CHECK quantity>0/price>=0 и составные индексы (R-09-086/092, миграция 0044):
      SQL схемы содержит CHECK; INSERT quantity=0 → IntegrityError;
      ix_*_org_status/org_project на месте.
  F6. Source Priority (R-09-106, ТЗ 9.114): GET/PUT /source-priority (org-level
      overrides, валидация), применение при разрешении фактов (resolve_facts).
  F7. Retention org-policy (R-09-095, ТЗ 9.103): GET/PUT /retention/policy,
      POST /retention/purge — whitelist mark-and-purge, финансы/аудит нетронуты.
  F8. Health findings (R-09-033, ТЗ 9.35): /projects/{id}/health/findings и
      /system/health/findings — отдельные findings с severity/resolved_at.
  F9. Доменные события (R-04-057, ТЗ 4.50): events + outbox_events атомарно,
      schema_version, org-scope.
  F10. Общие поля (R-09-006, ТЗ 9.6): id/org/created_at/updated_at/created_by/
      updated_by/deleted_at — факт по новым таблицам и ключевым сущностям.

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/w14_block_f_data.py
"""
from __future__ import annotations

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
os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{DB_PATH}"

TAG = "W14F"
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


def db_write(sql: str, args: tuple = ()) -> int:
    """Короткая транзакция записи (доказательство DB-констрейнтов)."""
    con = sqlite3.connect(DB_PATH, timeout=15)
    try:
        con.execute("BEGIN IMMEDIATE")
        cur = con.execute(sql, args)
        con.commit()
        return cur.rowcount
    finally:
        con.close()


def indexes_of(table: str) -> list[tuple]:
    return db_rows(f"PRAGMA index_list({table})")


def index_cols(table: str, name: str) -> list[str]:
    rows = db_rows(f"PRAGMA index_info({name})")
    return [r[2] for r in rows]


def columns_of(table: str) -> set[str]:
    return {r[1] for r in db_rows(f"PRAGMA table_info({table})")}


def insert_violating_row(table: str, overrides: dict[str, object]) -> None:
    """INSERT строки с заданными значениями; NOT NULL-колонки без дефолта
    заполняются типовыми значениями (доказательство CHECK на конкретной строке)."""
    info = db_rows(f"PRAGMA table_info({table})")
    cols, vals = [], []
    for cid, name, ctype, notnull, dflt, pk in info:
        if name in overrides:
            cols.append(name)
            vals.append(overrides[name])
            continue
        if (not notnull and not pk) or dflt is not None:
            continue
        cols.append(name)
        u = ctype.upper()
        if "INT" in u:
            vals.append(1)
        elif "REAL" in u or "FLOA" in u or "DOUB" in u or "NUME" in u:
            vals.append(1.0)
        else:
            vals.append(f"{TAG}-probe-{uuid.uuid4().hex[:8]}")
    placeholders = ", ".join("?" for _ in cols)
    db_write(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({placeholders})",
             tuple(vals))


# ----------------------------------------------------------------- F0 setup

def f0_setup() -> tuple[Api, str]:
    print("\n▶ F0. Изолированный контур: SMOKE-org + вторая организация")
    api = Api(register_or_login(Api()))
    st, body = api.try_req("GET", "/tags")
    check("F0.1 GET /tags → 200 (маршрут Block F зарегистрирован)", st == 200, f"st={st}")
    # Вторая организация — проверки org-изоляции
    other_email = f"w14f-{uuid.uuid4().hex[:8]}@isolated-w14f.ru"
    st, body = api.try_req("POST", "/auth/register", {
        "email": other_email, "password": "w14f-pass-2026",
        "first_name": "W14F", "last_name": "Second", "organization_name": f"W14F org {TAG}"})
    other_token = body.get("data", {}).get("access_token") if st == 200 else ""
    check("F0.2 вторая организация зарегистрирована (org-изоляция)", st == 200 and other_token,
          f"st={st} body={str(body)[:250]}")
    return api, other_token


# ----------------------------------------------------------------- F1

def f1_db_uniqueness(api: Api, org_id: str) -> None:
    print("\n▶ F1. DB-уникальности users.email / suppliers(org,name) (R-04-007, R-04-065)")
    uq_email = [r for r in indexes_of("users") if r[1] == "uq_users_email"]
    check("F1.1 users: уникальный индекс uq_users_email существует",
          bool(uq_email) and bool(uq_email[0][2]), str(indexes_of("users"))[:200])
    check("F1.2 users: колонка индекса — email", index_cols("users", "uq_users_email") == ["email"])
    dup_email = f"dup-{uuid.uuid4().hex[:6]}@w14f.test"
    user_cols = "(id, email, password_hash, first_name, last_name, status, created_at, updated_at)"
    db_write(f"INSERT INTO users {user_cols} VALUES (?, ?, 'x', 'F', '1', 'ACTIVE', "
             "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)", (str(uuid.uuid4()), dup_email))
    try:
        db_write(f"INSERT INTO users {user_cols} VALUES (?, ?, 'x', 'F', '2', 'ACTIVE', "
                 "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)", (str(uuid.uuid4()), dup_email))
        check("F1.3 INSERT дубликата email → IntegrityError (R-04-007)", False, "дубликат принят")
    except sqlite3.IntegrityError as exc:
        check("F1.3 INSERT дубликата email → IntegrityError (R-04-007)", True, str(exc)[:120])

    uq_sup = [r for r in indexes_of("suppliers") if r[1] == "uq_suppliers_org_name"]
    check("F1.4 suppliers: уникальный индекс uq_suppliers_org_name существует",
          bool(uq_sup) and bool(uq_sup[0][2]), str(indexes_of("suppliers"))[:200])
    check("F1.5 suppliers: колонки (organization_id, name)",
          index_cols("suppliers", "uq_suppliers_org_name") == ["organization_id", "name"])
    sname = f"{TAG} Поставщик {uuid.uuid4().hex[:6]}"
    st, body = api.try_req("POST", "/suppliers", {"name": sname})
    supplier_id = (body.get("data") or {}).get("id") if st == 200 else ""
    check("F1.6 POST /suppliers → 200", st == 200 and supplier_id, f"st={st} body={str(body)[:150]}")
    try:
        db_write("INSERT INTO suppliers (id, organization_id, name, default_currency, status, created_at, updated_at) "
                 "VALUES (?, ?, ?, 'RUB', 'ACTIVE', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
                 (str(uuid.uuid4()), org_id, sname))
        check("F1.7 INSERT дубликата (org,name) → IntegrityError (R-04-065)", False, "дубликат принят")
    except sqlite3.IntegrityError as exc:
        check("F1.7 INSERT дубликата (org,name) → IntegrityError (R-04-065)", True, str(exc)[:120])
    st, body = api.try_req("POST", "/suppliers", {"name": sname})
    check("F1.8 API-дубликат имени поставщика → 409 SUPPLIER_NAME_EXISTS (не 500)",
          st == 409 and (body.get("error") or {}).get("code") == "SUPPLIER_NAME_EXISTS",
          f"st={st} body={str(body)[:200]}")


# ----------------------------------------------------------------- F2

def f2_tags(api: Api, other_token: str, org_id: str) -> dict:
    print("\n▶ F2. Теги: CRUD, привязка, фильтрация, org-изоляция (R-09-084)")
    tables = {r[0] for r in db_rows("SELECT name FROM sqlite_master WHERE type='table'")}
    check("F2.1 таблицы tags + entity_tags в схеме", {"tags", "entity_tags"} <= tables)
    st, body = api.try_req("POST", "/tags", {"name": f"Логистика {TAG}", "color": "#3366CC"})
    tag_id = (body.get("data") or {}).get("id")
    check("F2.2 POST /tags → 200 (admin.settings)", st == 200 and tag_id, f"st={st} body={str(body)[:150]}")
    st, body = api.try_req("POST", "/tags", {"name": f"Логистика {TAG}"})
    check("F2.3 дубликат имени тега → 409 TAG_EXISTS",
          st == 409 and (body.get("error") or {}).get("code") == "TAG_EXISTS", f"st={st}")

    st, body = api.try_req("POST", "/clients", {"name": f"{TAG} client tags"})
    client_id = (body.get("data") or {}).get("id")
    st, body = api.try_req("POST", "/projects", {"name": f"{TAG} project tags"})
    project_id = (body.get("data") or {}).get("id")
    st, body = api.try_req("POST", "/equipment", {"name": f"{TAG} equipment tags"})
    equipment_id = (body.get("data") or {}).get("id")
    st, body = api.try_req("POST", "/issues", {"type": "OTHER", "title": f"{TAG} issue tags",
                                               "project_id": project_id})
    issue_id = (body.get("data") or {}).get("id")
    check("F2.4.1 POST /issues → 200", st == 200 and issue_id,
          f"st={st} body={str(body)[:250]}")
    ok_entities = bool(client_id and project_id and equipment_id and issue_id)
    check("F2.4 ключевые сущности созданы (client/project/equipment/issue)", ok_entities,
          f"client={client_id} project={project_id} eq={equipment_id} issue={issue_id}")

    for etype, eid in (("projects", project_id), ("clients", client_id),
                       ("issues", issue_id), ("equipment", equipment_id)):
        st, body = api.try_req("POST", "/tags/assign",
                               {"entity_type": etype, "entity_id": eid, "tag_ids": [tag_id]})
        names = [t.get("name") for t in (body.get("data") or {}).get("tags", [])]
        check(f"F2.5 assign тега к {etype} → в ответе тег", st == 200 and f"Логистика {TAG}" in names,
              f"st={st} body={str(body)[:150]}")
    st, body = api.try_req("GET", f"/tags/entities/issues/{issue_id}")
    check("F2.6 GET /tags/entities/issues/{id} → тег",
          st == 200 and len((body.get("data") or {}).get("tags", [])) == 1, f"st={st}")

    st, body = api.try_req("GET", f"/projects?tag_id={tag_id}&page_size=50")
    ids = [r.get("id") for r in body.get("data") or []]
    check("F2.7 GET /projects?tag_id= → только тегированный проект",
          st == 200 and project_id in ids and len(ids) == 1, f"st={st} ids={ids}")
    st, body = api.try_req("GET", f"/issues?tag_id={tag_id}&page_size=50")
    ids = [r.get("id") for r in body.get("data") or []]
    check("F2.8 GET /issues?tag_id= → только тегированный issue",
          st == 200 and issue_id in ids and len(ids) == 1,
          f"st={st} ids={ids} err={str(body.get('error'))[:200]}")
    st, body = api.try_req("GET", f"/equipment?tag_id={tag_id}&page_size=50")
    check("F2.9 GET /equipment?tag_id= фильтрует", st == 200 and
          [(r or {}).get("id") for r in body.get("data") or []] == [equipment_id], f"st={st}")

    st, body = api.try_req("GET", "/clients?page_size=50")
    item = next((r for r in body.get("data") or [] if r.get("id") == client_id), None)
    check("F2.10 список клиентов обогащён tags (additive)",
          st == 200 and item is not None and isinstance(item.get("tags"), list)
          and any(t.get("id") == tag_id for t in item["tags"]), f"st={st}")

    other_api = Api(other_token)
    st, body = other_api.try_req("GET", "/tags")
    check("F2.11 org-изоляция: чужой /tags пуст", st == 200 and not (body.get("data") or []), f"st={st}")
    st, body = other_api.try_req("POST", "/tags/assign",
                                 {"entity_type": "clients", "entity_id": client_id, "tag_ids": [tag_id]})
    check("F2.12 чужой assign → отказ (404/403, не утечка)", st in (403, 404), f"st={st}")

    st, body = api.try_req("POST", "/tags/unassign",
                           {"entity_type": "clients", "entity_id": client_id, "tag_id": tag_id})
    check("F2.13 unassign → тег снят", st == 200 and (body.get("data") or {}).get("tags") == [], f"st={st}")
    st, body = api.try_req("GET", f"/clients?tag_id={tag_id}&page_size=50")
    check("F2.14 после unassign фильтр пуст", st == 200 and not (body.get("data") or []), f"st={st}")

    st, body = api.try_req("DELETE", f"/tags/{tag_id}")
    check("F2.15 DELETE /tags/{id} → soft delete", st == 200, f"st={st}")
    st, body = api.try_req("GET", f"/tags?q=Логистика")
    check("F2.16 удалённый тег скрыт из списка", st == 200 and not (body.get("data") or []), f"st={st}")
    return {"client_id": client_id, "project_id": project_id, "issue_id": issue_id,
            "equipment_id": equipment_id, "org_id": org_id}


# ----------------------------------------------------------------- F3

def f3_custom_fields(api: Api, ids: dict) -> str:
    print("\n▶ F3. Пользовательские поля: определения, значения, валидация (R-09-085)")
    tables = {r[0] for r in db_rows("SELECT name FROM sqlite_master WHERE type='table'")}
    check("F3.1 таблицы custom_field_definitions + custom_field_values в схеме",
          {"custom_field_definitions", "custom_field_values"} <= tables)
    st, body = api.try_req("POST", "/custom-fields", {
        "entity_type": "clients", "key": f"contract_level_{TAG.lower()}",
        "label": "Уровень договора", "field_type": "SELECT",
        "required": True, "options": ["A", "B", "C"]})
    field_id = (body.get("data") or {}).get("id")
    check("F3.2 POST /custom-fields (SELECT+options+required) → 200", st == 200 and field_id,
          f"st={st} body={str(body)[:150]}")
    st, body = api.try_req("POST", "/custom-fields", {
        "entity_type": "clients", "key": f"warranty_months_{TAG.lower()}",
        "label": "Гарантия, мес", "field_type": "NUMBER"})
    number_field_id = (body.get("data") or {}).get("id")
    check("F3.3 POST /custom-fields NUMBER → 200", st == 200 and number_field_id, f"st={st}")
    st, body = api.try_req("POST", "/custom-fields", {
        "entity_type": "clients", "key": "bad", "label": "x",
        "field_type": "SELECT", "options": []})
    check("F3.4 SELECT без options → 422", st == 422, f"st={st}")

    client_id = ids["client_id"]
    st, body = api.try_req("POST", "/custom-fields/set", {
        "entity_type": "clients", "entity_id": client_id,
        "values": {f"contract_level_{TAG.lower()}": "A",
                   f"warranty_months_{TAG.lower()}": 24}})
    cf = (body.get("data") or {}).get("custom_fields") or {}
    check("F3.5 POST /custom-fields/set → значения сохранены",
          st == 200 and cf.get(f"contract_level_{TAG.lower()}") == "A"
          and float(cf.get(f"warranty_months_{TAG.lower()}") or 0) == 24.0,
          f"st={st} cf={cf}")
    st, body = api.try_req("POST", "/custom-fields/set", {
        "entity_type": "clients", "entity_id": client_id,
        "values": {f"warranty_months_{TAG.lower()}": "не число"}})
    check("F3.6 NUMBER с нечисловым значением → 422", st == 422, f"st={st}")
    st, body = api.try_req("POST", "/custom-fields/set", {
        "entity_type": "clients", "entity_id": client_id,
        "values": {f"contract_level_{TAG.lower()}": "Z"}})
    check("F3.7 SELECT вне options → 422", st == 422, f"st={st}")
    st, body = api.try_req("POST", "/custom-fields/set", {
        "entity_type": "clients", "entity_id": client_id,
        "values": {"no_such_field": 1}})
    check("F3.8 неизвестное поле → 404", st == 404, f"st={st}")
    st, body = api.try_req("GET", f"/clients/{client_id}")
    out_cf = (body.get("data") or {}).get("custom_fields")
    check("F3.9 GET /clients/{id} включает custom_fields (additive, ТЗ 9.93)",
          st == 200 and isinstance(out_cf, dict)
          and out_cf.get(f"contract_level_{TAG.lower()}") == "A", f"st={st} cf={out_cf}")
    st, body = api.try_req("GET", f"/custom-fields/values/clients/{client_id}")
    check("F3.10 GET /custom-fields/values отдаёт значения", st == 200 and
          (body.get("data") or {}).get("custom_fields", {}).get(f"warranty_months_{TAG.lower()}") == 24,
          f"st={st} body={str(body)[:200]}")
    # второй клиент БЕЗ обязательного значения — для F4
    st, body = api.try_req("POST", "/clients", {"name": f"{TAG} client bare"})
    return (body.get("data") or {}).get("id")


# ----------------------------------------------------------------- F4

def f4_data_quality(api: Api, ids: dict, bare_client_id: str) -> None:
    print("\n▶ F4. Data Quality Layer: VALID/INCOMPLETE/CONFLICT (R-09-104)")
    st, body = api.try_req("GET", f"/data-quality/clients/{bare_client_id}")
    data = body.get("data") or {}
    check("F4.1 клиент без обязательного custom field → INCOMPLETE",
          st == 200 and data.get("data_quality_status") == "INCOMPLETE"
          and data.get("reasons"), f"st={st} data={str(data)[:200]}")
    st, body = api.try_req("POST", "/custom-fields/set", {
        "entity_type": "clients", "entity_id": bare_client_id,
        "values": {f"contract_level_{TAG.lower()}": "B"}})
    check("F4.2 значение установлено", st == 200, f"st={st}")
    st, body = api.try_req("GET", f"/data-quality/clients/{bare_client_id}")
    check("F4.3 после заполнения → VALID", st == 200 and
          (body.get("data") or {}).get("data_quality_status") == "VALID", f"st={st}")
    # CONFLICT: неразрешённый sync_conflict по сущности (Block E интеграция)
    conflict_id = str(uuid.uuid4())
    db_write("INSERT INTO sync_conflicts (id, organization_id, entity_type, entity_id, "
             "external_system, field_name, verno_value, external_value, policy, created_at, updated_at) "
             "VALUES (?, ?, 'clients', ?, 'ERP-TEST', 'name', '{}', '{}', 'MANUAL', "
             "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
             (conflict_id, ids["org_id"], bare_client_id))
    st, body = api.try_req("GET", f"/data-quality/clients/{bare_client_id}")
    check("F4.4 открытый sync-конфликт → CONFLICT",
          st == 200 and (body.get("data") or {}).get("data_quality_status") == "CONFLICT", f"st={st}")
    db_write("DELETE FROM sync_conflicts WHERE id = ?", (conflict_id,))
    st, body = api.try_req("GET", f"/data-quality/issues/{ids['issue_id']}")
    check("F4.5 data-quality доступен по issues (UNKNOWN/VALID честно)",
          st == 200 and (body.get("data") or {}).get("data_quality_status") in
          ("VALID", "UNKNOWN", "INCOMPLETE", "WARNING"), f"st={st}")


# ----------------------------------------------------------------- F5

def f5_check_constraints() -> None:
    print("\n▶ F5. CHECK quantity>0/price>=0 + составные индексы (R-09-086/092)")
    sql_quote_items = db_rows("SELECT sql FROM sqlite_master WHERE type='table' AND name='quote_items'")[0][0] or ""
    check("F5.1 quote_items: CHECK quantity > 0 в SQL схемы", "quantity > 0" in sql_quote_items)
    check("F5.2 quote_items: CHECK unit_price >= 0 в SQL схемы", "unit_price >= 0" in sql_quote_items)
    try:
        insert_violating_row("quote_items", {"quantity": 0, "unit_price": 100.0})
        check("F5.3 INSERT quote_items quantity=0 → IntegrityError (CHECK работает)", False,
              "строка с quantity=0 принята")
    except sqlite3.IntegrityError as exc:
        check("F5.3 INSERT quote_items quantity=0 → IntegrityError (CHECK работает)", True, str(exc)[:120])
    try:
        insert_violating_row("quote_items", {"quantity": 2, "unit_price": -5.0})
        check("F5.4 INSERT quote_items unit_price=-5 → IntegrityError", False, "принята отрицательная цена")
    except sqlite3.IntegrityError as exc:
        check("F5.4 INSERT quote_items unit_price=-5 → IntegrityError", True, str(exc)[:120])
    idx = {r[1]: r for r in indexes_of("quotes")}
    check("F5.5 quotes: ix_quotes_org_status (org+status)", "ix_quotes_org_status" in idx
          and index_cols("quotes", "ix_quotes_org_status") == ["organization_id", "status"])
    idx_issues = {r[1] for r in indexes_of("issues")}
    check("F5.6 issues: ix_issues_org_project (org+project)", "ix_issues_org_project" in idx_issues)
    idx_jobs = {r[1]: r for r in indexes_of("jobs")}
    check("F5.7 jobs: ix_jobs_org_status", "ix_jobs_org_status" in idx_jobs
          and index_cols("jobs", "ix_jobs_org_status") == ["organization_id", "status"])


# ----------------------------------------------------------------- F6

def f6_source_priority(api: Api) -> None:
    print("\n▶ F6. Source Priority: org-конфигурация и применение (R-09-106)")
    st, body = api.try_req("GET", "/source-priority")
    data = body.get("data") or {}
    check("F6.1 GET /source-priority → реестр + kinds",
          st == 200 and data.get("sources") and data.get("source_kinds"), f"st={st}")
    kinds = {k.get("source_type") for k in data.get("source_kinds") or []}
    check("F6.2 обобщённые виды источников manual/import/integration/ai",
          {"MANUAL", "IMPORT", "INTEGRATION", "AI"} <= kinds, str(kinds))
    check("F6.3 overrides по умолчанию пусты", data.get("overrides") == {} and data.get("scope") == "organization",
          str(data.get("overrides")))
    st, body = api.try_req("PUT", "/source-priority", {"overrides": {"AI_EXTRACTION": 15}})
    check("F6.4 PUT override AI_EXTRACTION=15 → 200", st == 200 and
          (body.get("data") or {}).get("overrides", {}).get("AI_EXTRACTION") == 15, f"st={st} body={str(body)[:150]}")
    st, body = api.try_req("GET", "/source-priority")
    check("F6.5 override сохранён в org-settings", (body.get("data") or {}).get("overrides", {}).get("AI_EXTRACTION") == 15,
          f"st={st}")
    st, body = api.try_req("PUT", "/source-priority", {"overrides": {"NO_SUCH_SOURCE": 5}})
    check("F6.6 неизвестный источник → 422", st == 422, f"st={st}")
    st, body = api.try_req("PUT", "/source-priority", {"overrides": {"AI_EXTRACTION": 999}})
    check("F6.7 ранг вне 1..99 → 422", st == 422, f"st={st}")
    # Применение при конфликте фактов — чистая функция домена (без побочных эффектов)
    from app.domain.source_priority import TruthFact, resolve_facts

    base = [TruthFact(source_type="AI_EXTRACTION", source_ref="AI-1", value=100.0),
            TruthFact(source_type="CONTRACT", source_ref="CTR-1", value=200.0)]
    default_authority = resolve_facts(list(base))["authoritative"]["source_type"]
    overridden = resolve_facts(
        [TruthFact(source_type="AI_EXTRACTION", source_ref="AI-1", value=100.0),
         TruthFact(source_type="CONTRACT", source_ref="CTR-1", value=200.0)],
        org_settings={"source_priority": {"overrides": {"AI_EXTRACTION": 15}}})
    check("F6.8 без override авторитетен CONTRACT (ранг 30 < 60)", default_authority == "CONTRACT")
    check("F6.9 org-override ранга меняет авторитетный источник (AI=15 < 30)",
          overridden["authoritative"]["source_type"] == "AI_EXTRACTION",
          str(overridden.get("authoritative")))
    check("F6.10 конфликт остаётся видимым (UNRESOLVED) — система не выбирает молча",
          (overridden.get("conflict") or {}).get("resolution_status") == "UNRESOLVED")
    api.try_req("PUT", "/source-priority", {"overrides": {}})  # сброс


# ----------------------------------------------------------------- F7

def f7_retention(api: Api, org_id: str) -> None:
    print("\n▶ F7. Retention org-policy: whitelist mark-and-purge (R-09-095)")
    st, body = api.try_req("GET", "/retention/policy")
    data = body.get("data") or {}
    check("F7.1 GET /retention/policy → ключи whitelist, дефолт None",
          st == 200 and data.get("policy") and all(v is None for v in data["policy"].values()),
          f"st={st} body={str(body)[:200]}")
    st, body = api.try_req("PUT", "/retention/policy",
                           {"jobs_completed_days": 30, "notifications_days": 90})
    check("F7.2 PUT политики → 200", st == 200 and
          (body.get("data") or {}).get("policy", {}).get("jobs_completed_days") == 30, f"st={st}")
    st, body = api.try_req("PUT", "/retention/policy", {"audit_logs_days": 10})
    check("F7.3 ключ вне whitelist (audit) → 422 (финансы/аудит не под политикой)",
          st == 422, f"st={st}")
    old_job = str(uuid.uuid4())
    db_write("INSERT INTO jobs (id, organization_id, job_type, queue, priority, status, "
             "progress, payload, attempts, max_attempts, created_at) VALUES (?, ?, 'IMPORT', 'default', 50, "
             "'COMPLETED', 100, '{}', 1, 3, datetime('now', '-90 days'))", (old_job, org_id))
    audit_before = db_rows("SELECT COUNT(*) FROM audit_logs WHERE organization_id = ? "
                           "AND action != 'RETENTION_PURGE'", (org_id,))[0][0]
    st, body = api.try_req("POST", "/retention/purge")
    purged = (body.get("data") or {}).get("purged") or {}
    check("F7.4 POST /retention/purge → старый COMPLETED job удалён",
          st == 200 and purged.get("jobs_completed_days", 0) >= 1, f"st={st} purged={purged}")
    left = db_rows("SELECT COUNT(*) FROM jobs WHERE id = ?", (old_job,))[0][0]
    check("F7.5 строка старого job отсутствует в БД", left == 0)
    audit_after = db_rows("SELECT COUNT(*) FROM audit_logs WHERE organization_id = ? "
                          "AND action != 'RETENTION_PURGE'", (org_id,))[0][0]
    check("F7.6 audit_logs не тронут очисткой (guard финансов/аудита)", audit_after == audit_before,
          f"before={audit_before} after={audit_after}")
    purge_audits = db_rows("SELECT COUNT(*) FROM audit_logs WHERE organization_id = ? "
                           "AND action = 'RETENTION_PURGE'", (org_id,))[0][0]
    check("F7.7 факт очистки зааудирован (RETENTION_PURGE)", purge_audits >= 1, str(purge_audits))
    api.try_req("PUT", "/retention/policy", {"jobs_completed_days": None, "notifications_days": None})


# ----------------------------------------------------------------- F8

def f8_health_findings(api: Api, ids: dict) -> None:
    print("\n▶ F8. Health findings — отдельные причины (R-09-033)")
    # компоненты кэшируются при вычислении health (ТЗ 9.34)
    st, body = api.try_req("GET", f"/projects/{ids['project_id']}/health")
    check("F8.0 GET /projects/{id}/health → 200 (кэш компонентов)", st == 200, f"st={st}")
    st, body = api.try_req("GET", f"/projects/{ids['project_id']}/health/findings")
    data = body.get("data") or {}
    findings = data.get("findings") or []
    ok_shape = isinstance(findings, list) and all(
        {"finding_id", "finding_type", "severity", "source_type", "text", "resolved_at"} <= set(f)
        for f in findings) and findings
    check("F8.1 /projects/{id}/health/findings → findings со структурой (finding_type/severity/resolved_at)",
          st == 200 and ok_shape, f"st={st} findings={str(findings)[:200]}")
    dims = {f.get("dimension") for f in findings}
    check("F8.2 findings покрывают измерения health (8 dimensions ТЗ 9.34)", len(dims) >= 6, str(dims))
    st, body = api.try_req("GET", "/system/health/findings")
    data = body.get("data") or {}
    check("F8.3 /system/health/findings → 200, findings список (+window_hours)",
          st == 200 and isinstance(data.get("findings"), list) and data.get("window_hours") == 24,
          f"st={st}")


# ----------------------------------------------------------------- F9

def f9_events(api: Api) -> None:
    print("\n▶ F9. Доменные события: events + outbox атомарно (R-04-057)")
    stamp = f"{TAG} event {uuid.uuid4().hex[:6]}"
    st, body = api.try_req("POST", "/clients", {"name": stamp})
    client_id = (body.get("data") or {}).get("id")
    check("F9.1 POST /clients (create_event CLIENT_CREATED) → 200", st == 200 and client_id, f"st={st}")
    rows = db_rows("SELECT event_type, entity_type, entity_id, schema_version, organization_id "
                   "FROM events WHERE entity_type='clients' AND event_type='CLIENT_CREATED' "
                   "ORDER BY created_at DESC LIMIT 1")
    check("F9.2 events: запись CLIENT_CREATED с schema_version и org",
          bool(rows) and rows[0][3] == 1 and bool(rows[0][4]), str(rows))
    outbox = db_rows("SELECT status, aggregate_id, organization_id FROM outbox_events "
                     "WHERE event_type='CLIENT_CREATED' ORDER BY created_at DESC LIMIT 1")
    check("F9.3 outbox_events: то же событие атомарно (PENDING→обработка воркером)",
          bool(outbox) and bool(outbox[0][2]), str(outbox))


# ----------------------------------------------------------------- F10

def f10_common_fields() -> None:
    print("\n▶ F10. Общие поля ТЗ 9.6 (R-09-006) — факт по схеме")
    tag_cols = columns_of("tags")
    check("F10.1 tags: полный набор общих полей (id/org/created_at/updated_at/created_by/updated_by/deleted_at)",
          {"id", "organization_id", "created_at", "updated_at", "created_by", "updated_by",
           "deleted_at"} <= tag_cols, str(sorted(tag_cols)))
    cfd_cols = columns_of("custom_field_definitions")
    cfv_cols = columns_of("custom_field_values")
    check("F10.2 custom_field_definitions: created_by/updated_by/created_at/updated_at/org",
          {"created_by", "updated_by", "created_at", "updated_at", "organization_id"} <= cfd_cols)
    check("F10.3 custom_field_values: created_by/updated_by/org",
          {"created_by", "updated_by", "organization_id"} <= cfv_cols)
    for table in ("clients", "suppliers", "projects", "equipment", "leads", "rfqs", "quotes",
                  "contracts", "documents"):
        check(f"F10.4 {table}: soft delete (deleted_at)", "deleted_at" in columns_of(table))
    check("F10.5 jobs: created_by (атрибуция)", "created_by" in columns_of("jobs"))
    check("F10.6 project_baselines: created_by + created_at",
          {"created_by", "created_at"} <= columns_of("project_baselines"))


def main() -> int:
    print(f"W14 BLOCK F — модель данных (isolated: {BASE})")
    api, other_token = f0_setup()
    org_id, _user = _org_and_user(api)
    ids = f2_tags(api, other_token, org_id)
    f1_db_uniqueness(api, org_id)
    bare_client = f3_custom_fields(api, ids)
    f4_data_quality(api, ids, bare_client)
    f5_check_constraints()
    f6_source_priority(api)
    f7_retention(api, org_id)
    f8_health_findings(api, ids)
    f9_events(api)
    f10_common_fields()

    print("\n" + "=" * 70)
    print(f"ИТОГО Block F: проверок {CHECKS['n']}, провалов {len(failures)}")
    for f in failures:
        print(f"  FAIL: {f}")
    print(f"VERDICT: {'PASSED' if not failures else 'FAILED'}")
    return 0 if not failures else 1


def _org_and_user(api: Api) -> tuple[str, str]:
    rows = db_rows(
        "SELECT om.organization_id, u.id FROM organization_members om "
        "JOIN users u ON u.id = om.user_id WHERE u.email = 'smoke@modulcontrol.ru'")
    if not rows:
        raise SystemExit("SMOKE-организация не найдена в изолированной БД")
    return rows[0][0], rows[0][1]


if __name__ == "__main__":
    raise SystemExit(main())
