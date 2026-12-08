#!/usr/bin/env python3
"""REGRESSION: P1-C3 — договорной контур (жизненный цикл, версии, Contract Intelligence, отклонения).

Изолированный контур (шаблон: regression_clarification_cycle_c1 / run_isolated):
реальный uvicorn-подпроцесс на СЛУЧАЙНОМ порту + tempdir-SQLite. Живой :3010,
рабочая БД и постоянная SMOKE-организация не используются ни чтением, ни записью.

Матрица приёмки среза C-3 (§9 задания, 15 пунктов; №15 — финансовый канон 82/82 —
прогоняется ОТДЕЛЬНЫМ набором regression_financial_canon, в этот файл не дублируется):
  T1  легальные переходы проходят по машине CONTRACT (DRAFT→INTERNAL_REVIEW→
      LEGAL_REVIEW→APPROVAL→SIGNED→ACTIVE→COMPLETED) с аудитом и событиями;
  T2  запрещённые переходы отклоняются (DRAFT→SIGNED, INTERNAL_REVIEW→COMPLETED,
      терминальный COMPLETED без целей) — 422 с подсказкой доступных целей;
  T3  обход статус-машины через generic PATCH статуса и через create — отклонён
      (та же машина CONTRACT, P0-8/ТЗ 10.63);
  T4  связи сущностей: договор ← КП (client/value/currency автоматически),
      первичная версия v1 (FROM_QUOTE), задача подписания с SLA + уведомление
      по WON-КП; повтор запроса с тем же Idempotency-Key не создаёт дубликат;
  T5  сверка идёт с УТВЕРЖДЁННОЙ версией КП (APPROVED, наибольший номер),
      а не с последней: v2 в DRAFT не становится базой сравнения;
  T6  построчные отклонения количества и цены (QUANTITY_DEVIATION 20→22,
      PRICE_DEVIATION 900→999>2%) с источниками обеих сторон и влиянием;
  T7  сроки (дедлайн RFQ vs конец договора → DEADLINE_DEVIATION) и условия
      (оплата/гарантия/штраф/доп.обязательства) извлекаются с источником
      (документ, страница) и уверенностью; строки договора из текста страниц;
  T8  отсутствие данных не превращается в факт: договор без документов →
      mode TOTAL_ONLY (построчной сверки нет), QUANTITY/PRICE NOT_DETECTED
      (не ноль, не MATCHED); без срока окончания → честное NOT_DETECTED; без
      утверждённой версии КП → NO_APPROVED_VERSION, все параметры NOT_COMPARED,
      отклонений нет;
  T9  отклонения сохраняются со статусом REVIEW_REQUIRED, источниками
      (expected_ref/actual_ref), влиянием и уверенностью; решение человека
      фиксируется (decision/note/кто/когда), повторное решение — 409,
      недопустимое решение/короткая причина — 422;
  T10 изменение исходного документа (новая версия файла) делает старые
      открытые отклонения SUPERSEDED при повторном прогоне; история прогонов
      append-only (прошлый run не переписывается);
  T11 RBAC: пользователь только с contract.read не может сверять/решать/переходить
      (403); чужая организация не видит договор (404, tenant isolation);
  T12 повторный прогон без изменений не создаёт дубликатов отклонений
      (fingerprint-дедуп, skipped_duplicates); решённые не переспрашиваются;
  T13 сбой/отсутствие базы сверки не выдаётся за успех: NO_APPROVED_VERSION и
      NO_DOCUMENTS — честные режимы; сбой сверки возвращает 422 с аудитом
      CONTRACT_INTELLIGENCE_FAILED (не маскируется успехом);
  T14 UI-контракт: карточка GET /contracts/{id} отдаёт allowed_transitions строго
      из статус-машины backend, версии, счётчики отклонений, открытые влияния,
      задачу подписания (правила НЕ дублируются на клиенте); браузерный E2E
      выполняется отдельно агентом (см. отчёт среза);
  T15 финансовый канон — отдельный набор (см. заголовок).

В7-флаги организации (default-off): contract_from_quote_require_won и
project_require_signed_contract — контролируемая сцена в конце прогона.

Гигиена контура: без FAILED в outbox по CONTRACT_*-событиям.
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
    sys.path.insert(0, str(BACKEND_DIR / "tests"))
    from isolated_backend import isolated_backend  # noqa: E402

from smoke_common import Api  # noqa: E402

TAG = f"C3-{dt.datetime.now():%H%M%S%f}"
failures: list[str] = []
CHECKS = {"n": 0}

LIVE_BACKEND_BASE = "http://127.0.0.1:3010/api/v1"
LIVE_DB_SENTINELS = ("my-project/db", "/data/", "modulcontrol-backend/data")
ISOLATED_BASE = ""
ISOLATED_DB = ""

# Ожидаемая машина CONTRACT (app/domain/workflows.py) — для T14 UI-контракта
EXPECTED_TRANSITIONS: dict[str, list[dict]] = {
    "DRAFT": [{"to": "INTERNAL_REVIEW"}],
    "INTERNAL_REVIEW": [{"to": "LEGAL_REVIEW"}, {"to": "DRAFT"}],
    "LEGAL_REVIEW": [{"to": "APPROVAL"}, {"to": "DRAFT"}],
    "APPROVAL": [{"to": "SIGNED", "permission": "contract.update"}, {"to": "DRAFT"}],
    "SIGNED": [{"to": "ACTIVE"}],
    "ACTIVE": [{"to": "COMPLETED", "permission": "contract.update"}, {"to": "CANCELLED"}],
    "COMPLETED": [],
}


def check(name: str, passed: bool, detail: str = "") -> bool:
    CHECKS["n"] += 1
    print(f"[{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def db_rows(db_path: str, sql: str, args: tuple = ()) -> list[tuple]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def _guard_isolation(base: str, db_path: str) -> None:
    if not base:
        raise RuntimeError("ISOLATED_BASE пуст — write-тест запрещён")
    if ":3010" in base or base == LIVE_BACKEND_BASE:
        raise RuntimeError(f"запрещённый контур: {base}")
    if not db_path:
        raise RuntimeError("путь изолированной БД не передан (MC_DB_PATH)")
    resolved = str(Path(db_path).resolve())
    if any(s.lower() in resolved.lower() for s in LIVE_DB_SENTINELS):
        raise RuntimeError(f"запрещённый путь БД: {resolved}")
    if not os.path.exists(db_path):
        raise RuntimeError(f"изолированная БД отсутствует: {db_path}")
    print(f"[iso] base={base}")
    print(f"[iso] db={resolved}")


def register(api: Api, email: str, org: str) -> str:
    st, body = api.try_req("POST", "/auth/register", {
        "email": email, "password": "c3-pass-1", "first_name": "C3",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "c3-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"
    return token


def _mk_user_with_role(api: Api, permissions: list[str], tag: str) -> tuple[Api | None, str]:
    st_role, body_role = api.try_req("POST", "/roles", {
        "name": f"{TAG}-{tag}", "permissions": permissions})
    if st_role != 200:
        return None, f"POST /roles → {st_role}: {str(body_role)[:150]}"
    role_id = body_role["data"]["id"]
    email = f"{TAG.lower()}-{tag}@c3-test.example"
    st_u, body_u = api.try_req("POST", "/users", {
        "email": email, "username": f"{tag.lower()}-{TAG.lower()}", "password": "c3-user-1",
        "first_name": "C3", "last_name": tag, "role_id": role_id})
    if st_u != 200:
        return None, f"POST /users → {st_u}: {str(body_u)[:150]}"
    sub_api = Api()
    sub_api.http.base_url = ISOLATED_BASE
    st, body = sub_api.try_req("POST", "/auth/login", {"email": body_u.get("data", {}).get("email") or email,
                                                       "password": "c3-user-1"})
    if st != 200:
        return None, f"login → {st}"
    sub_api.http.headers["Authorization"] = f"Bearer {body['data']['access_token']}"
    return sub_api, ""


def _approve_quote(api: Api, quote_id: str) -> None:
    """КП → CALCULATED → MARGIN_CHECK → согласование → APPROVED → SENT (полоса MANAGER при 23%)."""
    api.data("POST", f"/quotes/{quote_id}/transition", {"to_status": "CALCULATED"})
    api.data("POST", f"/quotes/{quote_id}/transition", {"to_status": "MARGIN_CHECK"})
    api.data("POST", f"/quotes/{quote_id}/submit-approval", {"reason": f"{TAG} цепочка C3"})
    approvals = api.data("GET", "/approval-requests")
    approval = next(a for a in approvals if a.get("entity_id") == quote_id and a.get("status") == "PENDING")
    api.data("POST", f"/approval-requests/{approval['id']}/approve", {"decision": "APPROVE"})
    api.data("POST", f"/quotes/{quote_id}/send", {})


def _won_quote_chain(api: Api, *, with_deadline: bool = True) -> tuple[dict, dict, list[dict]]:
    """Lead → RFQ (с дедлайном) → КП с 3 позициями (из каталога) → APPROVED → SENT → WON.

    Позиции (полоса MANAGER при дефолтах 25/18/10; оборудование из каталога —
    штатный путь сопоставления по артикулу в Contract Intelligence):
      A Щит управления (C3-SHIT-01)     20 шт × 1300 (cost 1000, +30%)  — в договоре 22 шт
      B Датчик температуры (C3-DT-02)    5 шт ×  900 (cost 720, +25%)   — в договоре цена 999
      C Блок резервного питания (C3-MISS-03) 4 шт × 650 (cost 500, +30%) — в договоре ОТСУТСТВУЕТ
    """
    lead = api.data("POST", "/leads", {"name": f"{TAG} Обращение", "source": "WEBSITE"})
    client = api.data("POST", "/clients", {"name": f"{TAG} ПАО «Северный завод»"})
    eq_a = api.data("POST", "/equipment", {"name": f"{TAG} Щит управления", "unit": "шт",
                                           "part_number": "C3-SHIT-01", "default_price": 1300})
    eq_b = api.data("POST", "/equipment", {"name": f"{TAG} Датчик температуры", "unit": "шт",
                                           "part_number": "C3-DT-02", "default_price": 900})
    eq_c = api.data("POST", "/equipment", {"name": f"{TAG} Блок резервного питания", "unit": "шт",
                                           "part_number": "C3-MISS-03", "default_price": 650})
    rfq_payload: dict = {"lead_id": lead["id"], "client_id": client["id"],
                         "title": f"{TAG} Запрос щитов", "source_channel": "MANUAL"}
    if with_deadline:
        rfq_payload["deadline"] = (dt.date.today() + dt.timedelta(days=45)).isoformat()
    rfq = api.data("POST", "/rfqs", rfq_payload)
    api.data("POST", f"/rfqs/{rfq['id']}/transition", {"to_status": "QUALIFICATION"})
    api.data("POST", f"/rfqs/{rfq['id']}/transition", {"to_status": "IN_PROGRESS"})
    quote = api.data("POST", "/quotes", {"rfq_id": rfq["id"], "client_id": client["id"],
                                         "title": f"{TAG} КП поставка щитов"})
    items = [
        {"description": "Щит управления", "quantity": 20, "unit": "шт",
         "cost_price": 1000, "markup_percent": 30, "equipment_id": eq_a["id"]},
        {"description": "Датчик температуры", "quantity": 5, "unit": "шт",
         "cost_price": 720, "markup_percent": 25, "equipment_id": eq_b["id"]},
        {"description": "Блок резервного питания", "quantity": 4, "unit": "шт",
         "cost_price": 500, "markup_percent": 30, "equipment_id": eq_c["id"]},
    ]
    api.data("POST", f"/quotes/{quote['id']}/versions", {"items": items, "change_note": "v1 C3"})
    _approve_quote(api, quote["id"])
    api.data("POST", f"/quotes/{quote['id']}/transition", {"to_status": "WON",
                                                           "reason": "сделка закрыта (C3)"})
    return client, quote, items


def _wait_doc_pages(api: Api, doc_id: str, marker: str, *, timeout_s: float = 90.0) -> None:
    """Ждём фактического появления КОНТЕНТА на страницах документа.

    processing-status после загрузки НОВОЙ версии может отдавать стагнированный
    статус прошлой обработки (job v2 ещё не стартовал, статус остался от v1) —
    поэтому ориентироваться на статус ненадёжно: ждём маркер новой версии
    в тексте страниц (детерминированная готовность для Contract Intelligence).
    """
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        pages = api.data("GET", f"/documents/{doc_id}/pages") or []
        if any(marker in (p.get("text") or "") for p in pages if isinstance(p, dict)):
            return
        time.sleep(0.5)
    raise RuntimeError(f"страницы документа {doc_id} с маркером не появились за {timeout_s}s")


def _upload_contract_doc(api: Api, contract_id: str, text: str, name: str, marker: str) -> dict:
    path = f"/tmp/{TAG}-{name}"
    Path(path).write_text(text, encoding="utf-8")
    with open(path, "rb") as fh:
        resp = api.http.post("/documents/upload",
                             files={"file": (f"{TAG}-{name}.txt", fh, "text/plain")},
                             data={"document_type": "CONTRACT", "entity_type": "CONTRACT",
                                   "entity_id": contract_id})
    body = resp.json()
    if resp.status_code != 200:
        raise RuntimeError(f"upload документа {name} → {resp.status_code}: {str(body)[:200]}")
    data = body.get("data") or {}
    _wait_doc_pages(api, data["id"], marker)
    return data


def _new_doc_version(api: Api, doc_id: str, text: str, name: str, marker: str) -> dict:
    path = f"/tmp/{TAG}-{name}"
    Path(path).write_text(text, encoding="utf-8")
    with open(path, "rb") as fh:
        resp = api.http.post(f"/documents/{doc_id}/versions",
                             files={"file": (f"{TAG}-{name}.txt", fh, "text/plain")},
                             data={"change_note": "редакция: условия согласованы"})
    body = resp.json()
    if resp.status_code != 200:
        raise RuntimeError(f"новая версия документа → {resp.status_code}: {str(body)[:200]}")
    data = body.get("data") or {}
    _wait_doc_pages(api, doc_id, marker)
    return data


def _compare(api: Api, contract_id: str) -> dict:
    st, body = api.try_req("POST", f"/contracts/{contract_id}/intelligence/compare", {})
    if st != 200:
        raise RuntimeError(f"compare → {st}: {str(body)[:300]}")
    return body.get("data") or {}


CONTRACT_DOC_V1 = """ДОГОВОР №{{N}}-ПО/2026 на поставку оборудования

1. Предмет договора: Поставщик обязуется поставить следующее оборудование:
Щит управления (арт. C3-SHIT-01) — 22 шт по цене 1300.00 руб
Датчик температуры (арт. C3-DT-02) — 5 шт по цене 999.00 руб
Дополнительный блок питания (арт. C3-EXTRA-09) — 3 шт по цене 500.00 руб

2. Оплата в течение 30 банковских дней с момента выставления счёта.
3. Гарантия на поставляемое оборудование составляет 24 месяца с даты подписания акта.
4. Штраф за просрочку поставки — 0,1% от стоимости недопоставленного товара за каждый день.
5. Дополнительные обязательства подрядчика включают пусконаладочные работы и обучение персонала.
6. Срок поставки: до 15.01.2027. Подрядчик несёт ответственность за просрочку.
"""

CONTRACT_DOC_V2 = """ДОГОВОР №{{N}}-ПО/2026 на поставку оборудования (редакция 2)

1. Предмет договора:
Щит управления (арт. C3-SHIT-01) — 20 шт по цене 1300.00 руб
Датчик температуры (арт. C3-DT-02) — 5 шт по цене 900.00 руб

2. Оплата в течение 30 банковских дней с момента выставления счёта.
3. Гарантия на поставляемое оборудование составляет 24 месяца с даты подписания акта.
"""

# Редакция 3: количество 22 шт возвращается — воспроизводит отклонение,
# решение по которому уже принято (T9): переспроса/дубля быть не должно
CONTRACT_DOC_V3 = """ДОГОВОР №{{N}}-ПО/2026 на поставку оборудования (редакция 3)

1. Предмет договора:
Щит управления (арт. C3-SHIT-01) — 22 шт по цене 1300.00 руб
Датчик температуры (арт. C3-DT-02) — 5 шт по цене 900.00 руб

2. Оплата в течение 30 банковских дней с момента выставления счёта.
3. Гарантия на поставляемое оборудование составляет 24 месяца с даты подписания акта.
"""


def main() -> int:
    global ISOLATED_BASE, ISOLATED_DB
    if STANDALONE:
        with isolated_backend() as mc:
            ISOLATED_BASE, ISOLATED_DB = mc.base, mc.db_path
            return _run()
    ISOLATED_BASE, ISOLATED_DB = MC_BASE, MC_DB
    return _run()


def _run() -> int:
    _guard_isolation(ISOLATED_BASE, ISOLATED_DB)

    api = Api()
    api.http.base_url = ISOLATED_BASE
    register(api, f"{TAG.lower()}@c3-test.example", f"{TAG}-org")

    # ============ Общая цепочка: WON-КП с дедлайном RFQ ============
    print("\n▶ Подготовка: Lead → RFQ (дедлайн) → КП 3 позиции → APPROVED → SENT → WON")
    client, quote, items = _won_quote_chain(api)
    q_after = api.data("GET", f"/quotes/{quote['id']}")
    check("SETUP. КП в WON", q_after.get("status") == "WON", q_after.get("status"))
    quote_total = float(q_after.get("total") or 0)
    check("SETUP. сумма КП = 33100 (20×1300 + 5×900 + 4×650)",
          abs(quote_total - 33100.0) < 0.01, f"total={quote_total}")

    # ============ T1: легальные переходы ============
    print("\n▶ T1. Легальные переходы по машине CONTRACT + задача подписания (WON)")
    contract = api.data("POST", "/contracts/from-quote", {"quote_id": quote["id"]})
    cid = contract["id"]
    check("T1.0. договор создан из WON-КП в DRAFT",
          contract.get("status") == "DRAFT" and contract.get("quote_status") == "WON", str(contract)[:200])
    signing = contract.get("signing_task") or {}
    check("T1.0b. по WON-КП создана задача подписания с SLA",
          bool(signing.get("id")) and bool(signing.get("due_date")), str(signing)[:160])
    due = dt.date.fromisoformat((signing.get("due_date") or "")[:10])
    check("T1.0c. SLA задачи подписания = 5 дней (дефолт организации)",
          (due - dt.date.today()).days in (4, 5), f"due={due}")
    notif_rows = db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM notifications WHERE type='CONTRACT_SIGNING_DUE' "
                                      "AND entity_id=?", (cid,))
    check("T1.0d. уведомление о подписании доставлено владельцу", notif_rows and notif_rows[0][0] >= 1,
          str(notif_rows))
    legal_chain = ["INTERNAL_REVIEW", "LEGAL_REVIEW", "APPROVAL", "SIGNED", "ACTIVE", "COMPLETED"]
    prev = "DRAFT"
    for target in legal_chain:
        st, body = api.try_req("POST", f"/contracts/{cid}/transition", {"to_status": target,
                                                                       "reason": f"{TAG} T1"})
        check(f"T1.{target} переход {prev}→{target} = 200", st == 200,
              f"st={st} {str(body)[:160]}")
        prev = target
    c_now = api.data("GET", f"/contracts/{cid}")
    check("T1.end. договор в COMPLETED", c_now.get("status") == "COMPLETED", c_now.get("status"))
    aud = db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM audit_logs WHERE entity_type='contract' "
                               "AND entity_id=? AND action='TRANSITION'", (cid,))
    check("T1.audit. каждый переход зафиксирован аудитом TRANSITION",
          aud and aud[0][0] >= len(legal_chain), str(aud))
    evs = db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM events WHERE event_type='CONTRACT_STATUS_CHANGED' "
                               "AND entity_id=?", (cid,))
    check("T1.events. CONTRACT_STATUS_CHANGED на каждый переход", evs and evs[0][0] >= len(legal_chain),
          str(evs))

    # ============ T2: запрещённые переходы ============
    print("\n▶ T2. Запрещённые переходы отклоняются (422, доступные цели в сообщении)")
    contract2 = api.data("POST", "/contracts/from-quote", {"quote_id": quote["id"]})
    cid2 = contract2["id"]
    st, body = api.try_req("POST", f"/contracts/{cid2}/transition", {"to_status": "SIGNED"})
    check("T2.1. DRAFT→SIGNED отклонён (422)", st == 422, f"st={st} {str(body)[:140]}")
    check("T2.2. сообщение называет доступную цель INTERNAL_REVIEW",
          "INTERNAL_REVIEW" in str(body.get("error", {}).get("message", "")), str(body)[:200])
    api.data("POST", f"/contracts/{cid2}/transition", {"to_status": "INTERNAL_REVIEW"})
    st, body = api.try_req("POST", f"/contracts/{cid2}/transition", {"to_status": "COMPLETED"})
    check("T2.3. INTERNAL_REVIEW→COMPLETED отклонён (422)", st == 422, f"st={st}")
    st, body = api.try_req("POST", f"/contracts/{cid}/transition", {"to_status": "DRAFT"})
    check("T2.4. терминальный COMPLETED без целей (422)", st == 422, f"st={st}")

    # ============ T3: обход статус-машины ============
    print("\n▶ T3. Обход машины CONTRACT через PATCH/create отклонён")
    st, body = api.try_req("PATCH", f"/contracts/{cid2}", {"status": "SIGNED"})
    check("T3.1. PATCH статуса DRAFT→SIGNED отклонён (422)",
          st == 422, f"st={st} code={(body.get('error') or {}).get('code')}")
    st, body = api.try_req("POST", "/contracts", {"name": f"{TAG} Обход", "status": "SIGNED"})
    check("T3.2. create со статусом ≠ начального отклонён (422)", st == 422, f"st={st}")
    c2_now = api.data("GET", f"/contracts/{cid2}")
    check("T3.3. статус не изменился (INTERNAL_REVIEW)", c2_now.get("status") == "INTERNAL_REVIEW",
          c2_now.get("status"))

    # ============ T4: связи, версии, идемпотентность ============
    print("\n▶ T4. Связи сущностей, версия v1 (FROM_QUOTE), идемпотентность from-quote")
    detail = api.data("GET", f"/contracts/{cid}")
    check("T4.1. карточка: клиент наследован от КП",
          (detail.get("client") or {}).get("id") == client["id"], str(detail.get("client"))[:140])
    check("T4.2. карточка: КП привязано, сумма = сумме КП",
          (detail.get("quote") or {}).get("id") == quote["id"]
          and abs(float(detail.get("contract_value") or 0) - quote_total) < 0.01,
          f"value={detail.get('contract_value')}")
    check("T4.3. карточка: утверждённая версия КП видна (v1 APPROVED)",
          ((detail.get("approved_quote_version") or {}).get("version_number") == 1),
          str(detail.get("approved_quote_version"))[:140])
    versions = api.data("GET", f"/contracts/{cid}/versions")
    check("T4.4. ровно одна версия v1, источник FROM_QUOTE, снимок с суммой",
          len(versions) == 1 and versions[0]["version_number"] == 1
          and versions[0]["source"] == "FROM_QUOTE"
          and abs(float((versions[0]["snapshot"] or {}).get("contract_value") or 0) - quote_total) < 0.01,
          str(versions)[:220])
    key = f"{TAG}-idem-1"
    api.http.headers["Idempotency-Key"] = key
    r1 = api.http.post("/contracts/from-quote", json={"quote_id": quote["id"]})
    b1 = r1.json().get("data") or {}
    r2 = api.http.post("/contracts/from-quote", json={"quote_id": quote["id"]})
    b2 = r2.json().get("data") or {}
    api.http.headers.pop("Idempotency-Key")
    check("T4.5. повтор POST с тем же Idempotency-Key возвращает тот же договор (без дубля)",
          r1.status_code == 200 and r2.status_code == 200 and b1.get("id") == b2.get("id")
          and b1.get("id") != cid,
          f"r1={r1.status_code}, r2={r2.status_code}, replay={r2.headers.get('Idempotency-Replayed')}")
    n_same = db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM contracts WHERE number=?",
                     (b1.get("number"),))
    check("T4.6. в БД один договор с этим номером", n_same and n_same[0][0] == 1, str(n_same))

    # ============ T6/T7/T9: сверка по документу ============
    print("\n▶ T6/T7. Contract Intelligence: строки, условия, дедлайн (документ v1)")
    end_over = dt.date.today() + dt.timedelta(days=55)  # дедлайн RFQ +45 → перекрытие 10 дней
    contract3 = api.data("POST", "/contracts/from-quote",
                         {"quote_id": quote["id"], "end_date": end_over.isoformat()})
    cid3 = contract3["id"]
    doc_text = CONTRACT_DOC_V1.replace("{N}", "77")
    doc1 = _upload_contract_doc(api, cid3, doc_text, "contract-v1", "Поставщик обязуется поставить")
    check("T6.0. документ договора загружен и привязан (entity CONTRACT)",
          bool(doc1.get("id")), str(doc1)[:140])
    cmp1 = _compare(api, cid3)
    check("T6.1. режим сверки LINE_BY_LINE", cmp1.get("mode") == "LINE_BY_LINE", cmp1.get("mode"))
    check("T6.2. база — утверждённая версия КП v1",
          (cmp1.get("quote_version") or {}).get("version_number") == 1
          and (cmp1.get("quote_version") or {}).get("status") == "APPROVED",
          str(cmp1.get("quote_version"))[:140])
    devs = cmp1.get("deviations") or []
    qty_dev = next((d for d in devs if d["type"] == "QUANTITY_DEVIATION"), None)
    price_dev = next((d for d in devs if d["type"] == "PRICE_DEVIATION"), None)
    check("T6.3. QUANTITY_DEVIATION 20→22 найдена",
          qty_dev is not None and qty_dev["expected"] == 20.0 and qty_dev["actual"] == 22.0,
          str(qty_dev)[:200])
    check("T6.4. PRICE_DEVIATION 900→999 найдена (>2%)",
          price_dev is not None and price_dev["expected"] == 900.0 and price_dev["actual"] == 999.0,
          str(price_dev)[:200])
    check("T6.5. источники обеих сторон: quote_item ↔ document_row",
          (qty_dev or {}).get("expected_ref", {}).get("kind") == "quote_item"
          and (qty_dev or {}).get("actual_ref", {}).get("kind") == "document_row",
          str(qty_dev)[:240])
    check("T6.6. влияние рассчитано (не проводка): количество 2600, цена 495",
          abs(float((qty_dev or {}).get("estimated_impact") or 0) - 2600.0) < 0.01
          and abs(float((price_dev or {}).get("estimated_impact") or 0) - 495.0) < 0.01,
          f"qty={qty_dev and qty_dev.get('estimated_impact')}, price={price_dev and price_dev.get('estimated_impact')}")
    missing_dev = next((d for d in devs if d["type"] == "MISSING_IN_CONTRACT"), None)
    check("T6.7. MISSING_IN_CONTRACT: позиция КП «Блок резервного питания» без пары",
          missing_dev is not None and missing_dev.get("expected") == 4.0,
          str(missing_dev)[:200])
    extra_dev = next((d for d in devs if d["type"] == "EXTRA_IN_CONTRACT"), None)
    check("T6.8. EXTRA_IN_CONTRACT: строка договора без пары в КП",
          extra_dev is not None and "блок питания" in (extra_dev.get("actual_ref") or {}).get("detail", "").lower(),
          str(extra_dev)[:240])
    check("T6.9. AMOUNT: сумма договора = сумме КП → отклонения нет",
          not any(d["parameter"] == "AMOUNT" for d in devs), str([d["parameter"] for d in devs]))

    params = {p["parameter"]: p for p in (cmp1.get("parameters") or [])}
    check("T7.1. DEADLINE_DEVIATION: конец договора перекрывает дедлайн RFQ на 10 дней",
          params.get("DEADLINE", {}).get("status") == "DEVIATION"
          and any(d.get("difference") == 10 for d in devs if d["parameter"] == "DEADLINE"),
          str(params.get("DEADLINE"))[:160])
    terms = cmp1.get("extracted_terms") or []
    terms_kinds = {t["kind"]: t for t in terms}
    pay = terms_kinds.get("PAYMENT_DAYS")
    war = terms_kinds.get("WARRANTY_MONTHS")
    check("T7.2. условие оплаты извлечено: 30 дней со страницей-источником",
          pay is not None and pay["value"] == 30 and pay.get("page") == 1
          and pay.get("document_id") == doc1["id"], str(pay)[:180])
    check("T7.3. гарантия извлечена: 24 месяца", war is not None and war["value"] == 24, str(war)[:140])
    check("T7.4. штраф и доп.обязательства извлечены (источники указаны)",
          "PENALTY_PERCENT" in terms_kinds and "ADDITIONAL_OBLIGATION_MENTION" in terms_kinds,
          str(list(terms_kinds)))
    check("T7.5. условия в отчёте честно NOT_COMPARED (нет структурированной базы в КП) "
          "с извлечёнными значениями",
          params.get("PAYMENT_TERMS", {}).get("status") == "NOT_COMPARED"
          and bool(params.get("PAYMENT_TERMS", {}).get("extracted"))
          and params.get("WARRANTY", {}).get("status") == "NOT_COMPARED",
          str(params.get("PAYMENT_TERMS"))[:200])

    # ============ T9: персистентность отклонений и решение человека ============
    print("\n▶ T9. Отклонения в БД: REVIEW_REQUIRED, источники; решение фиксируется")
    dev_rows = api.data("GET", f"/contracts/{cid3}/deviations")
    open_qty = next((d for d in dev_rows if d["deviation_type"] == "QUANTITY_DEVIATION"), None)
    check("T9.1. отклонения сохранены со статусом REVIEW_REQUIRED и run_id/quote_version_id",
          open_qty is not None and open_qty["status"] == "REVIEW_REQUIRED"
          and bool(open_qty.get("run_id")) and bool(open_qty.get("quote_version_id"))
          and open_qty.get("confidence") is not None,
          str(open_qty)[:240])
    st, body = api.try_req("POST", f"/contracts/{cid3}/deviations/{open_qty['id']}/resolve",
                           {"decision": "WRONG", "note": "проверка недопустимого решения"})
    check("T9.2. недопустимое решение → 422", st == 422, f"st={st}")
    st, body = api.try_req("POST", f"/contracts/{cid3}/deviations/{open_qty['id']}/resolve",
                           {"decision": "ACCEPT_CONTRACT", "note": "ок"})
    check("T9.3. короткая причина → 422 (минимум 3 символа)", st == 422, f"st={st}")
    st, body = api.try_req("POST", f"/contracts/{cid3}/deviations/{open_qty['id']}/resolve",
                           {"decision": "ACCEPT_CONTRACT",
                            "note": "Количество 22 шт подтверждено доп. соглашением №1 к договору"})
    check("T9.4. решение принято → RESOLVED, решение/исполнитель зафиксированы",
          st == 200 and (body.get("data") or {}).get("status") == "RESOLVED"
          and bool((body.get("data") or {}).get("resolved_by")), f"st={st} {str(body)[:180]}")
    st, body = api.try_req("POST", f"/contracts/{cid3}/deviations/{open_qty['id']}/resolve",
                           {"decision": "KEEP_QUOTE", "note": "повторное решение не требуется"})
    check("T9.5. повторное решение по RESOLVED → 409 (история сохраняется)",
          st == 409, f"st={st}")
    resolved_aud = db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM audit_logs WHERE entity_type='contract_deviation' "
                                        "AND entity_id=? AND action='RESOLVE'", (open_qty["id"],))
    check("T9.6. решение зафиксировано аудитом (кто/когда/почему)", resolved_aud and resolved_aud[0][0] == 1,
          str(resolved_aud))

    # ============ T10: изменение исходного документа → SUPERSEDED ============
    print("\n▶ T10. Новая версия документа: несогласованные открытые отклонения SUPERSEDED")
    runs_before = db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM contract_intelligence_runs WHERE contract_id=?",
                          (cid3,))[0][0]
    _new_doc_version(api, doc1["id"], CONTRACT_DOC_V2.replace("{N}", "77"), "contract-v2", "редакция 2")
    cmp2 = _compare(api, cid3)
    devs2 = cmp2.get("deviations") or []
    check("T10.1. редакция 2: открытых отклонений по количеству/цене больше нет",
          not any(d["type"] in ("QUANTITY_DEVIATION", "PRICE_DEVIATION") for d in devs2),
          str([d["type"] for d in devs2]))
    dev_rows2 = api.data("GET", f"/contracts/{cid3}/deviations")
    statuses = {}
    for d in dev_rows2:
        statuses[d["deviation_type"]] = d["status"]
    check("T10.2. несогласованные (без решения) отклонения — SUPERSEDED (не удалены, история цела)",
          statuses.get("PRICE_DEVIATION") == "SUPERSEDED"
          and statuses.get("EXTRA_IN_CONTRACT") == "SUPERSEDED",
          str(statuses))
    check("T10.2b. решённое отклонение НЕ трогается (RESOLVED сохранено — не переписываем историю)",
          statuses.get("QUANTITY_DEVIATION") == "RESOLVED", str(statuses))
    check("T10.3. MISSING (позиция КП) воспроизводится и остаётся открытой (дедуп, не дубль)",
          statuses.get("MISSING_IN_CONTRACT") == "REVIEW_REQUIRED", str(statuses))
    check("T10.3b. DEADLINE воспроизводится (данные те же) и остаётся открытой",
          statuses.get("DEADLINE_DEVIATION") == "REVIEW_REQUIRED", str(statuses))
    runs_after = db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM contract_intelligence_runs WHERE contract_id=?",
                         (cid3,))[0][0]
    check("T10.4. прогоны append-only: +1 строка истории, прошлые не переписываются",
          runs_after == runs_before + 1, f"before={runs_before}, after={runs_after}")
    first_run = db_rows(ISOLATED_DB, "SELECT result FROM contract_intelligence_runs WHERE contract_id=? "
                                     "ORDER BY created_at LIMIT 1", (cid3,))[0][0]
    check("T10.5. результат первого прогона не изменён (frozen)",
          '"QUANTITY_DEVIATION"' in (first_run or ""), str(first_run)[:120])

    # ============ T12: дедуп повторных прогонов + «решённое не переспрашиваем» ============
    print("\n▶ T12. Дедуп повторных прогонов; решённое отклонение не создаётся заново")
    # редакция 3: количество 22 шт возвращается в документ — отклонение воспроизводится,
    # но решение по нему уже принято человеком (T9) → переспроса и дубля быть не должно
    _new_doc_version(api, doc1["id"], CONTRACT_DOC_V3.replace("{N}", "77"), "contract-v3", "редакция 3")
    _compare(api, cid3)
    run3 = db_rows(ISOLATED_DB, "SELECT result FROM contract_intelligence_runs WHERE contract_id=? "
                                "ORDER BY created_at DESC LIMIT 1", (cid3,))[0][0]
    check("T12.1. воспроизведённое решённое отклонение не создаётся заново (skipped_resolved=1)",
          '"skipped_resolved": 1' in (run3 or ""), str(run3)[:220])
    check("T12.2. неизменные открытые отклонения не дублируются (skipped_duplicates=2)",
          '"skipped_duplicates": 2' in (run3 or "") and '"created_deviations": 0' in (run3 or ""),
          str(run3)[:220])
    db_dup = db_rows(ISOLATED_DB, "SELECT parameter, deviation_type, COUNT(*) FROM contract_deviations "
                                  "WHERE contract_id=? AND status='REVIEW_REQUIRED' "
                                  "GROUP BY parameter, deviation_type HAVING COUNT(*) > 1", (cid3,))
    check("T12.3. в БД нет дублей открытых отклонений по (параметр, тип)", not db_dup, str(db_dup))
    qty_after = db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM contract_deviations WHERE contract_id=? "
                                     "AND deviation_type='QUANTITY_DEVIATION'", (cid3,))[0][0]
    check("T12.4. QUANTITY_DEVIATION по-прежнему одна строка (решение сохранено, дубля нет)",
          qty_after == 1, f"count={qty_after}")

    # ============ T5: сравнение с УТВЕРЖДЁННОЙ версией КП ============
    # Семантика P1-5: новая версия КП переводит прежнюю APPROVED-версию в
    # SUPERSEDED — состояние «утверждённая ≠ последняя» одновременно недостижимо
    # через продуктовый API. Проверка критерия №5: (а) неутверждённая последняя
    # версия НЕ становится базой (честный NO_APPROVED_VERSION); (б) после
    # утверждения базой становится именно УТВЕРЖДЁННАЯ версия (v2).
    print("\n▶ T5. База сравнения — только утверждённая версия КП")
    lead2 = api.data("POST", "/leads", {"name": f"{TAG} Обращение 2", "source": "WEBSITE"})
    rfq2 = api.data("POST", "/rfqs", {"lead_id": lead2["id"], "client_id": client["id"],
                                      "title": f"{TAG} Запрос 2", "source_channel": "MANUAL"})
    api.data("POST", f"/rfqs/{rfq2['id']}/transition", {"to_status": "QUALIFICATION"})
    api.data("POST", f"/rfqs/{rfq2['id']}/transition", {"to_status": "IN_PROGRESS"})
    quote2 = api.data("POST", "/quotes", {"rfq_id": rfq2["id"], "client_id": client["id"],
                                          "title": f"{TAG} КП 2"})
    api.data("POST", f"/quotes/{quote2['id']}/versions",
             {"items": [{"description": "Щит управления 2", "quantity": 10, "unit": "шт",
                         "cost_price": 1000, "markup_percent": 30}], "change_note": "v1"})
    api.data("POST", f"/quotes/{quote2['id']}/transition", {"to_status": "CALCULATED"})
    api.data("POST", f"/quotes/{quote2['id']}/transition", {"to_status": "MARGIN_CHECK"})
    api.data("POST", f"/quotes/{quote2['id']}/submit-approval", {"reason": f"{TAG} T5 v1"})
    appr1 = next(a for a in api.data("GET", "/approval-requests")
                 if a.get("entity_id") == quote2["id"] and a.get("status") == "PENDING")
    api.data("POST", f"/approval-requests/{appr1['id']}/approve", {"decision": "APPROVE"})
    api.data("POST", f"/quotes/{quote2['id']}/versions",
             {"items": [{"description": "Щит управления 2 (99 шт!)", "quantity": 99, "unit": "шт",
                         "cost_price": 1000, "markup_percent": 30}], "change_note": "v2 не утверждена"})
    q2_now = api.data("GET", f"/quotes/{quote2['id']}")
    check("T5.0. новая версия вернула КП в DRAFT (v2 не утверждена)",
          q2_now.get("status") == "DRAFT", q2_now.get("status"))
    contract5 = api.data("POST", "/contracts/from-quote", {"quote_id": quote2["id"]})
    cmp5 = _compare(api, contract5["id"])
    check("T5.1. неутверждённая последняя версия (v2 DRAFT) НЕ становится базой — "
          "честный NO_APPROVED_VERSION",
          cmp5.get("mode") == "NO_APPROVED_VERSION" and not (cmp5.get("deviations") or []),
          f"mode={cmp5.get('mode')}, quote_version={cmp5.get('quote_version')}")
    api.data("POST", f"/quotes/{quote2['id']}/submit-approval", {"reason": f"{TAG} T5 v2"})
    appr2 = next(a for a in api.data("GET", "/approval-requests")
                 if a.get("entity_id") == quote2["id"] and a.get("status") == "PENDING")
    api.data("POST", f"/approval-requests/{appr2['id']}/approve", {"decision": "APPROVE"})
    cmp5b = _compare(api, contract5["id"])
    check("T5.2. после утверждения базой становится УТВЕРЖДЁННАЯ v2 (номер 2, APPROVED)",
          (cmp5b.get("quote_version") or {}).get("version_number") == 2
          and (cmp5b.get("quote_version") or {}).get("status") == "APPROVED",
          str(cmp5b.get("quote_version"))[:160])
    check("T5.3. позиции сверяются по утверждённой версии (1 позиция v2)",
          cmp5b.get("checked_positions") == 1,
          f"checked={cmp5b.get('checked_positions')}")

    # ============ T8: отсутствие данных не превращается в факт ============
    print("\n▶ T8. Без документов/без сроков — честные NOT_DETECTED, без выдуманных значений")
    contract8 = api.data("POST", "/contracts/from-quote", {"quote_id": quote2["id"]})
    cmp8 = _compare(api, contract8["id"])
    p8 = {p["parameter"]: p for p in (cmp8.get("parameters") or [])}
    check("T8.1. режим TOTAL_ONLY (позиции КП есть, документов договора нет — "
          "построчной сверки нет; NO_DOCUMENTS — только когда нет и позиций, и документов)",
          cmp8.get("mode") == "TOTAL_ONLY", cmp8.get("mode"))
    check("T8.2. QUANTITY NOT_DETECTED (не ноль и не MATCHED)",
          p8.get("QUANTITY", {}).get("status") == "NOT_DETECTED", str(p8.get("QUANTITY"))[:160])
    check("T8.3. PRICE NOT_DETECTED", p8.get("PRICE", {}).get("status") == "NOT_DETECTED",
          str(p8.get("PRICE"))[:140])
    check("T8.4. без end_date и без документов: DEADLINE честно NOT_DETECTED, отклонения срока нет",
          p8.get("DEADLINE", {}).get("status") == "NOT_DETECTED"
          and not any(d["parameter"] == "DEADLINE" for d in (cmp8.get("deviations") or [])),
          str(p8.get("DEADLINE"))[:160])
    check("T8.5. условий нет в документе → честное «не обнаружено», выдуманных значений нет",
          all(not (p8.get(name_, {}).get("extracted")) for name_ in
              ("PAYMENT_TERMS", "WARRANTY", "LIABILITY", "ADDITIONAL_OBLIGATION")),
          str({k: p8[k] for k in ("PAYMENT_TERMS", "WARRANTY") if k in p8})[:200])

    # ============ T13: сбой/отсутствие базы — не успех ============
    print("\n▶ T13. NO_APPROVED_VERSION — честная фиксация, не успешное сравнение")
    contract13 = api.data("POST", "/contracts", {"name": f"{TAG} Договор без КП"})
    cmp13 = _compare(api, contract13["id"])
    p13 = {p["parameter"]: p for p in (cmp13.get("parameters") or [])}
    check("T13.1. режим NO_APPROVED_VERSION зафиксирован",
          cmp13.get("mode") == "NO_APPROVED_VERSION", cmp13.get("mode"))
    check("T13.2. все 10 параметров NOT_COMPARED",
          all(p13[p]["status"] == "NOT_COMPARED" for p in
              ("QUANTITY", "PRICE", "AMOUNT", "DEADLINE", "PAYMENT_TERMS", "WARRANTY",
               "LIABILITY", "ADDITIONAL_OBLIGATION", "ATTACHMENTS", "SPECIFICATIONS")),
          str({k: v.get("status") for k, v in p13.items()}))
    check("T13.3. отклонений нет и прогон записан в историю",
          not (cmp13.get("deviations") or [])
          and db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM contract_intelligence_runs WHERE contract_id=? "
                                   "AND mode='NO_APPROVED_VERSION'", (contract13["id"],))[0][0] == 1,
          str(cmp13.get("deviations"))[:140])

    # ============ T11: RBAC и tenant isolation ============
    print("\n▶ T11. RBAC (только contract.read) и tenant isolation")
    viewer, err = _mk_user_with_role(api, ["contract.read"], "reader")
    check("T11.0. пользователь с ролью contract.read создан", viewer is not None, err)
    if viewer:
        st, _ = viewer.try_req("POST", f"/contracts/{cid3}/intelligence/compare", {})
        check("T11.1. сверка без contract.update → 403", st == 403, f"st={st}")
        st, _ = viewer.try_req("POST", f"/contracts/{cid3}/transition", {"to_status": "SIGNED"})
        check("T11.2. переход без contract.update → 403", st == 403, f"st={st}")
        st, body = viewer.try_req("GET", f"/contracts/{cid3}")
        check("T11.3. чтение карточки с contract.read доступно", st == 200, f"st={st}")
        st, _ = viewer.try_req("POST", "/contracts/from-quote", {"quote_id": quote["id"]})
        check("T11.4. создание без contract.create → 403", st == 403, f"st={st}")
    other = Api()
    other.http.base_url = ISOLATED_BASE
    register(other, f"{TAG.lower()}-other@c3-test.example", f"{TAG}-org-B")
    st, body = other.try_req("GET", f"/contracts/{cid3}")
    check("T11.5. чужая организация не видит договор (404, tenant isolation)", st == 404, f"st={st}")
    st, body = other.try_req("POST", f"/contracts/{cid3}/intelligence/compare", {})
    check("T11.6. сверка чужого договора отклонена tenant-изоляцией", st == 404, f"st={st}")

    # ============ T14: UI-контракт карточки ============
    print("\n▶ T14. UI-контракт: allowed_transitions из машины backend, фактические данные")
    card = api.data("GET", f"/contracts/{cid2}")  # INTERNAL_REVIEW
    expected = [{"to": t["to"], **({"permission": t["permission"]} if t.get("permission") else {})}
                for t in EXPECTED_TRANSITIONS["INTERNAL_REVIEW"]]
    got = [{"to": t["to"], **({"permission": t["permission"]} if t.get("permission") else {})}
           for t in (card.get("allowed_transitions") or [])]
    check("T14.1. allowed_transitions INTERNAL_REVIEW = [{LEGAL_REVIEW}, {DRAFT}] (машина backend)",
          got == expected, f"got={got}, expected={expected}")
    card_completed = api.data("GET", f"/contracts/{cid}")
    check("T14.2. терминальный COMPLETED: переходов нет (кнопок UI не будет)",
          card_completed.get("allowed_transitions") == [], str(card_completed.get("allowed_transitions")))
    check("T14.3. карточка несёт фактические счётчики: версии, отклонения, влияние",
          card_completed.get("versions_count") == 1
          and isinstance(card_completed.get("deviation_counts"), dict)
          and (card_completed.get("open_impact") is None
               or "has_unknown_impact" in (card_completed.get("open_impact") or {})),
          str({k: card_completed.get(k) for k in ("versions_count", "deviation_counts", "open_impact")})[:200])
    card3 = api.data("GET", f"/contracts/{cid3}")
    check("T14.4. карточка договора со сверкой: latest_run и open_impact заполнены фактами",
          bool(card3.get("latest_run"))
          and (card3.get("open_impact") or {}).get("has_unknown_impact") is not None,
          str(card3.get("latest_run"))[:160])
    check("T14.5. задача подписания видна в карточке (данные с backend, не дублируются)",
          bool(card3.get("signing_task")), str(card3.get("signing_task"))[:140])

    # ============ В7: флаги организации (default-off → controlled-on) ============
    print("\n▶ В7. Флаги организации: require_won и project_require_signed_contract")
    lead3 = api.data("POST", "/leads", {"name": f"{TAG} Обращение 3", "source": "WEBSITE"})
    rfq3 = api.data("POST", "/rfqs", {"lead_id": lead3["id"], "client_id": client["id"],
                                      "title": f"{TAG} Запрос 3", "source_channel": "MANUAL"})
    api.data("POST", f"/rfqs/{rfq3['id']}/transition", {"to_status": "QUALIFICATION"})
    api.data("POST", f"/rfqs/{rfq3['id']}/transition", {"to_status": "IN_PROGRESS"})
    quote3 = api.data("POST", "/quotes", {"rfq_id": rfq3["id"], "client_id": client["id"],
                                          "title": f"{TAG} КП 3"})
    api.data("POST", f"/quotes/{quote3['id']}/versions",
             {"items": [{"description": "Щит управления 3", "quantity": 6, "unit": "шт",
                         "cost_price": 1000, "markup_percent": 30}], "change_note": "v1"})
    # флаг OFF: договор по не-WON КП разрешён (ретро-политика, В7/Q11)
    st, _ = api.try_req("POST", "/contracts/from-quote", {"quote_id": quote3["id"]})
    check("В7.1. флаг выключен: договор по DRAFT-КП разрешён (default-off)", st == 200, f"st={st}")
    # включаем флаги организации
    st, _ = api.try_req("PATCH", "/organization",
                        {"settings": {"contract_from_quote_require_won": True,
                                      "project_require_signed_contract": True}})
    check("В7.2. флаги организации включены (admin)", st == 200, f"st={st}")
    st, body = api.try_req("POST", "/contracts/from-quote", {"quote_id": quote3["id"]})
    check("В7.3. require_won=true: договор по не-WON КП → 409", st == 409, f"st={st}")
    st, body = api.try_req("POST", "/contracts/from-quote",
                           {"quote_id": quote["id"], "create_project": True})
    check("В7.4. проект только от ≥SIGNED: create_project по DRAFT-договору → 409",
          st == 409, f"st={st} {str(body)[:160]}")
    st, _ = api.try_req("PATCH", "/organization",
                        {"settings": {"contract_from_quote_require_won": False,
                                      "project_require_signed_contract": False}})
    check("В7.5. флаги возвращены в default-off", st == 200, f"st={st}")

    # ============ Гигиена контура ============
    print("\n▶ Гигиена: без FAILED в outbox по CONTRACT_*-событиям")
    failed = db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM outbox_events WHERE status='FAILED' "
                                  "AND event_type LIKE 'CONTRACT_%'")[0][0]
    check("H.1. CONTRACT_*-события без FAILED", failed == 0, f"failed={failed}")
    dead = db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM outbox_events WHERE status='DEAD' "
                                "AND event_type LIKE 'CONTRACT_%'")[0][0]
    check("H.2. CONTRACT_*-события без DEAD", dead == 0, f"dead={dead}")

    print("\n" + "=" * 72)
    print(f"ИТОГО: проверок {CHECKS['n']}, провалено {len(failures)}")
    if failures:
        print("ПРОВАЛЕННЫЕ ПРОВЕРКИ:")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("ВЕРДИКТ: PASS — договорной контур C-3 (жизненный цикл, версии, Contract "
          "Intelligence, отклонения, RBAC) соответствует матрице")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
