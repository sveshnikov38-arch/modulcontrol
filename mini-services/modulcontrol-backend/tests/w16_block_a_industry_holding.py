"""W16 Block A (R-01-043, R-02-061): отраслевая конфигурация + холдинговая иерархия.

Изолированный контур (run_isolated.py): tempdir-БД, случайный порт.
Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/w16_block_a_industry_holding.py

Покрывает:
  R-01-043 (ТЗ ч.1 §29): Industry→Rules→Document Types→Equipment Types→
    Workflows→Validation Rules как единый org-scoped механизм: CRUD профиля,
    жизненный цикл (DRAFT→ACTIVE→ARCHIVED), валидация ссылок на существующие
    сущности, активация с аудитом, справочник Document Types.
  R-02-061 (ТЗ ч.2 §61): Holding→Company A/B/C на ≥3 организациях:
    создание дочерних org, дерево, запрет циклов и превышения глубины,
    наследование настроек (root→org, org-приоритет), двухуровневые права,
    полный запрет跨-организационного доступа к клиентам/документам/финансам.
"""
from __future__ import annotations

import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke"))
from smoke_common import Api, register_or_login  # noqa: E402

BASE = os.environ["MC_SMOKE_BASE"]
DB_PATH = os.environ.get("MC_DB_PATH", "")

failures: list[str] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    print(f"    [{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name}: {detail}")
    return passed


def db_rows(query: str, params: tuple = ()) -> list[tuple]:
    con = sqlite3.connect(DB_PATH)
    try:
        return list(con.execute(query, params))
    finally:
        con.close()


def register_org(api: Api, email: str, password: str, org_name: str) -> dict:
    """Регистрация отдельной организации → payload с access_token/org."""
    st, body = api.try_req("POST", "/auth/register", {
        "email": email, "password": password, "organization_name": org_name})
    assert st == 200, f"register {email} → {st}: {body}"
    return body["data"]


def run() -> int:
    print("== W16 Block A: Industry (R-01-043) + Holding (R-02-061) ==")
    api = Api()  # контекст родительской (holding) организации
    token = register_or_login(api)
    api.http.headers["Authorization"] = f"Bearer {token}"
    owner = api.data("GET", "/auth/me") if False else {"organization_id": None}
    # org id держателя холдинга — из effective-settings/me: берём из дерева позже;
    # для проверок нужен id org — получаем из /organization/holding-summary
    st, body = api.try_req("GET", "/organization/holding-summary")
    owner["organization_id"] = ((body.get("data") or {}).get("org") or {}).get("id", "")
    owner_org_id = owner["organization_id"]

    # ---------------- A.1 Справочник типов документов ----------------
    st, body = api.try_req("POST", "/document-types", {
        "code": "tz-doc", "name": "Техническое задание", "default_classification": "TECH"})
    check("A1.1 DocumentType создан", st == 200, f"{st} {body}")
    dt_id = (body.get("data") or {}).get("id", "")
    st, body = api.try_req("POST", "/document-types", {"code": "TZ-DOC", "name": "Дубль"})
    check("A1.2 UNIQUE per org: дубликат кода → 409", st == 409, f"{st} {body}")
    st, body = api.try_req("PATCH", f"/document-types/{dt_id}", {"name": "ТЗ (обновлено)"})
    check("A1.3 DocumentType PATCH", st == 200 and (body.get("data") or {}).get("name") == "ТЗ (обновлено)", f"{st}")
    st, body = api.try_req("PATCH", f"/document-types/{dt_id}", {"status": "WRONG"})
    check("A1.4 Недопустимый статус → 422", st == 422, f"{st}")
    st, body = api.try_req("GET", "/document-types")
    rows = body.get("data") or []
    check("A1.5 Список справочника", st == 200 and any(r["code"] == "TZ-DOC" for r in rows), f"{st} n={len(rows)}")

    # ---------------- A.2 IndustryProfile CRUD + валидация ----------------
    st, body = api.try_req("POST", "/rules", {
        "name": "Отраслевое правило АСУ ТП", "entity_type": "RFQ",
        "condition": {"field": "industry", "op": "eq", "value": "automation"},
        "action": {"type": "FLAG", "value": "industrial"}, "status": "ACTIVE"})
    check("A2.1 Бизнес-правило создано (для привязки в профиль)", st == 200, f"{st} {body}")
    rule_id = (body.get("data") or {}).get("id", "")

    st, body = api.try_req("POST", "/industries", {
        "code": "automation", "name": "Промышленная автоматизация (АСУ ТП)",
        "description": "Отраслевой пакет: АСУ ТП / промышленность",
        "status": "DRAFT",
        "config": {"rules": [rule_id], "document_types": ["TZ-DOC"],
                   "validation_rules": [{"name": "PLC-маржа", "entity_type": "QUOTE",
                                          "condition": {"field": "margin", "op": "lt", "value": 20},
                                          "action": {"type": "REQUIRE_APPROVAL"}}]}})
    check("A2.2 Профиль создан (DRAFT)", st == 200 and (body.get("data") or {}).get("status") == "DRAFT", f"{st} {body}")
    profile_id = (body.get("data") or {}).get("id", "")

    st, body = api.try_req("POST", "/industries", {"code": "AUTOMATION", "name": "Дубль"})
    check("A2.3 Дубликат кода профиля → 409", st == 409, f"{st}")
    st, body = api.try_req("POST", "/industries", {"code": "x1", "name": "Плохой статус", "status": "LIVE"})
    check("A2.4 Недопустимый статус профиля → 422", st == 422, f"{st}")
    st, body = api.try_req("POST", "/industries", {
        "code": "broken", "name": "Битые ссылки", "config": {"rules": ["nonexistent-rule-id"]}})
    check("A2.5 Профиль с несуществующими ссылками → 422 (fail-closed)", st == 422, f"{st} {body}")

    st, body = api.try_req("POST", f"/industries/{profile_id}/apply", {})
    check("A2.6 Активация DRAFT-профиля запрещена", st == 422, f"{st}")
    st, body = api.try_req("PATCH", f"/industries/{profile_id}", {"status": "ACTIVE"})
    check("A2.7 Профиль переведён в ACTIVE", st == 200, f"{st}")
    st, body = api.try_req("POST", f"/industries/{profile_id}/apply", {})
    check("A2.8 Профиль активирован для организации", st == 200 and (body.get("data") or {}).get("applied") is True, f"{st} {body}")
    st, body = api.try_req("GET", "/industries/" + profile_id)
    res = (body.get("data") or {}).get("resolution") or {}
    check("A2.9 resolve: все ссылки присутствуют",
          st == 200 and not any(res.get(l, {}).get("missing") for l in res), f"{st} {res}")
    audit_profile = db_rows("SELECT COUNT(*) FROM audit_logs WHERE entity_type='industry_profile' AND action IN ('CREATE','UPDATE')")
    audit_applied = db_rows("SELECT COUNT(*) FROM audit_logs WHERE entity_type='organization' AND action='INDUSTRY_APPLIED'")
    ok_audit = (audit_profile[0][0] if audit_profile else 0) >= 2 and (audit_applied[0][0] if audit_applied else 0) >= 1
    check("A2.10 Аудит профиля (CREATE/UPDATE) + INDUSTRY_APPLIED записан", ok_audit,
          f"profile={audit_profile} applied={audit_applied}")

    # ---------------- A.3 Холдинг: Holding → Company B, C (≥3 org) ----------------
    st, body = api.try_req("POST", "/organization/children", {
        "name": "Company B (монтаж)", "admin_email": "w16-b-owner@w16.test",
        "admin_password": "W16-holding-pass-1", "admin_first_name": "Б", "admin_last_name": "Б"})
    check("A3.1 Компания B создана в холдинге", st == 200, f"{st} {body}")
    child_b = body.get("data") or {}
    st, body = api.try_req("POST", "/organization/children", {
        "name": "Company C (поставки)", "admin_email": "w16-c-owner@w16.test",
        "admin_password": "W16-holding-pass-2"})
    check("A3.2 Компания C создана в холдинге", st == 200, f"{st} {body}")
    child_c = body.get("data") or {}

    api_b = Api()  # контекст компании B
    st, body = api_b.try_req("POST", "/auth/employee-login", {
        "company_code": child_b.get("org_code", ""), "login": "w16-b-owner@w16.test",
        "password": "W16-holding-pass-1"})
    check("A3.3 Вход владельца компании B по org_code", st == 200, f"{st} {body}")
    api_b.http.headers["Authorization"] = f"Bearer {(body.get('data') or {}).get('access_token', '')}"

    st, body = api.try_req("GET", "/organization/tree")
    tree = (body.get("data") or {}).get("root") or {}
    kids = {c.get("id") for c in tree.get("children") or []}
    check("A3.4 Дерево холдинга: 2 дочерние организации",
          st == 200 and child_b.get("id") in kids and child_c.get("id") in kids, f"{st} {tree}")

    # ---------------- A.4 Циклы и глубина ----------------
    st, body = api_b.try_req("PATCH", f"/organization/{owner_org_id}/holding",
                             {"parent_org_id": child_b.get("id")})
    check("A4.1 Цикл (дочерняя как родитель холдинга) → отказ", st == 422, f"{st} {body}")
    st, body = api.try_req("PATCH", f"/organization/{child_b.get('id')}/holding",
                           {"parent_org_id": child_b.get("id")})
    check("A4.2 Само-привязка → отказ", st == 422, f"{st}")
    st, body = api_b.try_req("POST", "/organization/children", {
        "name": "Grandchild D", "admin_email": "w16-d-owner@w16.test",
        "admin_password": "W16-holding-pass-3"})
    check("A4.3 Внук создан (глубина 3 разрешена)", st == 200, f"{st} {body}")
    grandchild = body.get("data") or {}
    api_d = Api()
    st, body = api_d.try_req("POST", "/auth/employee-login", {
        "company_code": grandchild.get("org_code", ""), "login": "w16-d-owner@w16.test",
        "password": "W16-holding-pass-3"})
    check("A4.4 Вход владельца внука", st == 200, f"{st}")
    api_d.http.headers["Authorization"] = f"Bearer {(body.get('data') or {}).get('access_token', '')}"
    st, body = api_d.try_req("POST", "/organization/children", {
        "name": "Too deep", "admin_email": "w16-e-owner@w16.test",
        "admin_password": "W16-holding-pass-4"})
    check("A4.5 Превышение глубины холдинга → 422", st == 422, f"{st} {body}")

    # ---------------- A.5 Наследование настроек (root→org, org-приоритет) ----------------
    st, body = api.try_req("PATCH", "/organization", {"settings": {
        "w16_holding_policy": {"min_margin": 25}, "w16_root_flag": "root-value"}})
    check("A5.1 Холдинг задал политику", st == 200, f"{st}")
    st, body = api_b.try_req("GET", "/organization/effective-settings")
    eff = ((body.get("data") or {}).get("settings") or {})
    check("A5.2 Дочерняя org видит политику холдинга",
          st == 200 and eff.get("w16_root_flag") == "root-value"
          and (eff.get("w16_holding_policy") or {}).get("min_margin") == 25, f"{st} {eff}")
    st, body = api_b.try_req("PATCH", "/organization", {"settings": {"w16_root_flag": "child-override"}})
    check("A5.3 Дочерняя org переопределила настройку", st == 200, f"{st}")
    st, body = api_b.try_req("GET", "/organization/effective-settings")
    eff = ((body.get("data") or {}).get("settings") or {})
    check("A5.4 Приоритет org: переопределение выигрывает",
          eff.get("w16_root_flag") == "child-override"
          and (eff.get("w16_holding_policy") or {}).get("min_margin") == 25, f"{eff}")

    # ---------------- A.6 Полная изоляция данных между организациями ----------------
    st, body = api_b.try_req("POST", "/clients", {"name": "Клиент ТОЛЬКО компании B",
                                                   "email": "b-only@client.test"})
    check("A6.1 Клиент создан в компании B", st in (200, 201), f"{st} {body}")
    st, body = api.try_req("GET", "/clients")
    names = [r.get("name") for r in (body.get("data") or [])]
    check("A6.2 Холдинг НЕ видит клиентов дочерней org",
          "Клиент ТОЛЬКО компании B" not in names, f"{names[:5]}")
    st, body = api.try_req("GET", "/organization/holding-summary")
    summary = body.get("data") or {}
    leak = str(summary)
    check("A6.3 Сводка холдинга содержит только структурные метаданные",
          st == 200 and "Клиент ТОЛЬКО" not in leak and "w16.test" not in leak, f"{leak[:200]}")

    api_c = Api()
    st, body = api_c.try_req("POST", "/auth/employee-login", {
        "company_code": child_c.get("org_code", ""), "login": "w16-c-owner@w16.test",
        "password": "W16-holding-pass-2"})
    check("A6.4 Вход владельца компании C", st == 200, f"{st}")
    api_c.http.headers["Authorization"] = f"Bearer {(body.get('data') or {}).get('access_token', '')}"
    st, body = api_c.try_req("GET", "/clients")
    names_c = [r.get("name") for r in (body.get("data") or [])]
    check("A6.5 Company C НЕ видит клиентов компании B (боковая изоляция)",
          "Клиент ТОЛЬКО компании B" not in names_c, f"{names_c[:5]}")
    st, body = api_c.try_req("GET", "/organization/effective-settings")
    eff_c = ((body.get("data") or {}).get("settings") or {})
    check("A6.6 Company C наследует политику холдинга (не переопределённую B)",
          eff_c.get("w16_root_flag") == "root-value", f"{eff_c.get('w16_root_flag')}")

    # ---------------- A.7 Двухуровневые права ----------------
    st, body = api_c.try_req("PATCH", f"/organization/{owner_org_id}/holding",
                             {"parent_org_id": child_c.get("id")})
    check("A7.1 Company C не может перепривязать холдинг (не родитель)", st == 422, f"{st}")
    st, body = api.try_req("PATCH", f"/organization/{child_c.get('id')}/holding",
                           {"parent_org_id": None})
    check("A7.2 Холдинг отвязывает свою компанию (родитель)", st == 200, f"{st} {body}")
    st, body = api.try_req("PATCH", f"/organization/{child_c.get('id')}/holding",
                           {"parent_org_id": owner_org_id})
    check("A7.3 Свободную org НЕ-участник привязать не может (анти-угон)", st == 422, f"{st} {body}")
    st, body = api_c.try_req("PATCH", f"/organization/{child_c.get('id')}/holding",
                             {"parent_org_id": owner_org_id})
    check("A7.4 Добровольный возврат компании в холдинг (сам org, holding.manage)",
          st == 200, f"{st} {body}")

    # API-ключ без holding-прав → 403
    st, body = api_b.try_req("POST", "/api-keys", {"name": "w16-limited", "scopes": ["document.read"]})
    key_ok = st == 200
    key_value = ((body.get("data") or {}).get("key") or "") if key_ok else ""
    if key_ok and key_value:
        api_limited = Api()
        api_limited.http.headers["X-API-Key"] = key_value
        st, body = api_limited.try_req("GET", "/organization/tree")
        check("A7.5 Ключ без holding.read → 403 на дерево холдинга", st == 403, f"{st} {body}")
        st, body = api_limited.try_req("GET", "/industries")
        check("A7.6 Ключ без industries.read → 403 на отраслевые профили", st == 403, f"{st}")
    else:
        check("A7.5/6 API-ключ создан для негативных проверок", False, f"{st} {body}")

    # ---------------- A.8 Tenant guard:跨-org запись блокируется ----------------
    st, body = api_c.try_req("PATCH", f"/industries/{profile_id}", {"name": "hijack"})
    check("A8.1 Чужой отраслевой профиль не виден/не изменяем из другой org", st in (403, 404), f"{st}")
    st, body = api_c.try_req("GET", "/document-types")
    codes_c = {r.get("code") for r in (body.get("data") or [])}
    check("A8.2 Справочник типов документов изолирован по org", "TZ-DOC" not in codes_c, f"{codes_c}")

    print()
    if failures:
        print(f"W16 Block A: {len(failures)} FAIL")
        for f in failures:
            print("  -", f)
        return 1
    print("W16 Block A: ALL PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(run())
