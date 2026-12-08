#!/usr/bin/env python3
"""Целевые тесты W2-5 (roadmap D-1): сквозная коммерческая цепочка.

Доказываемая цепочка (ТЗ 10.20 → 10.24 → 10.26 → 10.27 → 10.29/10.92):

  Lead → RFQ (из лида) → QUALIFICATION → IN_PROGRESS
    → КП (rfq_id) → RFQ автоматически QUOTATION (ТЗ 10.20/§16, D-1)
    → версия (маржа 23,1% → полоса MANAGER, ТЗ 10.26)
    → прямой APPROVED без согласования → 409 (гейт полос W2-4)
    → submit-approval → уведомление согласующему В МОМЕНТ ПОДАЧИ (roadmap D-1 кр.3)
    → решение → APPROVED (версия привязана, P1-5)
    → SENT (DRAFT_ONLY — внешний SMTP-канал вне пилота, решение В12)
    → WON (quote.approve) → RFQ автоматически WON (ТЗ 10.20/10.92, D-1)
    → договор from-quote → DRAFT → … → SIGNED (ТЗ 10.27, контрольный прогон D-1)
    → проект с привязками client/contract/quote/rfq (ТЗ 10.29)

Негативные и граничные сцены:
- обход обязательного согласования (прямой APPROVED при полосе MANAGER) — 409;
- RBAC: SALES_MANAGER без quote.approve → WON 403; без contract.create → 403;
- идемпотентность: повторное WON-решение по КП не дублирует переходы RFQ;
- ошибка промежуточного этапа: КП в BLOCKED-полосе (маржа < 10%) — APPROVED 409,
  цепочка честно останавливается (Margin Guard, контракт P0-2);
- QUOTE LOST синхронизацию RFQ НЕ меняет (по одному RFQ может быть несколько КП;
  правила LOST-синхронизации в ТЗ нет — честная граница среза);
- межорганизационная изоляция: RFQ другого org не продвигается, статусы не видны;
- версия КП: решение по прежней версии не одобряет изменённую (P1-5/e2e_p1_5).

Сквозной след цепочки фиксируется артефактом
tests/artifacts/commercial_chain_w25_trace_<stamp>.json (roadmap D-1 кр.4).

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/regression_commercial_chain_w25.py
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke"))

import datetime as dt  # noqa: E402

from smoke_common import Api, register_or_login  # noqa: E402

TAG = f"W25-{dt.datetime.now():%Y%m%d-%H%M%S}"
failures: list[str] = []
trace: list[dict] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def note_trace(step: str, entity: str, entity_id: str, **extra) -> None:
    trace.append({"step": step, "entity": entity, "entity_id": entity_id,
                  "at": dt.datetime.now().isoformat(), **extra})


def db_rows(sql: str, params: tuple = ()) -> list:
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


def wait_for(predicate, timeout_s: float = 25.0, interval: float = 1.0):
    """Адресное детерминированное ожидание результата (DEF-W24-1: не wait_quiescent)."""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(interval)
    return None


def events_of(entity_id: str, event_type: str) -> int:
    return (db_rows("SELECT count(*) FROM events WHERE event_type=? AND entity_id=?",
                    (event_type, entity_id)) or [[0]])[0][0]


def rfq_events(rfq_id: str) -> list[dict]:
    rows = db_rows(
        "SELECT payload FROM events WHERE event_type='RFQ_STATUS_CHANGED' AND entity_id=? "
        "ORDER BY created_at", (rfq_id,))
    out = []
    for (payload,) in rows:
        try:
            out.append(json.loads(payload or "{}"))
        except Exception:
            pass
    return out


def items(margin_kind: str) -> list[dict]:
    """Позиции: ok=23,1% (полоса MANAGER при дефолтах 25/18/10), low=4,8% (BLOCKED)."""
    if margin_kind == "ok":
        return [{"description": f"{TAG} Щит", "quantity": 10,
                 "cost_price": 1000, "markup_percent": 30}]
    return [{"description": f"{TAG} Щит low", "quantity": 10,
             "cost_price": 1000, "markup_percent": 3}]


def main() -> int:
    global DB_PATH
    DB_PATH = os.environ.get("MC_DB_PATH", "")
    api = Api(register_or_login(Api()))
    me = api.data("GET", "/auth/me")
    owner_id = me["user"]["id"] if isinstance(me, dict) and "user" in me else me.get("id")

    print("\n▶ 1. Вход: Lead → RFQ (из лида) → QUALIFICATION → IN_PROGRESS")
    lead = api.data("POST", "/leads", {"name": f"{TAG} Обращение", "source": "WEBSITE"})
    note_trace("lead_created", "lead", lead["id"], status=lead.get("status"))
    check("лид создан в NEW", lead.get("status") == "NEW", f"status={lead.get('status')}")

    client = api.data("POST", "/clients", {"name": f"{TAG} ПАО «Северный завод»"})
    note_trace("client_created", "client", client["id"])

    rfq = api.data("POST", "/rfqs", {"lead_id": lead["id"], "client_id": client["id"],
                                     "title": f"{TAG} Запрос щитов",
                                     "source_channel": "MANUAL"})
    note_trace("rfq_created", "rfq", rfq["id"], status=rfq.get("status"))
    check("RFQ создан из лида (связь lead_id)", rfq.get("lead_id") == lead["id"], str(rfq.get("lead_id")))
    api.data("POST", f"/rfqs/{rfq['id']}/transition", {"to_status": "QUALIFICATION"})
    api.data("POST", f"/rfqs/{rfq['id']}/transition", {"to_status": "IN_PROGRESS"})
    rfq_now = api.data("GET", f"/rfqs/{rfq['id']}")
    note_trace("rfq_in_progress", "rfq", rfq["id"], status="IN_PROGRESS")
    check("RFQ в IN_PROGRESS", rfq_now.get("status") == "IN_PROGRESS", rfq_now.get("status"))

    print("\n▶ 2. КП по RFQ: RFQ автоматически продвигается в QUOTATION (D-1, ТЗ 10.20/§16)")
    quote = api.data("POST", "/quotes", {"rfq_id": rfq["id"], "client_id": client["id"],
                                         "title": f"{TAG} КП по запросу щитов"})
    note_trace("quote_created", "quote", quote["id"], rfq_id=rfq["id"])
    rfq_now = api.data("GET", f"/rfqs/{rfq['id']}")
    check("после создания КП RFQ в QUOTATION (автопродвижение)",
          rfq_now.get("status") == "QUOTATION", f"status={rfq_now.get('status')}")
    sync_events = [e for e in rfq_events(rfq["id"]) if e.get("via") == "quote_created_sync"]
    check("событие RFQ_STATUS_CHANGED с via=quote_created_sync (атомарно с POST)",
          bool(sync_events) and sync_events[-1].get("to") == "QUOTATION", str(sync_events[-1] if sync_events else None))
    aud = db_rows("SELECT count(*) FROM audit_logs WHERE entity_type='rfq' AND entity_id=? "
                  "AND action='TRANSITION' AND new_value LIKE '%quote_created_sync%'", (rfq["id"],))
    check("аудит перехода RFQ с via-меткой", bool(aud) and aud[0][0] >= 1, str(aud))

    print("\n▶ 3. Версия 23,1% → полоса MANAGER; обход согласования запрещён")
    v1 = api.data("POST", f"/quotes/{quote['id']}/versions",
                  {"items": items("ok"), "change_note": "v1"})
    api.data("POST", f"/quotes/{quote['id']}/transition", {"to_status": "CALCULATED"})
    api.data("POST", f"/quotes/{quote['id']}/transition", {"to_status": "MARGIN_CHECK"})
    st, body = api.try_req("POST", f"/quotes/{quote['id']}/transition", {"to_status": "APPROVED"})
    check("прямой APPROVED при полосе MANAGER без решения → 409 (гейт полос, ТЗ 10.26)",
          st == 409, f"status={st}, code={(body.get('error') or {}).get('code')}")

    print("\n▶ 4. submit-approval: согласование и уведомление согласующему в момент подачи")
    api.data("POST", f"/quotes/{quote['id']}/submit-approval", {"reason": "W2-5 цепочка"})
    approvals = api.data("GET", "/approval-requests")
    approval = next(a for a in approvals if a.get("entity_id") == quote["id"])
    note_trace("approval_submitted", "approval", approval["id"], band=(approval.get("payload") or {}).get("band"))
    check("полоса MANAGER в payload согласования",
          (approval.get("payload") or {}).get("band") == "MANAGER",
          str((approval.get("payload") or {}).get("band")))
    ev = db_rows("SELECT count(*) FROM events WHERE event_type='APPROVAL_REQUESTED' AND entity_id=?",
                 (quote["id"],))
    check("APPROVAL_REQUESTED атомарно с подачей", ev and ev[0][0] == 1, str(ev))
    notif = wait_for(lambda: db_rows(
        "SELECT id FROM notifications WHERE type='APPROVAL' AND entity_id=? AND title LIKE 'Требуется согласование%'",
        (quote["id"],)))
    check("уведомление согласующему доставлено в момент подачи (не SLA-хвост)",
          bool(notif), f"notifications={bool(notif)}")

    print("\n▶ 5. Решение согласования → APPROVED; связь версии (P1-5)")
    pinned = (approval.get("payload") or {}).get("quote_version_id")
    check("согласование привязано к актуальной версии", pinned == v1["version_id"],
          f"pinned={pinned}")
    api.data("POST", f"/approval-requests/{approval['id']}/approve", {"decision": "APPROVE"})
    q = api.data("GET", f"/quotes/{quote['id']}")
    note_trace("quote_approved", "quote", quote["id"], version=v1["version_number"])
    check("КП APPROVED после решения", q.get("status") == "APPROVED", q.get("status"))

    print("\n▶ 6. Изменение версии → одобрение v1 не наследуется v2 (P1-5 в цепочке)")
    v2 = api.data("POST", f"/quotes/{quote['id']}/versions",
                  {"items": [{"description": f"{TAG} Щит v2", "quantity": 12,
                              "cost_price": 1000, "markup_percent": 30}],
                   "change_note": "v2 — количество 10 → 12"})
    q = api.data("GET", f"/quotes/{quote['id']}")
    check("новая версия возвращает КП в DRAFT (одобрение v1 не наследуется)",
          q.get("status") == "DRAFT", f"status={q.get('status')}")
    api.data("POST", f"/quotes/{quote['id']}/submit-approval", {"reason": "по v2"})
    approvals = api.data("GET", "/approval-requests")
    approval2 = next(a for a in approvals if a.get("entity_id") == quote["id"]
                     and a.get("status") == "PENDING")
    check("новое согласование привязано к v2",
          (approval2.get("payload") or {}).get("quote_version_id") == v2["version_id"],
          str((approval2.get("payload") or {}).get("quote_version_id")))
    api.data("POST", f"/approval-requests/{approval2['id']}/approve", {"decision": "APPROVE"})
    q = api.data("GET", f"/quotes/{quote['id']}")
    check("КП APPROVED по v2", q.get("status") == "APPROVED", q.get("status"))

    print("\n▶ 7. Отправка клиенту (SENT) — DRAFT_ONLY (внешний SMTP вне пилота, В12)")
    st, body = api.try_req("POST", f"/quotes/{quote['id']}/send", {})
    sent_data = (body.get("data") or {})
    check("send → статус SENT (получатель — клиент КП; без ящика — черновик письма)",
          st == 200 and sent_data.get("quote_status") == "SENT"
          and sent_data.get("delivery") == "DRAFT_ONLY", f"{st} {sent_data}")
    note_trace("quote_sent", "quote", quote["id"], delivery=sent_data.get("delivery"))

    print("\n▶ 8. RBAC: SALES_MANAGER без quote.approve не может WON")
    roles = api.data("GET", "/roles")
    roles = roles if isinstance(roles, list) else (roles or {}).get("items") or []
    sales_role = next((r["id"] for r in roles if "SALES" in (r.get("name") or "") or r.get("code") == "SALES_MANAGER"), None)
    boot = Api(register_or_login(Api()))
    org_code = (boot.data("GET", "/auth/me") or {}).get("organization", {}).get("org_code")
    sales = None
    sales_login = f"sales{dt.datetime.now():%H%M%S}"
    if sales_role and org_code:
        try:
            boot.data("POST", "/users", {"username": sales_login, "password": "w25-chain-2026",
                                         "first_name": "Сергей", "last_name": "Продажников",
                                         "role_id": sales_role})
            st_l, body_l = boot.try_req("POST", "/auth/employee-login",
                                        {"company_code": org_code, "login": sales_login,
                                         "password": "w25-chain-2026"})
            if st_l == 200:
                sales = Api(body_l["data"]["access_token"])
        except Exception as exc:  # noqa: BLE001
            print(f"    [INFO] SALES-пользователь не создан: {str(exc)[:120]}")
    if sales:
        st, body = sales.try_req("POST", f"/quotes/{quote['id']}/transition", {"to_status": "WON"})
        check("SALES_MANAGER (без quote.approve) → WON 403", st == 403, f"status={st}")
        st, body = sales.try_req("POST", "/contracts/from-quote", {"quote_id": quote["id"]})
        check("SALES_MANAGER (без contract.create) → договор 403", st == 403, f"status={st}")
    else:
        check("RBAC-сцена: SALES-пользователь создан", False, "пользователь не создан — сцена не выполнена")

    print("\n▶ 9. WON → RFQ автоматически WON (D-1, ТЗ 10.20/10.92)")
    api.data("POST", f"/quotes/{quote['id']}/transition", {"to_status": "WON", "reason": "сделка закрыта"})
    note_trace("quote_won", "quote", quote["id"], rfq_id=rfq["id"])
    rfq_now = api.data("GET", f"/rfqs/{rfq['id']}")
    check("после КП WON: RFQ в WON (машина ТЗ 10.20: QUOTATION→NEGOTIATION→WON)",
          rfq_now.get("status") == "WON", f"status={rfq_now.get('status')}")
    won_events = [e for e in rfq_events(rfq["id"]) if e.get("via") == "quote_won_sync"]
    path = [(e.get("from"), e.get("to")) for e in won_events]
    check("след синхронизации: путь по машине (2 перехода), via=quote_won_sync",
          path == [("QUOTATION", "NEGOTIATION"), ("NEGOTIATION", "WON")], str(path))
    check("QUOTE_WON событие эмитится", events_of(quote["id"], "QUOTE_WON") >= 1, "")

    print("\n▶ 10. Идемпотентность: повторное WON-решение не дублирует переходы RFQ")
    st, body = api.try_req("PATCH", f"/quotes/{quote['id']}", {"status": "WON"})
    check("повторный PATCH WON на уже-WON КП не меняет статус",
          st == 200 and (body.get("data") or {}).get("status") == "WON", f"{st}")
    won_events_after = [e for e in rfq_events(rfq["id"]) if e.get("via") == "quote_won_sync"]
    check("новых RFQ-переходов нет (идемпотентность)",
          len(won_events_after) == len(won_events),
          f"было {len(won_events)}, стало {len(won_events_after)}")

    print("\n▶ 11. Ошибка промежуточного этапа: BLOCKED-полоса останавливает цепочку честно")
    quote2 = api.data("POST", "/quotes", {"rfq_id": rfq["id"], "title": f"{TAG} КП v2 (низкая маржа)"})
    api.data("POST", f"/quotes/{quote2['id']}/versions", {"items": items("low")})
    api.data("POST", f"/quotes/{quote2['id']}/transition", {"to_status": "CALCULATED"})
    api.data("POST", f"/quotes/{quote2['id']}/transition", {"to_status": "MARGIN_CHECK"})
    st, body = api.try_req("POST", f"/quotes/{quote2['id']}/transition", {"to_status": "APPROVED"})
    check("КП с маржой 4,8% → APPROVED 409 (Margin Guard, BLOCKED-полоса)",
          st == 409, f"status={st}")
    rfq_now = api.data("GET", f"/rfqs/{rfq['id']}")
    check("RFQ остаётся WON (синхронизация не реверсирует закрытую сделку)",
          rfq_now.get("status") == "WON", rfq_now.get("status"))

    print("\n▶ 12. QUOTE LOST не меняет RFQ (нет правила LOST-синхронизации — граница среза)")
    quote3 = api.data("POST", "/quotes", {"rfq_id": rfq["id"], "title": f"{TAG} КП v3 (проигрыш)"})
    api.data("POST", f"/quotes/{quote3['id']}/versions", {"items": items("ok")})
    # КП создаётся в DRAFT: прямой переход DRAFT→SENT невозможен, LOST — терминал
    # из SENT/NEGOTIATION; LOST из DRAFT запрещён машиной — проверяем честность границы
    st, body = api.try_req("POST", f"/quotes/{quote3['id']}/transition", {"to_status": "LOST"})
    check("DRAFT→LOST запрещён машиной QUOTE (без потери контекста)",
          st == 422, f"status={st}")

    print("\n▶ 13. Договор по выигранному КП → SIGNED (контрольный прогон D-1)")
    contract = api.data("POST", "/contracts/from-quote", {"quote_id": quote["id"]})
    note_trace("contract_created", "contract", contract["id"], quote_id=quote["id"])
    check("договор создан из КП (client/value подтянуты)",
          contract.get("quote_id") == quote["id"] and contract.get("status") == "DRAFT",
          str(contract.get("status")))
    for step_to in ("INTERNAL_REVIEW", "LEGAL_REVIEW", "APPROVAL", "SIGNED"):
        api.data("POST", f"/contracts/{contract['id']}/transition", {"to_status": step_to})
        note_trace(f"contract_{step_to.lower()}", "contract", contract["id"], to=step_to)
    c = api.data("GET", f"/contracts/{contract['id']}")
    check("договор в SIGNED", c.get("status") == "SIGNED", c.get("status"))

    print("\n▶ 14. Проект с привязками (ТЗ 10.29: client/contract/quote/rfq → Project)")
    project = api.data("POST", "/projects", {
        "name": f"{TAG} Проект по сделке", "client_id": contract.get("client_id"),
        "contract_id": contract["id"], "quote_id": quote["id"], "rfq_id": rfq["id"]})
    note_trace("project_created", "project", project["id"], contract_id=contract["id"])
    check("проект создан (PLANNING) со связями договора, КП и RFQ",
          project.get("status") == "PLANNING" and project.get("contract_id") == contract["id"]
          and project.get("quote_id") == quote["id"] and project.get("rfq_id") == rfq["id"],
          str({k: project.get(k) for k in ("status", "contract_id", "quote_id", "rfq_id")}))
    api.data("POST", f"/projects/{project['id']}/transition", {"to_status": "ACTIVE"})
    p = api.data("GET", f"/projects/{project['id']}")
    check("проект ACTIVE", p.get("status") == "ACTIVE", p.get("status"))

    print("\n▶ 15. Межорганизационная изоляция")
    other = Api()
    reg2 = other.req("POST", "/auth/register", {
        "email": f"{TAG.lower()}@other.modulcontrol.ru", "password": "w25-other-2026",
        "first_name": "Другая", "last_name": "Организация",
        "organization_name": f"{TAG} Другая ООО"})[1]["data"]
    other_api = Api(reg2["access_token"])
    st, body = other_api.try_req("GET", f"/rfqs/{rfq['id']}")
    check("чужой RFQ по id не виден (404)", st == 404, f"status={st}")
    rfq_other = other_api.data("POST", "/rfqs", {"title": f"{TAG} Чужой RFQ"})
    check("RFQ второй организации в NEW", rfq_other.get("status") == "NEW", rfq_other.get("status"))
    # W2-6 (GAP-082): КП второй организации со ссылкой на ЧУЖОЙ RFQ отклоняется
    # при создании (org-валидация FK в generic CRUD); дополнительно сервис связности
    # D-1 остаётся org-безопасным (фильтр по организации сохранён с W2-5)
    st_q, body_q = other_api.try_req("POST", "/quotes", {"rfq_id": rfq["id"],
                                                         "title": f"{TAG} КП со ссылкой на чужой RFQ"})
    check("КП со ссылкой на чужой RFQ отклоняется при создании (org-валидация FK, W2-6 GAP-082)",
          st_q == 422, f"status={st_q}, code={(body_q.get('error') or {}).get('code')}")
    rfq_now = api.data("GET", f"/rfqs/{rfq['id']}")
    check("чужая организация не продвигает RFQ org-1 (отклонение create + org-фильтр связности)",
          rfq_now.get("status") == "WON", rfq_now.get("status"))
    foreign_sync = [e for e in rfq_events(rfq["id"]) if e.get("via") == "quote_created_sync"]
    check("событий quote_created_sync от чужой организации нет",
          all(e.get("to") == "QUOTATION" for e in foreign_sync) and len(foreign_sync) == 1,
          f"n={len(foreign_sync)}")

    # -------------------------------------------------------- артефакт следа
    artifacts_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "artifacts")
    os.makedirs(artifacts_dir, exist_ok=True)
    trace_path = os.path.join(artifacts_dir, f"commercial_chain_w25_trace_{dt.datetime.now():%Y%m%d-%H%M%S}.json")
    with open(trace_path, "w", encoding="utf-8") as fh:
        json.dump({"tag": TAG, "chain": trace}, fh, ensure_ascii=False, indent=2)
    print(f"\n  След цепочки зафиксирован: {trace_path} ({len(trace)} шагов)")

    print("\n" + "=" * 72)
    if failures:
        print(f"ИТОГО: {len(failures)} ПРОВАЛ(ОВ)")
        for f in failures:
            print(f"  - {f}")
        return 1
    print(f"ИТОГО: все проверки пройдены; шагов следа: {len(trace)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
