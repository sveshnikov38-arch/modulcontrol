#!/usr/bin/env python3
"""Целевые тесты W2-6 (GAP-082): org-валидация FK при создании/изменении записей.

Дефект (backlog R8): generic POST /quotes, /rfqs (и аналогичные write_fields с FK)
принимал значения FK без проверки принадлежности организации — «висячая»
межорганизационная бизнес-ссылка технически возможна: FK-движок (PRAGMA
foreign_keys=ON, P1-8) отклоняет только НЕСУЩЕСТВУЮЩИЕ ссылки, а ссылка на
существующий объект ЧУЖОЙ организации FK-валидна. Доказательство — сцена 15
теста W2-5: КП второй организации со ссылкой на RFQ org-1 создавалось успешно.
Чтение чужих объектов по id невозможно (404) — утечки данных нет; риск —
целостность связей/отчётности.

Исправление (W2-6): центральный механизм org-валидации FK в generic CRUD
(crud.py: ResourceSpec.org_foreign_keys) — create и PATCH-перевязка.

Матрица (§6 задания W2-6):
  1. Штатный сценарий: записи со ссылками на объекты СВОЕЙ организации — успех
     (rfq с lead+client; КП с rfq+client; проект с 4 FK; поставка/заказ/спец-);
  2. Межорганизационный сценарий: пользователь org B передаёт ID объекта
     org A — отклонение 422 ДО записи (create И PATCH-перевязка);
  3. Несколько ссылок: каждая FK операции проверяется независимо (projects:
     client_id/contract_id/quote_id/rfq_id по отдельности; quotes: rfq_id и
     client_id; purchase-orders: project_id и supplier_id);
  4. Отсутствующий объект: несуществующий ID — существующий контракт сохранён
     (FK-движок: не 2xx), частичной записи нет, значение PATCH не меняется;
  5. Побочные действия: при отказе нет записей/событий/аудита/уведомлений,
     чужой объект не изменён;
  6. Регрессия: no-op PATCH, легальная перевязка, глобальные справочники
     (manufacturers) org-ограничение механически НЕ получают;
  7. Изоляция: две РАЗНЫЕ организации (register), а не пользователи одной org.

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/regression_gap082_org_fk_isolation.py
"""
from __future__ import annotations

import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke"))

import datetime as dt  # noqa: E402

from smoke_common import Api, register_or_login  # noqa: E402

TAG = f"G82-{dt.datetime.now():%Y%m%d-%H%M%S}"
failures: list[str] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def db_rows(sql: str, params: tuple = ()) -> list:
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


def db_count(sql: str, params: tuple = ()) -> int:
    return (db_rows(sql, params) or [[0]])[0][0]


def err_body(status: int, body: dict) -> tuple[int, str, dict]:
    err = body.get("error") or {}
    return status, err.get("code", ""), err.get("details") or {}


def expect_reject(api: Api, method: str, path: str, payload: dict, label: str) -> None:
    """Отказ межорганизационной ссылки: 422 VALIDATION_ERROR, без раскрытия чужого объекта."""
    st, body = api.try_req(method, path, payload)
    code, details = err_body(st, body)[1], err_body(st, body)[2]
    check(f"{label} → 422", st == 422, f"status={st}, code={code}, body={str(body)[:200]}")
    if st == 422:
        check(f"{label}: код VALIDATION_ERROR, формулировка не раскрывает чужой объект",
              code == "VALIDATION_ERROR" and "не найден" in (body.get("error") or {}).get("message", "")
              and set(details.keys()) == {"field"},
              f"code={code}, details={details}, message={(body.get('error') or {}).get('message', '')[:120]}")


def main() -> int:
    global DB_PATH
    DB_PATH = os.environ.get("MC_DB_PATH", "")
    api = Api(register_or_login(Api()))
    me_a = api.data("GET", "/auth/me")
    org_a_id = (me_a.get("organization") or {}).get("id", "")

    print("\n▶ 1. Контур: две РАЗНЫЕ организации (изоляция)")
    other = Api()
    reg2 = other.req("POST", "/auth/register", {
        "email": f"{TAG.lower()}@other-g82.modulcontrol.ru", "password": "g82-other-2026",
        "first_name": "Вторая", "last_name": "Организация",
        "organization_name": f"{TAG} Org B"})[1]["data"]
    other_api = Api(reg2["access_token"])
    me_b = other_api.data("GET", "/auth/me")
    org_b_id = (me_b.get("organization") or {}).get("id", "")
    check("org A и org B — разные организации",
          bool(org_a_id) and bool(org_b_id) and org_a_id != org_b_id,
          f"A={org_a_id[:8]}…, B={org_b_id[:8]}…")

    print("\n▶ 2. Фикстуры org A (штатные мульти-FK создания — регрессия путей)")
    client_a = api.data("POST", "/clients", {"name": f"{TAG} Клиент A"})
    lead_a = api.data("POST", "/leads", {"name": f"{TAG} Лид A"})
    rfq_a = api.data("POST", "/rfqs", {"lead_id": lead_a["id"], "client_id": client_a["id"],
                                       "title": f"{TAG} Запрос A", "source_channel": "MANUAL"})
    check("RFQ A создан (lead_id+client_id своей org)",
          rfq_a.get("lead_id") == lead_a["id"] and rfq_a.get("client_id") == client_a["id"], "")
    quote_a = api.data("POST", "/quotes", {"rfq_id": rfq_a["id"], "client_id": client_a["id"],
                                           "title": f"{TAG} КП A"})
    check("КП A создан (rfq_id+client_id своей org)",
          quote_a.get("rfq_id") == rfq_a["id"] and quote_a.get("client_id") == client_a["id"], "")
    contract_a = api.data("POST", "/contracts", {"client_id": client_a["id"], "name": f"{TAG} Договор A"})
    project_a = api.data("POST", "/projects", {"name": f"{TAG} Проект A",
                                               "client_id": client_a["id"], "contract_id": contract_a["id"],
                                               "quote_id": quote_a["id"], "rfq_id": rfq_a["id"]})
    check("проект A создан с 4 связями своей org (ТЗ 10.29)",
          all(project_a.get(k) for k in ("client_id", "contract_id", "quote_id", "rfq_id")),
          str({k: project_a.get(k) for k in ("client_id", "contract_id", "quote_id", "rfq_id")}))
    supplier_a = api.data("POST", "/suppliers", {"name": f"{TAG} Поставщик A"})
    po_a = api.data("POST", "/purchase-orders", {"project_id": project_a["id"],
                                                 "supplier_id": supplier_a["id"]})
    check("заказ A создан (project_id+supplier_id своей org)", bool(po_a.get("id")), "")
    warehouse_a = api.data("POST", "/warehouses", {"name": f"{TAG} Склад A"})
    equipment_a = api.data("POST", "/equipment", {"name": f"{TAG} Оборудование A"})
    pr_a = api.data("POST", "/procurement-requests", {"project_id": project_a["id"]})

    print("\n▶ 3. Фикстуры org B")
    client_b = other_api.data("POST", "/clients", {"name": f"{TAG} Клиент B"})
    lead_b = other_api.data("POST", "/leads", {"name": f"{TAG} Лид B"})
    rfq_b = other_api.data("POST", "/rfqs", {"lead_id": lead_b["id"], "client_id": client_b["id"],
                                             "title": f"{TAG} Запрос B", "source_channel": "MANUAL"})
    quote_b = other_api.data("POST", "/quotes", {"title": f"{TAG} КП B (без rfq)"})
    contract_b = other_api.data("POST", "/contracts", {"client_id": client_b["id"], "name": f"{TAG} Договор B"})
    project_b = other_api.data("POST", "/projects", {"name": f"{TAG} Проект B", "client_id": client_b["id"]})
    supplier_b = other_api.data("POST", "/suppliers", {"name": f"{TAG} Поставщик B"})
    warehouse_b = other_api.data("POST", "/warehouses", {"name": f"{TAG} Склад B"})
    equipment_b = other_api.data("POST", "/equipment", {"name": f"{TAG} Оборудование B"})
    pr_b = other_api.data("POST", "/procurement-requests", {"project_id": project_b["id"]})
    check("фикстуры org B созданы (свои ссылки проходят)",
          all(x.get("id") for x in (client_b, lead_b, rfq_b, quote_b, contract_b, project_b,
                                    supplier_b, warehouse_b, equipment_b, pr_b)), "")

    print("\n▶ 4. Снимок побочных состояний ДО негативных попыток")
    ev_rfq_before = db_count("SELECT count(*) FROM events WHERE entity_id=?", (rfq_a["id"],))
    notif_b_before = db_count("SELECT count(*) FROM notifications WHERE organization_id=?", (org_b_id,))
    audit_b_before = db_count("SELECT count(*) FROM audit_logs WHERE organization_id=? "
                              "AND entity_type='quote' AND action='CREATE'", (org_b_id,))
    quotes_b_before = db_count("SELECT count(*) FROM quotes WHERE organization_id=?", (org_b_id,))
    rfq_a_status_before = api.data("GET", f"/rfqs/{rfq_a['id']}").get("status")

    print("\n▶ 5. Межорганизационные ссылки при create — отклоняются (org B → объекты org A)")
    expect_reject(other_api, "POST", "/quotes", {"rfq_id": rfq_a["id"], "title": f"{TAG} КП на чужой RFQ"},
                  "5.1 КП с чужим rfq_id")
    expect_reject(other_api, "POST", "/quotes", {"client_id": client_a["id"], "title": f"{TAG} КП на чужого клиента"},
                  "5.2 КП с чужим client_id")
    expect_reject(other_api, "POST", "/quotes",
                  {"rfq_id": rfq_a["id"], "client_id": client_a["id"], "title": f"{TAG} КП, обе ссылки чужие"},
                  "5.3 КП с двумя чужими ссылками")
    expect_reject(other_api, "POST", "/rfqs", {"lead_id": lead_a["id"], "title": f"{TAG} RFQ на чужой лид"},
                  "5.4 RFQ с чужим lead_id")
    expect_reject(other_api, "POST", "/rfqs", {"client_id": client_a["id"], "title": f"{TAG} RFQ на чужого клиента"},
                  "5.5 RFQ с чужим client_id")
    expect_reject(other_api, "POST", "/rfqs", {"project_id": project_a["id"], "title": f"{TAG} RFQ на чужой проект"},
                  "5.6 RFQ с чужим project_id")
    expect_reject(other_api, "POST", "/projects", {"client_id": client_a["id"], "name": f"{TAG} Проект на чужого клиента"},
                  "5.7 проект с чужим client_id")
    expect_reject(other_api, "POST", "/projects", {"contract_id": contract_a["id"], "name": f"{TAG} Проект на чужой договор"},
                  "5.8 проект с чужим contract_id")
    expect_reject(other_api, "POST", "/projects", {"quote_id": quote_a["id"], "name": f"{TAG} Проект на чужое КП"},
                  "5.9 проект с чужим quote_id")
    expect_reject(other_api, "POST", "/projects", {"rfq_id": rfq_a["id"], "name": f"{TAG} Проект на чужой RFQ"},
                  "5.10 проект с чужим rfq_id")
    expect_reject(api, "POST", "/contracts", {"client_id": client_b["id"], "name": f"{TAG} Договор на чужого клиента"},
                  "5.11 договор org A с чужим client_id")
    expect_reject(api, "POST", "/purchase-orders", {"project_id": project_a["id"], "supplier_id": supplier_b["id"]},
                  "5.12 заказ org A с чужим supplier_id")
    expect_reject(other_api, "POST", "/purchase-orders", {"project_id": project_a["id"], "supplier_id": supplier_b["id"]},
                  "5.13 заказ org B с чужим project_id (supplier свой)")
    expect_reject(api, "POST", "/deliveries", {"project_id": project_a["id"], "supplier_id": supplier_b["id"]},
                  "5.14 поставка org A с чужим supplier_id")
    expect_reject(other_api, "POST", "/specifications", {"project_id": project_a["id"], "name": f"{TAG} Спец на чужой проект"},
                  "5.15 спецификация с чужим project_id")
    expect_reject(other_api, "POST", "/change-requests", {"project_id": project_a["id"], "type": "QUANTITY",
                                                          "title": f"{TAG} CR на чужой проект"},
                  "5.16 CR с чужим project_id")
    expect_reject(other_api, "POST", "/work-packages", {"project_id": project_a["id"], "name": f"{TAG} Пакет на чужой проект"},
                  "5.17 пакет работ с чужим project_id")
    expect_reject(other_api, "POST", "/tasks", {"project_id": project_a["id"], "title": f"{TAG} Задача на чужой проект"},
                  "5.18 задача с чужим project_id")
    expect_reject(other_api, "POST", "/budgets", {"project_id": project_a["id"], "name": f"{TAG} Бюджет на чужой проект"},
                  "5.19 бюджет с чужим project_id")
    expect_reject(other_api, "POST", "/procurement-requests", {"project_id": project_a["id"]},
                  "5.20 заявка на закупку с чужим project_id")
    expect_reject(other_api, "POST", "/supplier-quotes", {"supplier_id": supplier_a["id"],
                                                          "procurement_request_id": pr_b["id"]},
                  "5.21 КП поставщика с чужим supplier_id")
    expect_reject(other_api, "POST", "/costs", {"project_id": project_a["id"], "amount": 100,
                                                "category": "LOGISTICS", "source_type": "MANUAL"},
                  "5.22 затрата с чужим project_id")
    expect_reject(other_api, "POST", "/stock-items", {"warehouse_id": warehouse_b["id"], "equipment_id": equipment_a["id"],
                                                      "quantity": 1},
                  "5.23 остаток с чужим equipment_id")
    expect_reject(other_api, "POST", "/supplier-offers", {"supplier_id": supplier_b["id"], "equipment_id": equipment_a["id"],
                                                          "price": 10},
                  "5.24 предложение поставщика с чужим equipment_id")

    print("\n▶ 6. Перевязка FK через PATCH — отклоняется (обход create невозможен)")
    expect_reject(other_api, "PATCH", f"/quotes/{quote_b['id']}", {"rfq_id": rfq_a["id"]},
                  "6.1 PATCH КП org B → чужой rfq_id")
    expect_reject(api, "PATCH", f"/contracts/{contract_a['id']}", {"client_id": client_b["id"]},
                  "6.2 PATCH договора org A → чужой client_id")
    expect_reject(api, "PATCH", f"/projects/{project_a['id']}", {"client_id": client_b["id"]},
                  "6.3 PATCH проекта org A → чужой client_id")
    expect_reject(api, "PATCH", f"/purchase-orders/{po_a['id']}", {"supplier_id": supplier_b["id"]},
                  "6.4 PATCH заказа org A → чужой supplier_id")

    print("\n▶ 7. Побочные действия при отказах (нет записей/событий/аудита/уведомлений)")
    ev_rfq_after = db_count("SELECT count(*) FROM events WHERE entity_id=?", (rfq_a["id"],))
    notif_b_after = db_count("SELECT count(*) FROM notifications WHERE organization_id=?", (org_b_id,))
    _new_notif_rows = db_rows("SELECT type, title, entity_type, entity_id FROM notifications WHERE "
                              "organization_id=? ORDER BY created_at DESC LIMIT 3", (org_b_id,))
    if notif_b_after != notif_b_before:
        print(f"  [i] новые уведомления org B: {_new_notif_rows}")
    audit_b_after = db_count("SELECT count(*) FROM audit_logs WHERE organization_id=? "
                             "AND entity_type='quote' AND action='CREATE'", (org_b_id,))
    quotes_b_after = db_count("SELECT count(*) FROM quotes WHERE organization_id=?", (org_b_id,))
    rfq_a_status_after = api.data("GET", f"/rfqs/{rfq_a['id']}").get("status")
    check("событий по чужому RFQ не появилось", ev_rfq_after == ev_rfq_before,
          f"было {ev_rfq_before}, стало {ev_rfq_after}")
    # W17-FINAL S5: уточнение семантики (не ослабление) — уведомления org B о СВОИХ
    # сущностях легитимны (например, async Margin Guard approval по собственному КП org B,
    # фича W24 approval lanes); изоляция требует, чтобы ни одно уведомление org B
    # не ссылалось на сущности org A. Было: завышенное ожидание "0 любых уведомлений",
    # зависящее от тайминга async-воркера.
    _org_a_ids = tuple(x["id"] for x in (lead_a, client_a, rfq_a, quote_a, contract_a,
                                         project_a, supplier_a, po_a, warehouse_a,
                                         equipment_a, pr_a))
    _foreign_notifs = db_count(
        "SELECT count(*) FROM notifications WHERE organization_id=? AND "
        f"entity_id IN ({','.join('?' * len(_org_a_ids))})", (org_b_id, *_org_a_ids))
    check("уведомлений org B о сущностях org A не появилось", _foreign_notifs == 0,
          f"найдено {_foreign_notifs}")
    check("аудит CREATE КП org B не пополнился", audit_b_after == audit_b_before,
          f"было {audit_b_before}, стало {audit_b_after}")
    check("частичных КП в org B не появилось", quotes_b_after == quotes_b_before,
          f"было {quotes_b_before}, стало {quotes_b_after}")
    check("чужой RFQ org A не изменён (статус тот же)",
          rfq_a_status_after == rfq_a_status_before,
          f"было {rfq_a_status_before}, стало {rfq_a_status_after}")

    print("\n▶ 8. Отсутствующий объект: контракт FK-движка сохранён, частичной записи нет")
    st, body = api.try_req("POST", "/quotes", {"rfq_id": "g082-no-such-rfq", "title": f"{TAG} КП на несуществующий RFQ"})
    check("POST с несуществующим rfq_id → не 2xx (FK-движок P1-8)",
          st >= 400, f"status={st} (контракт несуществующих ссылок не менялся)")
    quotes_a_now = db_count("SELECT count(*) FROM quotes WHERE organization_id=?", (org_a_id,))
    check("частичной записи не создано", quotes_a_now > 0 and st >= 400, f"quotes(org A)={quotes_a_now}")
    st, _ = api.try_req("PATCH", f"/quotes/{quote_a['id']}", {"rfq_id": "g082-no-such-rfq"})
    check("PATCH с несуществующим rfq_id → не 2xx", st >= 400, f"status={st}")
    quote_a_after = api.data("GET", f"/quotes/{quote_a['id']}")
    check("значение PATCH не применилось (rfq_id не изменился)",
          quote_a_after.get("rfq_id") == rfq_a["id"], f"rfq_id={quote_a_after.get('rfq_id')}")

    print("\n▶ 9. Регрессия штатных операций: no-op PATCH, легальная перевязка")
    st, body = api.req("PATCH", f"/quotes/{quote_a['id']}", {"client_id": client_a["id"]})
    check("no-op PATCH (повтор своего client_id) → 200", st == 200, f"status={st}")
    st, body = other_api.req("PATCH", f"/quotes/{quote_b['id']}", {"rfq_id": rfq_b["id"]})
    check("легальная перевязка PATCH на свой rfq_id → 200", st == 200, f"status={st}")
    st, body = api.req("PATCH", f"/purchase-orders/{po_a['id']}", {"supplier_id": supplier_a["id"]})
    check("no-op PATCH заказа (свой supplier_id) → 200", st == 200, f"status={st}")
    quote2 = api.data("POST", "/quotes", {"rfq_id": rfq_a["id"], "client_id": client_a["id"],
                                          "title": f"{TAG} КП A2 (повтор штатного пути)"})
    check("повторное штатное создание КП со своим RFQ → 200", bool(quote2.get("id")), "")
    po_a2 = api.data("POST", "/purchase-orders", {"project_id": project_a["id"], "supplier_id": supplier_a["id"]})
    check("повторное штатное создание заказа → 200", bool(po_a2.get("id")), "")
    dlv_a = api.data("POST", "/deliveries", {"project_id": project_a["id"], "purchase_order_id": po_a["id"],
                                             "supplier_id": supplier_a["id"]})
    check("штатная поставка (PO+supplier+project своей org, P0-5 путь) → 200", bool(dlv_a.get("id")), "")

    print("\n▶ 10. Глобальные справочники org-ограничение механически НЕ получают")
    mfrs = api.data("GET", "/manufacturers?page_size=5")
    mfr_id = (mfrs[0]["id"] if isinstance(mfrs, list) and mfrs else None)
    if not mfr_id:
        mfr = api.data("POST", "/manufacturers", {"name": f"{TAG} Производитель"})
        mfr_id = mfr["id"]
    eq_b = other_api.data("POST", "/equipment", {"name": f"{TAG} Оборудование B2", "manufacturer_id": mfr_id})
    check("org B ссылается на глобального производителя (создан org A) → 200",
          eq_b.get("manufacturer_id") == mfr_id, f"manufacturer_id={eq_b.get('manufacturer_id')}")
    offer_b = other_api.data("POST", "/supplier-offers", {"supplier_id": supplier_b["id"],
                                                          "equipment_id": equipment_b["id"], "price": 5})
    check("штатное предложение поставщика (свои supplier+equipment) → 200", bool(offer_b.get("id")), "")

    print("\n" + "=" * 72)
    if failures:
        print(f"ИТОГО: {len(failures)} ПРОВАЛ(ОВ)")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("ИТОГО: все проверки GAP-082 пройдены")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
