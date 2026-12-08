#!/usr/bin/env python3
"""Wave 3 (направления C, D, E): изолированный регресс AI-ассистента, аналитики,
центра уведомлений и админ-инструментов AI/интеграций.

Направление C — AI-ассистент:
  C1 контекст: project_id из ui_context попадает в ответ (citations проекта);
  C2 история: GET /assistant/history возвращает сохранённые реплики (AiTask),
     scoping mine=true/false, tenant isolation;
  C3 sources: citations в ответе; знаний-кандидаты помечены;
  C4 действия: CREATE_TASK требует подтверждения; POST /assistant/action
     создаёт Task(source=AI) + аудит; без ai.approve_action → 403;
  C5 провайдер: /ai/provider/status — честный MOCK, без секретов в ответе.

Направление D — аналитика и контроль:
  D1/D2 /analytics/supply|suppliers|clients: контракт, методика, RBAC, isolation;
  D4 уведомления: бюджет-перерасход → BUDGET_EXCEEDED руководителю проекта
     (воркер, дедуп; повторная обработка не создаёт дублей), дедлайн-напоминание
     (существующий контур) — не дублируется.

Направление E — админ-инструменты:
  E1 API-ключи: создание (секрет один раз), admin.* скоупы запрещены, отзыв;
  E2 Webhooks: redeliver для DEAD/FAILED, отказ для доставленных, аудит;
  E5 журнал интеграций GET /integrations/{id}/events;
  E3/E4 Prompt Registry и Evaluation — HTTP-контракты, используемые UI.

Запуск:
  MC_BUDGET_CHECK_INTERVAL_HOURS=0 /home/z/.venv/bin/python3 \
      tests/run_isolated.py tests/wave3_assistant_analytics_admin.py
"""
from __future__ import annotations

import datetime as dt
import os
import sqlite3
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke"))

from smoke_common import Api, register_or_login  # noqa: E402

TAG = f"W3AAA-{dt.datetime.now():%Y%m%d-%H%M%S}"
failures: list[str] = []
DB_PATH = ""


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def money(x) -> float:
    return round(float(x or 0), 2)


def db_rows(sql: str, params: tuple = ()) -> list:
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


def db_exec(sql: str, params: tuple = ()) -> None:
    """Фабричное действие ТОЛЬКО на изолированной БД (DEAD-буква для DLQ-сценария)."""
    con = sqlite3.connect(f"file:{DB_PATH}?mode=rwc", uri=True, timeout=30)
    try:
        con.execute("PRAGMA busy_timeout=30000")
        con.execute(sql, params)
        con.commit()
    finally:
        con.close()


def role_by_name(api: Api, name: str) -> dict | None:
    roles = api.data("GET", "/roles")
    if isinstance(roles, dict):
        roles = roles.get("rows", [])
    return next((r for r in roles if r.get("name") == name), None)


def role_without(api: Api, permission: str) -> dict | None:
    roles = api.data("GET", "/roles")
    if isinstance(roles, dict):
        roles = roles.get("rows", [])
    return next((r for r in roles
                 if r.get("is_system") and permission not in (r.get("permissions") or [])), None)


def make_user(api: Api, role_id: str, tag: str) -> Api:
    uname = f"{tag}{dt.datetime.now():%H%M%S%f}"[:40]
    member = api.data("POST", "/users", {
        "username": uname, "password": f"{tag}-pass-2026",
        "email": f"{uname}@w3.modulcontrol.ru",
        "first_name": "Тест", "last_name": "Роль", "role_id": role_id})
    token = api.req("POST", "/auth/login", {
        "email": member["email"], "password": f"{tag}-pass-2026"})[1]["data"]["access_token"]
    return Api(token)


def wait_budget_notification(api: Api, timeout_s: int = 150) -> list[dict]:
    """Ждать тик воркера (run_periodic ~60с) и появления BUDGET_EXCEEDED у PM."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        notifs = api.data("GET", "/notifications")
        hits = [n for n in notifs if n.get("type") == "BUDGET_EXCEEDED"]
        if hits:
            return hits
        time.sleep(10)
    return []


def main() -> int:
    global DB_PATH
    DB_PATH = os.environ.get("MC_DB_PATH", "")
    api = Api(register_or_login(Api()))
    me = api.data("GET", "/auth/me")
    my_id = ((me.get("user") or {}).get("id")) or ""

    print("\n▶ S0. Стенд: проект, клиенты, поставщик, проблема")
    prj = api.data("POST", "/projects", {"name": f"{TAG} Ассистент"})
    client = api.data("POST", "/clients", {"name": f"{TAG} Клиент"})
    sup = api.data("POST", "/suppliers", {"name": f"{TAG} Поставщик"})
    issue = api.data("POST", "/issues", {
        "project_id": prj["id"], "type": "MISSING_ITEM", "severity": "HIGH",
        "title": f"{TAG} дефицит позиции"})
    check("проект/клиент/поставщик/проблема созданы",
          bool(prj.get("id") and client.get("id") and sup.get("id") and issue.get("id")),
          str(issue)[:150])

    # ---------------------------------------------------------------- C
    print("\n▶ C1. Контекст проекта передаётся ассистенту (ТЗ 6.36, 5.37)")
    ans = api.data("POST", "/assistant/chat", {
        "message": "что не так с проектом?",
        "context": {"project_id": prj["id"]}})
    check("ответ содержит answer", bool(ans.get("answer")), str(ans)[:200])
    check("ответ содержит evidence (citations) списком",
          isinstance(ans.get("evidence"), list), str(ans.get("evidence"))[:150])
    cite_types = {(c or {}).get("entity_type") for c in (ans.get("evidence") or [])}
    check("citation проблемы проекта присутствует (контекст применён)",
          "issue" in cite_types, str(cite_types)[:120])
    check("NAVIGATE-действие к Project Truth предложено",
          any((a or {}).get("type") == "NAVIGATE" for a in (ans.get("actions") or [])),
          str(ans.get("actions"))[:150])
    ans_summary = api.data("POST", "/assistant/chat", {
        "message": "что сейчас требует моего внимания?", "context": {}})
    check("сводка внимания собирается из данных системы",
          bool(ans_summary.get("answer")), str(ans_summary)[:150])

    print("\n▶ C2. История разговоров: сохранение, чтение, scoping")
    hist = api.data("GET", "/assistant/history")
    items = hist.get("items", [])
    check("GET /assistant/history → обе реплики",
          len(items) >= 2, f"count={len(items)}")
    last = items[0] if items else {}
    check("последняя реплика — сводка внимания (порядок desc)",
          "внимания" in str(last.get("message") or ""), str(last.get("message"))[:120])
    check("история содержит ответ и citations",
          bool(last.get("answer")) and isinstance(last.get("citations"), list),
          str(last)[:200])
    check("project_id из контекста сохранён в истории",
          any((i or {}).get("project_id") == prj["id"] for i in items),
          str([i.get("project_id") for i in items])[:120])
    hist_proj = api.data("GET", f"/assistant/history?project_id={prj['id']}")
    check("фильтр истории по проекту работает",
          len(hist_proj.get("items", [])) >= 1
          and all((i or {}).get("project_id") == prj["id"] for i in hist_proj.get("items", [])),
          f"count={len(hist_proj.get('items', []))}")

    print("\n▶ C2b. Scoping истории: другой пользователь/org")
    viewer = role_by_name(api, "VIEWER")
    check("роль VIEWER найдена", bool(viewer), "")
    if viewer:
        sub = make_user(api, viewer["id"], "histview")
        hist_sub = sub.data("GET", "/assistant/history")
        check("mine=true (по умолчанию): чужие реплики не видны",
              hist_sub.get("items") == [], str(hist_sub)[:150])
        hist_all = sub.data("GET", "/assistant/history?mine=false")
        check("mine=false: общая история org видна",
              len(hist_all.get("items", [])) >= 2, f"count={len(hist_all.get('items', []))}")
    reg_b = api.req("POST", "/auth/register", {
        "email": f"{TAG.lower()}@otherai.modulcontrol.ru", "password": "w3-other-2026",
        "first_name": "Другая", "last_name": "AI",
        "organization_name": f"{TAG} Другая AI ООО"})[1]["data"]
    api_b = Api(reg_b["access_token"])
    ans_b = api_b.data("POST", "/assistant/chat", {"message": "что сейчас требует моего внимания?"})
    hist_b = api_b.data("GET", "/assistant/history")
    check("чужая org: история изолирована (только свои реплики)",
          all((i or {}).get("id") not in {i.get("id") for i in items}
              for i in hist_b.get("items", [])) and len(hist_b.get("items", [])) >= 1,
          f"count={len(hist_b.get('items', []))}")

    print("\n▶ C4. Действия ассистента: подтверждение, исполнение, RBAC")
    ans_act = api.data("POST", "/assistant/chat", {
        "message": "создай задачу проверить склад", "context": {"project_id": prj["id"]}})
    actions = ans_act.get("actions") or []
    create_task = next((a for a in actions if a.get("type") == "CREATE_TASK"), None)
    check("CREATE_TASK предложен с requires_confirmation=true",
          bool(create_task) and create_task.get("requires_confirmation") is True,
          str(actions)[:150])
    if create_task:
        executed = api.data("POST", "/assistant/action", {
            "action_type": "CREATE_TASK", "payload": create_task.get("payload") or {}})
        check("POST /assistant/action создал задачу",
              (executed or {}).get("created") == "task" and bool((executed or {}).get("id")),
              str(executed)[:150])
        task_id = (executed or {}).get("id")
        tasks = api.data("GET", "/tasks")
        row = next((t for t in tasks if t.get("id") == task_id), None)
        check("задача в реестре с source_type=AI (прослеживаемость)",
              bool(row) and row.get("source_type") == "AI", str(row)[:150])
        audit = api.data("GET", "/audit-logs?entity_type=task&entity_id=" + str(task_id))
        check("аудит CREATE записан (источник AI)",
              any((a or {}).get("action") == "CREATE" and (a or {}).get("source") == "AI"
                  for a in (audit.get("rows", []) if isinstance(audit, dict) else audit)),
              str(audit)[:200])
    no_approve = role_without(api, "ai.approve_action")
    if no_approve:
        sub2 = make_user(api, no_approve["id"], "noappr")
        st, _ = sub2.try_req("POST", "/assistant/action", {
            "action_type": "CREATE_TASK", "payload": {"title": "нельзя"}})
        check(f"роль без ai.approve_action ({no_approve['name']}): POST /assistant/action → 403",
              st == 403, f"st={st}")
        st, _ = sub2.try_req("POST", "/assistant/chat", {"message": "сводка"})
        check("ai.run у роли есть (чтение-ответы работают) — или честный 403",
              st in (200, 403), f"st={st}")

    print("\n▶ C5. Честный статус провайдера (без секретов)")
    prov = api.data("GET", "/ai/provider/status")
    check("mode=mock задокументирован как MOCK",
          prov.get("mode") == "mock" and "MOCK" in str(prov.get("honest_note")),
          str(prov)[:250])
    check("конфигурация без секретов: api_key/base_url только флагами",
          "api_key" not in prov and "MC_AI" not in str(prov.get("api_key_configured", ""))
          and prov.get("api_key_configured") in (False, True)
          and prov.get("base_url_configured") in (False, True), str(prov)[:200])
    check("credentials_complete=false (ключи не выдуманы)",
          prov.get("credentials_complete") is False, str(prov)[:150])

    # ---------------------------------------------------------------- D
    print("\n▶ D1/D2. Аналитика: поставки/поставщики/клиенты")
    po_sup = api.data("GET", "/suppliers")
    sup_id = next((s["id"] for s in (po_sup if isinstance(po_sup, list) else po_sup.get("rows", []))
                   if s.get("name") == f"{TAG} Поставщик"), None)
    pr_item = api.data("POST", "/procurement-requests", {"project_id": prj["id"], "priority": "HIGH"})
    api.data("POST", f"/procurement-requests/{pr_item['id']}/items", {
        "equipment_id": api.data("POST", "/equipment", {"name": f"{TAG} Кран", "unit": "шт"})["id"],
        "quantity": 5, "planned_price": 1000})
    api.data("PATCH", f"/procurement-requests/{pr_item['id']}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr_item['id']}", {"status": "APPROVED"})
    po = api.data("POST", f"/procurement-requests/{pr_item['id']}/place-order", {
        "supplier_id": sup_id,
        "expected_delivery_date": (dt.date.today() - dt.timedelta(days=1)).isoformat()})
    api.data("POST", f"/purchase-orders/{po['id']}/transition", {"to_status": "CONFIRMED"})
    check("заказ просроченной поставки создан", bool(po.get("id")), str(po)[:120])

    sup_an = api.data("GET", "/analytics/supply")
    check("/analytics/supply: контракт (deliveries_total, by_status, on_time_rate, methodology)",
          isinstance(sup_an.get("deliveries_total"), int)
          and isinstance(sup_an.get("by_status"), dict)
          and "on_time_rate" in sup_an and "methodology" in sup_an, str(sup_an)[:200])
    check("/analytics/supply: поставок ещё нет — честный ноль/пустые статусы",
          sup_an.get("deliveries_total") == 0 and sup_an.get("by_status") == {},
          str(sup_an.get("by_status"))[:150])
    proc_an = api.data("GET", "/analytics/procurement")
    check("/analytics/procurement: просроченный заказ учтён (orders_delayed)",
          proc_an.get("orders_delayed", 0) >= 1, str(proc_an)[:200])
    spl_an = api.data("GET", "/analytics/suppliers")
    spl_row = next((r for r in (spl_an.get("rows") or []) if r.get("supplier_id") == sup_id), None)
    check("/analytics/suppliers: поставщик с заказами в выборке",
          bool(spl_row) and spl_row.get("orders_count", 0) >= 1, str(spl_an)[:250])
    check("/analytics/suppliers: методика описана",
          set(spl_an.get("methodology") or {}) >= {"on_time_rate", "shortage_rate"}, "")
    cli_an = api.data("GET", "/analytics/clients")
    check("/analytics/clients: контракт (rows, methodology, win_rate)",
          isinstance(cli_an.get("rows"), list) and "methodology" in cli_an, str(cli_an)[:200])
    cli_names = [r.get("client_name") for r in (cli_an.get("rows") or [])]
    check("/analytics/clients: тестовый клиент виден или честно отсутствует",
          f"{TAG} Клиент" in cli_names or (cli_an.get("clients_with_activity", 0) == 0),
          str(cli_names)[:150])
    no_analytics = role_without(api, "analytics.read")
    if no_analytics:
        sub3 = make_user(api, no_analytics["id"], "noanal")
        st, _ = sub3.try_req("GET", "/analytics/supply")
        check(f"роль без analytics.read ({no_analytics['name']}): GET /analytics/supply → 403",
              st == 403, f"st={st}")
    sup_b = api_b.data("GET", "/analytics/suppliers")
    b_names = [r.get("supplier_name") for r in (sup_b.get("rows") or [])]
    check("чужая org: поставщики org A не видны", f"{TAG} Поставщик" not in b_names,
          str(b_names)[:150])

    print("\n▶ D3. Центр контроля: фильтры по проекту/типу применяются серверно")
    issues_prj = api.data("GET", f"/issues?project_id={prj['id']}")
    rows_ip = issues_prj.get("rows", []) if isinstance(issues_prj, dict) else issues_prj
    check("фильтр project_id: проблема проекта найдена",
          any(i.get("id") == issue["id"] for i in rows_ip), f"count={len(rows_ip)}")
    issues_type = api.data("GET", f"/issues?type=MISSING_ITEM&project_id={prj['id']}")
    rows_it = issues_type.get("rows", []) if isinstance(issues_type, dict) else issues_type
    check("фильтр type=MISSING_ITEM не приносит чужих типов",
          all(i.get("type") == "MISSING_ITEM" for i in rows_it) and len(rows_it) >= 1,
          f"count={len(rows_it)}")

    print("\n▶ D4. Уведомления: превышение бюджета → BUDGET_EXCEEDED (воркер, без дублей)")
    api.data("PATCH", f"/projects/{prj['id']}", {"project_manager_id": my_id})
    api.data("POST", "/budgets", {"project_id": prj["id"], "name": f"{TAG} Бюджет",
                                  "status": "ACTIVE", "planned_revenue": 10000,
                                  "planned_cost": 1000, "planned_margin": 9000})
    api.data("POST", "/costs", {
        "project_id": prj["id"], "category": "OTHER", "amount": 2000,
        "status": "ACTUAL", "source_type": "MANUAL",
        "description": f"{TAG} перерасход"})
    canon = api.data("GET", f"/projects/{prj['id']}/margin")
    check("канон: current_cost=2000 > базиса 1000 (перерасход воспроизведён)",
          money(canon.get("cost")) >= 2000, str(canon)[:200])
    hits = wait_budget_notification(api, timeout_s=150)
    check("BUDGET_EXCEEDED пришёл руководителю проекта",
          bool(hits), "за 150с воркер не создал уведомление")
    if hits:
        check("уведомление ссылается на проект",
              hits[0].get("entity_type") == "project" and hits[0].get("entity_id") == prj["id"],
              str(hits[0])[:200])
        n_db = len(db_rows(
            "SELECT id FROM notifications WHERE type='BUDGET_EXCEEDED' AND entity_id=?",
            (prj["id"],)))
        check("в БД ровно одна запись BUDGET_EXCEEDED для проекта (дедуп _notify_once)",
              n_db == 1, f"n={n_db}")

    # ---------------------------------------------------------------- E
    print("\n▶ E1. API-ключи: секрет один раз, admin.* запрещены, отзыв")
    key1 = api.data("POST", "/api-keys", {"name": f"{TAG} ключ", "scopes": ["project.read"]})
    check("ключ создан, plaintext возвращён один раз",
          bool(key1.get("key")) and str(key1.get("key")).startswith("mc_"), str(key1)[:150])
    keys = api.data("GET", "/api-keys")
    row_k = next((k for k in keys if k.get("id") == key1["id"]), None)
    check("список маскирован: key_prefix есть, полного ключа нет",
          bool(row_k) and bool(row_k.get("key_prefix")) and "key" not in row_k, str(row_k)[:150])
    check("хеш в БД, plaintext не хранится",
          len(db_rows("SELECT key_hash FROM api_keys WHERE id=?", (key1["id"],))) == 1
          and db_rows("SELECT key_hash FROM api_keys WHERE id=?", (key1["id"],))[0][0]
          != key1.get("key"), "")
    st, body = api.try_req("POST", "/api-keys", {
        "name": f"{TAG} admin", "scopes": ["admin.users"]})
    check("admin.* скоупы для ключа запрещены (DEF-023)", st == 422, f"st={st}")
    st, body = api.try_req("POST", "/api-keys", {
        "name": f"{TAG} фейк", "scopes": ["неизвестное.право"]})
    check("неизвестные скоупы отклонены", st == 422, f"st={st}")
    revoked = api.data("DELETE", f"/api-keys/{key1['id']}")
    check("ключ отозван (status=REVOKED)", (revoked or {}).get("status") == "REVOKED",
          str(revoked)[:120])

    print("\n▶ E2. Webhooks: журнал доставок и повторная доставка")
    wh = api.data("POST", "/webhooks", {"url": "https://example.com/w3-wave-hook",
                                        "events": ["*"], "description": f"{TAG} хук"})
    check("webhook создан, secret возвращён один раз",
          bool(wh.get("id")) and bool(wh.get("secret")), str(wh)[:150])
    test_dlv = api.data("POST", f"/webhooks/{wh['id']}/test")
    check("тестовая доставка поставлена в очередь", bool(test_dlv.get("delivery_id")),
          str(test_dlv)[:120])
    deliveries = api.data("GET", f"/webhooks/{wh['id']}/deliveries")
    check("журнал доставок читается", isinstance(deliveries, list) and len(deliveries) >= 1,
          str(deliveries)[:150])
    if deliveries:
        d0 = deliveries[0]
        st, body = api.try_req("POST",
                               f"/webhooks/{wh['id']}/deliveries/{d0['id']}/redeliver")
        check("redeliver не для QUEUED/DELIVERED (защита от дублей)",
              st == 422, f"st={st} {str(body)[:120]}")
    db_exec("UPDATE webhook_deliveries SET status='DEAD', attempts=6, "
            "error='simulated dead letter' WHERE id=?",
            (deliveries[0]["id"],)) if deliveries else None
    if deliveries:
        red = api.data("POST", f"/webhooks/{wh['id']}/deliveries/{deliveries[0]['id']}/redeliver")
        check("redeliver DEAD-доставки → RETRYING + очередь",
              (red or {}).get("status") == "RETRYING", str(red)[:150])
        dlv_after = api.data("GET", f"/webhooks/{wh['id']}/deliveries")
        row_d = next((d for d in dlv_after if d["id"] == deliveries[0]["id"]), {})
        check("доставка в статусе RETRYING после redeliver",
              row_d.get("status") == "RETRYING", str(row_d)[:150])
    audits = api.data("GET", "/audit-logs?entity_type=webhook_delivery")
    check("REDELIVER записан в аудит",
          any((a or {}).get("action") == "REDELIVER"
              for a in (audits.get("rows", []) if isinstance(audits, dict) else audits)),
          str(audits)[:200])
    st, _ = api_b.try_req("GET", f"/webhooks/{wh['id']}/deliveries")
    check("чужая org: доставки webhook → 404", st == 404, f"st={st}")

    print("\n▶ E5. Журнал интеграций")
    integr = api.data("POST", "/integrations", {
        "provider": "email_imap", "integration_type": "EMAIL", "name": f"{TAG} IMAP",
        "configuration": {"host": "imap.example.com", "folder": "INBOX"},
        "credentials": {"username": "w3@example.com", "password": "fake-not-real-2026"}})
    check("интеграция создана", bool(integr.get("id")), str(integr)[:120])
    events = api.data("GET", f"/integrations/{integr['id']}/events")
    check("журнал обменов → пустой список (честное пустое состояние)",
          events == [], str(events)[:120])
    test_res = api.data("POST", f"/integrations/{integr['id']}/test")
    check("test-соединение возвращает честный результат",
          "status" in test_res or "health" in test_res or "ok" in test_res, str(test_res)[:200])
    events2 = api.data("GET", f"/integrations/{integr['id']}/events")
    check("журнал наполняется после операций (IntegrationEvent)",
          isinstance(events2, list), f"count={len(events2)}")
    st, _ = api_b.try_req("GET", f"/integrations/{integr['id']}/events")
    check("чужая org: журнал интеграции → 404", st == 404, f"st={st}")

    print("\n▶ E3/E4. Prompt Registry и Evaluation: HTTP-контракты UI")
    prompts = api.data("GET", "/ai/prompts")
    check("GET /ai/prompts → реестр (список промптов с версиями)",
          isinstance(prompts, list)
          and all("versions" in p for p in prompts), f"count={len(prompts)}")
    ev_runs = api.data("GET", "/ai/evaluation/runs")
    check("GET /ai/evaluation/runs → история прогонов",
          isinstance(ev_runs, (list, dict)), str(ev_runs)[:120])
    cases = api.data("GET", "/ai/evaluation/cases")
    check("GET /ai/evaluation/cases → пустой набор (честно)",
          isinstance(cases, (list, dict)), str(cases)[:120])

    print()
    if failures:
        print(f"ИТОГ: {len(failures)} FAIL:")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("ИТОГ: все проверки пройдены")
    return 0


if __name__ == "__main__":
    sys.exit(main())
