#!/usr/bin/env python3
"""RFQ & REQUIREMENTS END-TO-END TRACEABILITY — изолированная регрессия (ТЗ §9).

20 обязательных сценариев:
  1.  RFQ создаёт требования с устойчивыми идентификаторами;
  2.  Требование сохраняет ссылку на исходный документ (lineage);
  3.  Открытое уточнение видно в RFQ и в требовании;
  4.  Ответ клиента сохраняет историю и автора (append-only);
  5.  Повторная обработка не создаёт дубль уточнения;
  6.  Новая версия КП инициирует повторную проверку покрытия;
  7.  Покрытие определяется доказанной связью, а не совпадением текста;
  8.  Непокрытое обязательное требование отражается в pre-send checklist;
  9.  Допущение и исключение не маскируются под обязательное;
  10. Согласование старой версии КП ≠ согласование новой (P1-5);
  11. Изменение исходного требования оставляет историю (audit old→new);
  12. Подтверждённая связь с проектным baseline сохраняется (сквозная цепочка);
  13. Неподтверждённая связь не строится эвристически;
  14. Трассировка не считает закупку доказательством исполнения;
  15. Tenant isolation между организациями;
  16. GET-запросы не создают снимки/аудит/бизнес-записи;
  17. Project Truth и Change Impact совместимы;
  18. D-10 и финансовый канон не регрессируют (отдельные изолированные прогоны);
  19. Quote Send Checklist и Margin Guard применяют прежние правила;
  20. Удаление/отмена связанного объекта не приводит к скрытой потере истории.

ИЗОЛЯЦИЯ: отдельный backend на временной SQLite-БД (isolated_backend /
run_isolated.py). Постоянная БД, живой backend :3010 и SMOKE-организация
постоянного контура НЕ используются ни для чтения, ни для записи.

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/regression_rfq_traceability.py
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import datetime as dt
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR / "tests" / "smoke"))
sys.path.insert(0, str(BACKEND_DIR))

MC_BASE = os.environ.get("MC_SMOKE_BASE", "")
MC_DB = os.environ.get("MC_DB_PATH", "")
STANDALONE = not (MC_BASE and MC_DB)

if STANDALONE:
    from isolated_backend import isolated_backend  # noqa: E402

Api = None  # type: ignore[assignment]

TAG = f"RT-{dt.datetime.now():%H%M%S%f}"
TODAY = dt.date.today().isoformat()
# Корень сервера для /health (MC_SMOKE_BASE включает суффикс /api/v1,
# MC_SMOKE_HEALTH — уже полный URL /health)
HEALTH_ROOT = (os.environ.get("MC_SMOKE_HEALTH", "").removesuffix("/health")
               or os.environ.get("MC_SMOKE_BASE", "").removesuffix("/api/v1"))

failures: list[str] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"    [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


# ---------------------------------------------------------------- утилиты БД

AUDIT_TABLES = (
    "audit_logs", "events", "outbox_events", "entity_activity",
    "quote_send_checks", "requirement_classifications", "clarification_answers",
    "clarification_requests", "requirements", "quotes", "quote_items",
    "quote_versions", "contracts", "projects", "specifications",
    "specification_items", "project_baselines", "purchase_orders",
    "procurement_requests", "deliveries", "margin_checks",
)


def db_counts(db_path: str, tables: tuple[str, ...] = AUDIT_TABLES) -> dict[str, int]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        out = {}
        for t in tables:
            try:
                out[t] = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            except sqlite3.OperationalError:
                out[t] = -1
        return out
    finally:
        con.close()


def audit_rows(db_path: str, entity_type: str, entity_id: str) -> list[dict]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            "SELECT action, old_value, new_value, user_id FROM audit_logs "
            "WHERE entity_type = ? AND entity_id = ? ORDER BY created_at",
            (entity_type, entity_id)).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


def wait_quiescent(db_path: str, http_client, root: str, timeout_s: int = 60) -> None:
    """Дождаться остановки фоновой активности контура (worker drain, правила).

    Асинхронные подписчики пишут ПОСЛЕ завершения запросов сценария — это записи
    фона, а не побочные эффекты GET. Проверка чистоты GET (16) и вложенные
    регрессии (18) обязаны стартовать из состояния покоя (приём
    regression_attention_center). На таймауте сообщает, какие таблицы меняются.
    """
    import time as _t

    deadline = _t.time() + timeout_s
    prev = db_counts(db_path)
    last_diff: dict = {}
    health_exc: str = ""
    health_body: str = ""
    while _t.time() < deadline:
        _t.sleep(2.5)
        cur = db_counts(db_path)
        last_diff = {k: (prev[k], cur[k]) for k in prev if prev[k] != cur[k]}
        pending = -1
        try:
            resp = http_client.get(f"{root}/health")
            body = resp.json()
            pending = (body.get("details", {}) or {}).get("OUTBOX", {}) or {}
            pending = pending.get("pending", -1) if isinstance(pending, dict) else -1
            if pending == -1 and not health_body:
                health_body = json.dumps(body, ensure_ascii=False)[:300]
        except Exception as exc:  # noqa: BLE001
            health_exc = f"{type(exc).__name__}: {exc}"[:200]
        if cur == prev and pending == 0:
            return
        prev = cur
    raise RuntimeError(
        f"контур не пришёл в состояние покоя за {timeout_s}с; меняются таблицы: "
        f"{json.dumps(last_diff, ensure_ascii=False)}; outbox pending={pending} "
        f"(health: {health_exc or health_body or 'ok'}); "
        f"{dump_pending_outbox(db_path)}")


def dump_pending_outbox(db_path: str) -> str:
    """Диагностика: зависшие (PENDING/RETRY) события outbox."""
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        cols = [r["name"] for r in con.execute("PRAGMA table_info(outbox_events)")]
        if not cols:
            return "(нет таблицы outbox_events)"
        status_col = "status" if "status" in cols else "state"
        err_col = "last_error" if "last_error" in cols else ("error" if "error" in cols else None)
        retry_col = "retry_count" if "retry_count" in cols else ("attempts" if "attempts" in cols else None)
        sel = f"event_type, {status_col} AS st" + (f", {retry_col} AS attempts" if retry_col else "") + (f", substr({err_col},1,180) AS err" if err_col else "")
        rows = con.execute(
            f"SELECT {sel} FROM outbox_events WHERE {status_col} NOT IN ('DELIVERED','SENT','PROCESSED','DONE') "
            "ORDER BY created_at LIMIT 5").fetchall()
        return json.dumps([dict(r) for r in rows], ensure_ascii=False)[:900]
    except Exception as exc:  # noqa: BLE001
        return f"(diag error: {exc})"
    finally:
        con.close()


def register(api: Api, email: str, org: str) -> str:
    token = None
    st, body = api.try_req("POST", "/auth/register", {
        "email": email, "password": "traceability-pass-1", "first_name": "RT",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login",
                                 {"email": email, "password": "traceability-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"
    return token


def import_rfq_excel(api: Api, client_id: str, rows: list[tuple[str, float, str]]) -> dict:
    """RFQ + требования из Excel (тем же путём, что и продуктовый UI)."""
    from openpyxl import Workbook

    xlsx = f"/tmp/{TAG}-request.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append(["Наименование", "Кол-во", "Ед. изм."])
    for name, qty, unit in rows:
        ws.append([name, qty, unit])
    wb.save(xlsx)
    with open(xlsx, "rb") as fh:
        resp = api.http.post(
            "/rfqs/import-excel",
            files={"file": ("client_request.xlsx", fh,
                            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            data={"client_id": client_id, "title": f"{TAG} Заявка клиента (Excel)"})
    body = resp.json().get("data") or {}
    return body


def reqs_of(api: Api, rfq_id: str) -> list[dict]:
    rows = api.data("GET", f"/rfqs/{rfq_id}/requirements")
    return rows if isinstance(rows, list) else []


def classify(api: Api, rfq_id: str, requirement_id: str, cls: str, note: str | None = None) -> dict:
    return api.data("PATCH", f"/rfqs/{rfq_id}/requirements/{requirement_id}",
                    {"requirement_class": cls, **({"class_note": note} if note else {})})


def approve_pr(api: Api, pr_id: str) -> None:
    api.data("PATCH", f"/procurement-requests/{pr_id}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr_id}", {"status": "APPROVED"})


# ---------------------------------------------------------------- сценарии

def run_suite(api: Api, db_path: str) -> None:
    # ================= организационная рамка =================
    client = api.data("POST", "/clients", {"name": f"{TAG} ПАО «Северный завод»"})

    # --- 1-2. RFQ из Excel: устойчивые ID + lineage --------------------------
    print("\n▶ 1-2. RFQ создаёт требования с устойчивыми ID; ссылка на источник")
    imported = import_rfq_excel(api, client["id"], [
        ("Щит управления ШРН-Э", 2, "шт"),      # R1 — обязательное
        ("Кабель КВВГЭ 4х2,5", 1, "м"),         # R2 — допущение
        ("Датчик температуры ДТС", 1, "шт"),    # R3 — исключение
        ("Щит управления ШРН-ЭП", 1, "шт"),     # R4 — похожее название (ловушка эвристики)
    ])
    rfq_id = imported["rfq_id"]
    reqs = reqs_of(api, rfq_id)
    check("1a. импорт Excel создаёт по требованию на строку (4 позиции)",
          imported.get("imported_count") == 4 and len(reqs) == 4,
          f"imported={imported.get('imported_count')}, rows={len(reqs)}")
    check("1b. требования имеют устойчивые UUID-идентификаторы",
          all(len(r.get("id", "")) == 36 for r in reqs))
    ids_before = {r["id"] for r in reqs}
    reqs_again = reqs_of(api, rfq_id)
    check("1c. ID стабильны между чтениями (нет пересоздания)",
          {r["id"] for r in reqs_again} == ids_before)
    r1, r2, r3, r4 = reqs_again
    check("2a. требование хранит ссылку на исходный фрагмент документа",
          all(r.get("source_fragment") and "Excel: строка" in r["source_fragment"] for r in reqs_again),
          json.dumps([r.get("source_fragment") for r in reqs_again], ensure_ascii=False))
    check("2b. поля lineage существуют и честны (source_document_id/version/page доступны API)",
          all({"source_document_id", "source_document_version_id", "source_page"} <= set(r) for r in reqs_again))

    # --- каталог + ручной подбор (человек подтверждает связь) ---------------
    eq1 = api.data("POST", "/equipment", {"name": "Щит управления ШРН-Э", "unit": "шт"})
    eq4 = api.data("POST", "/equipment", {"name": "Щит управления ШРН-ЭП", "unit": "шт"})
    api.data("POST", f"/rfqs/{rfq_id}/requirements/{r1['id']}/match", {"equipment_id": eq1["id"]})
    reqs = reqs_of(api, rfq_id)
    r1 = next(x for x in reqs if x["id"] == r1["id"])
    check("подбор: человек подтвердил связь требование→оборудование (MATCHED, confidence=1.0)",
          r1["status"] == "MATCHED" and r1["matched_equipment_id"] == eq1["id"]
          and float(r1["confidence"] or 0) == 1.0)

    # --- 3. классификация — только вручную ----------------------------------
    print("\n▶ 3-4. Классификация (ручная) и открытые уточнения")
    check("3a. до классификации requirement_class честно null (нет авто-присвоения)",
          all(r.get("requirement_class") is None for r in reqs))
    bad = api.error_code("PATCH", f"/rfqs/{rfq_id}/requirements/{r1['id']}",
                         {"requirement_class": "AUTO_BY_AI"})
    check("3b. недопустимый класс отклоняется (422; автоматическая классификация запрещена)",
          bad[0] == 422, f"получено {bad}")
    classify(api, rfq_id, r1["id"], "MANDATORY", "Обязателен по ТЗ клиента")
    classify(api, rfq_id, r2["id"], "ASSUMPTION", "Принято как допущение: замена на аналог")
    classify(api, rfq_id, r3["id"], "EXCLUSION", "Исключено: не входит в объём по согласованию")
    reqs = reqs_of(api, rfq_id)
    cls_map = {x["id"]: x for x in reqs}
    check("3c. классы сохранены и видны в списке требований",
          cls_map[r1["id"]]["requirement_class"] == "MANDATORY"
          and cls_map[r2["id"]]["requirement_class"] == "ASSUMPTION"
          and cls_map[r3["id"]]["requirement_class"] == "EXCLUSION"
          and cls_map[r3["id"]]["class_note"] == "Исключено: не входит в объём по согласованию")

    # --- уточнения ----------------------------------------------------------
    cl1 = api.data("POST", f"/rfqs/{rfq_id}/clarifications", {
        "question": "Подтвердите номинал вводного автомата щита ШРН-Э",
        "requirement_id": r1["id"], "reason": "В заявке не указан тип расцепителя"})
    check("3d. уточнение создано по конкретному требованию",
          bool(cl1.get("id")))
    reqs = reqs_of(api, rfq_id)
    clars = api.data("GET", f"/rfqs/{rfq_id}/clarifications")
    cl_row = next(c for c in clars if c["id"] == cl1["id"])
    check("3e. открытое уточнение видно в RFQ (requirement_id + имя требования)",
          cl_row["requirement_id"] == r1["id"] and cl_row["requirement_name"] == r1["name"]
          and cl_row["status"] in ("DRAFT", "APPROVED", "SENT"),
          json.dumps(cl_row, ensure_ascii=False)[:200])
    r1_row = next(x for x in reqs if x["id"] == r1["id"])
    check("3f. требование показывает открытое уточнение (open_clarifications=1, статус CLARIFICATION)",
          r1_row["open_clarifications"] == 1 and r1_row["status"] == "CLARIFICATION",
          f"n={r1_row['open_clarifications']}, status={r1_row['status']}")

    # --- 4. история ответов -------------------------------------------------
    print("\n▶ 4-5. Цикл уточнений: история ответов, дедупликация")
    api.data("POST", f"/rfqs/clarifications/{cl1['id']}/action", {"action": "APPROVE"})
    api.data("POST", f"/rfqs/clarifications/{cl1['id']}/action", {"action": "SEND"})
    api.data("POST", f"/rfqs/clarifications/{cl1['id']}/action",
             {"action": "ANSWER", "text": "Автомат ВА 63А, класс C"})
    api.data("POST", f"/rfqs/clarifications/{cl1['id']}/action",
             {"action": "ANSWER", "text": "Уточнение клиента: ВА 63А 3P, класс C, 6кА"})
    clars = api.data("GET", f"/rfqs/{rfq_id}/clarifications")
    cl_row = next(c for c in clars if c["id"] == cl1["id"])
    hist = cl_row.get("answers_history") or []
    check("4a. история ответов append-only: оба ответа сохранены",
          len(hist) == 2 and hist[0]["answer_text"] != hist[1]["answer_text"],
          f"n={len(hist)}")
    check("4b. автор и время каждого ответа зафиксированы",
          all(h.get("answered_by") and h.get("created_at") for h in hist))
    check("4c. предыдущий ответ не потерян (первый в истории: «класс C»)",
          "63А, класс C" in hist[0]["answer_text"], json.dumps(hist, ensure_ascii=False)[:200])
    reqs = reqs_of(api, rfq_id)
    r1_row = next(x for x in reqs if x["id"] == r1["id"])
    check("4d. после ответа требование вышло из CLARIFICATION (детерминированный возврат)",
          r1_row["open_clarifications"] == 0 and r1_row["status"] == "EXTRACTED",
          f"status={r1_row['status']}")

    # --- 5. дедупликация ----------------------------------------------------
    q_open = api.data("POST", f"/rfqs/{rfq_id}/clarifications", {
        "question": "Дубликат-тест: требуется ли УЗИП на вводе?",
        "requirement_id": r2["id"]})
    dup = api.error_code("POST", f"/rfqs/{rfq_id}/clarifications", {
        "question": "Дубликат-тест: требуется ли УЗИП на вводе?",
        "requirement_id": r2["id"]})
    check("5a. повторный ОТКРЫТЫЙ вопрос по тому же требованию → 409 (дубль не создаётся)",
          dup[0] == 409, f"получено {dup}")
    n_before = len(api.data("GET", f"/rfqs/{rfq_id}/clarifications"))
    api.error_code("POST", f"/rfqs/{rfq_id}/clarifications", {
        "question": "Дубликат-тест: требуется ли УЗИП на вводе?", "requirement_id": r2["id"]})
    n_after = len(api.data("GET", f"/rfqs/{rfq_id}/clarifications"))
    check("5b. число уточнений не изменилось после отклонённых дублей",
          n_before == n_after, f"before={n_before}, after={n_after}")
    api.data("POST", f"/rfqs/clarifications/{q_open['id']}/action", {"action": "CANCEL"})
    reqs = reqs_of(api, rfq_id)
    r2_row = next(x for x in reqs if x["id"] == r2["id"])
    check("5c. CANCEL: уточнение отменено, требование вернулось из CLARIFICATION",
          r2_row["open_clarifications"] == 0 and r2_row["status"] == "EXTRACTED",
          f"status={r2_row['status']}")
    ok_dup = api.data("POST", f"/rfqs/{rfq_id}/clarifications", {
        "question": "Дубликат-тест: требуется ли УЗИП на вводе?",
        "requirement_id": r2["id"]})
    check("5d. после терминального статуса (CANCEL) новый цикл по тому же вопросу легален",
          bool(ok_dup.get("id")))
    illegal = api.error_code("POST", f"/rfqs/{rfq_id}/requirements/{r1['id']}/transition",
                             {"to_status": "APPROVED"})
    check("5e. незаконный переход требования отклонён статус-машиной (422)",
          illegal[0] == 422, f"получено {illegal}")

    # ================= КП и покрытие =================
    print("\n▶ 6-9. Покрытие требований версией КП")
    quote1 = api.data("POST", "/quotes", {"title": f"{TAG} КП Северный завод v1",
                                          "client_id": client["id"], "rfq_id": rfq_id})
    v1 = api.data("POST", f"/quotes/{quote1['id']}/versions", {"items": [
        {"description": "Щит управления ШРН-Э", "quantity": 2, "cost_price": 50000,
         "markup_percent": 40, "requirement_id": r1["id"], "equipment_id": eq1["id"]},
        # ловушка эвристики: текст совпадает с R4, но связи requirement_id НЕТ
        {"description": "Щит управления ШРН-ЭП", "quantity": 1, "cost_price": 30000,
         "markup_percent": 40},
    ]})
    cov1 = api.data("GET", f"/quote-versions/{v1['version_id']}/coverage")
    cov_map = {r["requirement_id"]: r for r in cov1["requirements"]}
    check("6a. связанная позиция (requirement_id) → COVERED, объём 2/2",
          cov_map[r1["id"]]["coverage"] == "COVERED", json.dumps(cov_map[r1["id"]], ensure_ascii=False)[:200])
    check("7a. позиция с совпадающим ТЕКСТОМ, но без связи → R4 остаётся NOT_COVERED (не эвристика)",
          cov_map[r4["id"]]["coverage"] == "NOT_COVERED"
          and cov_map[r4["id"]]["link_source"] is None,
          json.dumps(cov_map[r4["id"]], ensure_ascii=False)[:200])
    check("7b. источник связи доказанный (quote_items.requirement_id)",
          cov_map[r1["id"]]["link_source"] == "quote_items.requirement_id"
          and cov_map[r1["id"]]["linked_items"])
    check("9a. допущение и исключение имеют СВОИ статусы, не маскируются под покрытие",
          cov_map[r2["id"]]["coverage"] == "ASSUMPTION" and cov_map[r3["id"]]["coverage"] == "EXCLUSION")
    items1 = api.data("GET", f"/quote-versions/{v1['version_id']}/items")
    check("9b. API позиций отдаёт requirement_id (UI может показать связь)",
          any(i.get("requirement_id") == r1["id"] for i in items1))

    # --- 10. согласование привязано к версии --------------------------------
    print("\n▶ 10. Согласование версии (P1-5) и повторная проверка покрытия")
    api.data("POST", f"/quotes/{quote1['id']}/transition", {"to_status": "CALCULATED"})
    api.data("POST", f"/quotes/{quote1['id']}/transition", {"to_status": "MARGIN_CHECK"})
    api.data("POST", f"/quotes/{quote1['id']}/transition", {"to_status": "APPROVED"})
    v2 = api.data("POST", f"/quotes/{quote1['id']}/versions", {"items": [
        {"description": "Щит управления ШРН-Э", "quantity": 2, "cost_price": 50000,
         "markup_percent": 40},
    ], "change_note": "убрали связанную позицию — проверка пересчёта покрытия"})
    q1_after = api.data("GET", "/quotes", {"filter": "number", "value": ""})  # noqa: F841
    vers = api.data("GET", f"/quotes/{quote1['id']}/versions")
    v1_status = next(x["status"] for x in vers if x["id"] == v1["version_id"])
    quote1_row = api.data("GET", f"/quotes/{quote1['id']}")
    check("10a. новая версия → старая SUPERSEDED, КП вернулся в DRAFT (утверждение не наследуется)",
          v1_status == "SUPERSEDED" and quote1_row["status"] == "DRAFT",
          f"v1={v1_status}, quote={quote1_row['status']}")

    cov2 = api.data("GET", f"/quote-versions/{v2['version_id']}/coverage")
    cov2_map = {r["requirement_id"]: r for r in cov2["requirements"]}
    check("6b. новая версия без связи → R1 NOT_COVERED (повторная проверка покрытия живая)",
          cov2_map[r1["id"]]["coverage"] == "NOT_COVERED")

    # --- 8. pre-send checklist видит непокрытое обязательное ----------------
    cl = api.data("GET", f"/quotes/{quote1['id']}/send-checklist")
    rc = next((i for i in cl["items"] if i["code"] == "requirement_coverage"), {})
    check("8a. непокрытое обязательное требование видно в pre-send checklist (WARN, не блокер)",
          rc.get("status") == "WARN" and rc.get("blocker") is False
          and "Непокрытых обязательных требований: 1" in (rc.get("detail") or "")
          and "ШРН-Э" in rc.get("detail", ""),
          json.dumps(rc, ensure_ascii=False)[:250])
    check("8b. прежние блокеры чеклиста на месте (margin_state, recipient_resolvable, items_*)",
          {"version_exists", "items_present", "items_complete", "recipient_resolvable", "margin_state"}
          <= {i["code"] for i in cl["items"]})

    # --- 9c. покрытие не блокирует отправку (предупреждение) ----------------
    check("8c. подтверждённое правило: предупреждение о покрытии НЕ блокирует (result PASSED)",
          cl.get("result") == "PASSED", f"result={cl.get('result')}")

    # ================= сквозная цепочка =================
    print("\n▶ 11. История изменения требования")
    api.data("PATCH", f"/rfqs/{rfq_id}/requirements/{r1['id']}",
             {"name": "Щит управления ШРН-Э (с АВР)", "quantity": 3})
    rows = audit_rows(db_path, "requirement", r1["id"])
    upd = [a for a in rows if a["action"] == "UPDATE"]
    check("11a. изменение требования пишет аудит old→new",
          bool(upd) and "ШРН-Э (с АВР)" in (upd[-1]["new_value"] or "")
          and "name" in (upd[-1]["old_value"] or ""),
          json.dumps(upd[-1] if upd else {}, ensure_ascii=False)[:220])
    reqs = reqs_of(api, rfq_id)
    r1_row = next(x for x in reqs if x["id"] == r1["id"])
    check("11b. текущее состояние reflects правку, класс сохранён",
          r1_row["name"] == "Щит управления ШРН-Э (с АВР)" and float(r1_row["quantity"]) == 3.0
          and r1_row["requirement_class"] == "MANDATORY")

    print("\n▶ 12-14. Сквозная трассировка: КП → договор → проект → спецификация → закупка")
    quote2 = api.data("POST", "/quotes", {"title": f"{TAG} КП (в договор)", "client_id": client["id"],
                                          "rfq_id": rfq_id})
    vq2 = api.data("POST", f"/quotes/{quote2['id']}/versions", {"items": [
        {"description": "Щит управления ШРН-Э (с АВР)", "quantity": 3, "cost_price": 50000,
         "markup_percent": 40, "requirement_id": r1["id"], "equipment_id": eq1["id"]},
    ]})
    for st in ("CALCULATED", "MARGIN_CHECK", "APPROVED"):
        api.data("POST", f"/quotes/{quote2['id']}/transition", {"to_status": st})
    api.data("POST", f"/quotes/{quote2['id']}/send", {"recipient": "client-north@example.com"})
    api.data("POST", f"/quotes/{quote2['id']}/transition", {"to_status": "NEGOTIATION"})
    api.data("POST", f"/quotes/{quote2['id']}/transition", {"to_status": "WON"})
    contract = api.data("POST", "/contracts/from-quote", {
        "quote_id": quote2["id"], "name": f"{TAG} Договор поставки щитов",
        "create_project": True})
    project_id = contract.get("project", {}).get("id") or contract.get("project_id")
    check("12a. договор создан из КП с проектом (доказанная связь quote→contract→project)",
          bool(contract.get("id")) and bool(project_id))

    spec = api.data("POST", "/specifications", {"project_id": project_id,
                                                "name": f"{TAG} Спецификация"})
    ver = api.data("POST", f"/projects/{project_id}/specifications", {
        "specification_id": spec["id"],
        "items": [
            {"name": "Щит управления ШРН-Э (с АВР)", "equipment_id": eq1["id"], "quantity": 3,
             "unit": "шт", "unit_price": 70000, "source_requirement_id": r1["id"]},
            {"name": "Щит управления ШРН-ЭП (похожее название)", "equipment_id": eq4["id"],
             "quantity": 1, "unit": "шт", "unit_price": 50000},
        ]})
    api.data("POST", f"/specification-versions/{ver['version_id']}/approve")
    api.data("POST", f"/projects/{project_id}/baselines", {"notes": f"{TAG} baseline"})
    bl = api.data("GET", f"/projects/{project_id}/baselines")[0]
    api.data("POST", f"/baselines/{bl['id']}/approve", {})
    spec_items = api.data("GET", f"/specifications/{ver['version_id']}/items")
    si_linked = next(i for i in spec_items if i.get("source_requirement_id") == r1["id"])

    supplier = api.data("POST", "/suppliers", {"name": f"{TAG} Поставщик щитов"})
    pr = api.data("POST", "/procurement-requests", {"project_id": project_id})
    api.data("POST", f"/procurement-requests/{pr['id']}/items", {
        "equipment_id": eq1["id"], "quantity": 3,
        "specification_item_id": si_linked["id"]})
    approve_pr(api, pr["id"])
    po = api.data("POST", f"/procurement-requests/{pr['id']}/place-order", {
        "supplier_id": supplier["id"],
        "expected_delivery_date": (dt.date.today() + dt.timedelta(days=10)).isoformat()})

    trace = api.data("GET", f"/rfqs/{rfq_id}/requirements/traceability")
    t_map = {r["requirement_id"]: r for r in trace["requirements"]}
    t1 = t_map[r1["id"]]
    check("12b. трассировка R1: связь с позицией КП по версиям",
          any(i["quote_id"] == quote2["id"] for i in t1["quote_items"]))
    check("12c. трассировка R1: договор и проект найдены по доказанным связям",
          bool(t1["contracts"]) and bool(t1["projects"])
          and t1["projects"][0]["id"] == project_id)
    check("12d. трассировка R1: позиция спецификации с source_requirement_id",
          any(s["item_id"] == si_linked["id"] for s in t1["specification_items"]))
    t4 = t_map[r4["id"]]
    check("13a. позиция спецификации БЕЗ source_requirement_id НЕ приписана похожему требованию",
          not t4["specification_items"], json.dumps(t4["specification_items"], ensure_ascii=False)[:150])
    check("13b. неподтверждённые звенья R4 — честное «не подтверждено»",
          set(t4["unconfirmed_stages"]) >= {"procurement_request", "purchase_order", "delivery", "installation"},
          json.dumps(t4["unconfirmed_stages"], ensure_ascii=False))
    check("14a. заявка и PO видны в трассировке R1 (доказанная связь через specification_item_id)",
          t1["execution"]["stages"]["procurement_request"]["confirmed"] is True
          and t1["execution"]["stages"]["purchase_order"]["confirmed"] is True
          and any(p["id"] == po["id"] for p in t1["purchase_orders"]))
    check("14b. закупка НЕ считается исполнением: accepted=0, поставка «не подтверждено»",
          t1["execution"]["accepted_quantity"] == 0
          and t1["execution"]["delivery_confirmed"] is False
          and t1["execution"]["stages"]["delivery"]["confirmed"] is False)
    check("14c. статусы разделены: заказано 3, доставлено 0, смонтировано 0",
          t1["execution"]["ordered_quantity"] == 3
          and t1["execution"]["delivered_quantity"] == 0
          and t1["execution"]["installed_quantity"] == 0)

    # --- Project Truth: требование-источник видно; Change Impact жив --------
    print("\n▶ 17. Project Truth и Change Impact совместимы")
    truth = api.data("GET", f"/projects/{project_id}/truth")
    check("17a. GET /truth на проекте цепочки даёт структуру (read-only; снимки создаёт "
          "вложенная регрессия 18 — она требует чистую таблицу)",
          truth.get("project_id") == project_id and "lines" in truth,
          json.dumps({k: truth.get(k) for k in ("project_id", "lines_count")}, ensure_ascii=False))
    ttrace = api.data("GET", f"/projects/{project_id}/truth/traceability")
    line = next((l for l in ttrace["lines"] if l["equipment_id"] == eq1["id"]), None)
    check("17b. Truth traceability показывает требование-источник позиции (доказанная связь)",
          bool(line) and bool(line.get("requirements"))
          and line["requirements"][0]["requirement_id"] == r1["id"],
          json.dumps(line.get("requirements") if line else None, ensure_ascii=False)[:200])
    line_unlinked = next((l for l in ttrace["lines"] if l["equipment_id"] == eq4["id"]), None)
    check("17c. позиция без требования-источника → requirements=null (честно)",
          bool(line_unlinked) and line_unlinked.get("requirements") is None)
    cr = api.data("POST", "/change-requests", {
        "project_id": project_id, "type": "QUANTITY", "title": f"{TAG} R1: 3 → 4"})
    api.data("POST", f"/changes/{cr['id']}/items", {
        "entity_type": "specification_item", "entity_id": si_linked["id"],
        "field_name": "quantity",
        "old_value": {"quantity": 3}, "new_value": {"quantity": 4},
        "reason": "Требование заказчика изменено"})
    api.data("POST", f"/changes/{cr['id']}/analyze")
    issues1 = api.data("GET", f"/issues?project_id={project_id}&page=1&page_size=100")
    api.data("POST", f"/changes/{cr['id']}/analyze")
    issues2 = api.data("GET", f"/issues?project_id={project_id}&page=1&page_size=100")
    check("17d. Change Impact идемпотентен (повторный analyze не плодит issues)",
          len(issues1) == len(issues2), f"n1={len(issues1)}, n2={len(issues2)}")

    # --- 15. tenant isolation ----------------------------------------------
    print("\n▶ 15. Tenant isolation")
    api_b = Api()
    register(api_b, f"{TAG}-b@rt.example.com", f"{TAG} Org B")
    st1, _ = api_b.try_req("GET", f"/rfqs/{rfq_id}/requirements")
    st2, _ = api_b.try_req("GET", f"/rfqs/{rfq_id}/requirements/traceability")
    st3, _ = api_b.try_req("GET", f"/quote-versions/{v1['version_id']}/coverage")
    st4, _ = api_b.try_req("GET", f"/rfqs/{rfq_id}/clarifications")
    check("15a. чужой RFQ/требования/трассировка/покрытие недоступны другой организации",
          st1 == 404 and st2 == 404 and st3 == 404 and st4 == 404,
          f"requirements={st1}, trace={st2}, coverage={st3}, clars={st4}")
    st5, _ = api_b.try_req("POST", f"/rfqs/{rfq_id}/requirements/{r1['id']}/transition",
                           {"to_status": "APPROVED"})
    check("15b. чужое требование нельзя изменить (404, не 403 — объект не существует для тенанта)",
          st5 == 404, f"получено {st5}")

    # --- 16. чистота GET ----------------------------------------------------
    print("\n▶ 16. GET-запросы не создают записей")
    wait_quiescent(db_path, api.http, HEALTH_ROOT)
    before = db_counts(db_path)
    api.data("GET", f"/rfqs/{rfq_id}/requirements")
    api.data("GET", f"/rfqs/{rfq_id}/requirements/traceability")
    api.data("GET", f"/rfqs/{rfq_id}/clarifications")
    api.data("GET", f"/quote-versions/{v1['version_id']}/coverage")
    api.data("GET", f"/quote-versions/{v2['version_id']}/coverage")
    api.data("GET", f"/quotes/{quote1['id']}/send-checklist")
    api.data("GET", f"/projects/{project_id}/truth/traceability")
    after = db_counts(db_path)
    diff = {k: (before[k], after[k]) for k in before if before[k] != after[k]}
    check("16a. 7 GET-запросов подряд не меняют ни одну таблицу (аудит/события/снимки/чеклист)",
          before == after, f"diff: {json.dumps(diff, ensure_ascii=False)}")

    # --- 19. Margin Guard: прежние правила ----------------------------------
    print("\n▶ 19. Margin Guard — прежние правила")
    qm = api.data("POST", "/quotes", {"title": f"{TAG} КП низкая маржа", "client_id": client["id"]})
    vm = api.data("POST", f"/quotes/{qm['id']}/versions", {"items": [
        {"description": "Позиция", "quantity": 1, "cost_price": 100000, "markup_percent": 5}]})
    mc_status = api.data("POST", f"/quote-versions/{vm['version_id']}/margin-check", {})
    check("19a. margin-check возвращает BLOCKED при марже ниже критического порога",
          mc_status.get("status") == "BLOCKED", f"status={mc_status.get('status')}")
    for st in ("CALCULATED", "MARGIN_CHECK"):
        api.data("POST", f"/quotes/{qm['id']}/transition", {"to_status": st})
    st_mg, code_mg = api.error_code("POST", f"/quotes/{qm['id']}/transition", {"to_status": "APPROVED"})
    check("19b. переход в APPROVED с нарушением порога → 409 (ворота на месте)",
          st_mg == 409 and code_mg == "BUSINESS_RULE_BLOCKED", f"{st_mg}/{code_mg}")

    # --- 20. удаление/отмена не прячут историю ------------------------------
    print("\n▶ 20. Удаление/отмена и сохранность истории")
    st_del, code_del = api.error_code("DELETE", f"/quotes/{quote2['id']}")
    check("20a. КП с договором удалить нельзя (защита истории: 409 BUSINESS_RULE_BLOCKED)",
          st_del == 409 and code_del == "BUSINESS_RULE_BLOCKED", f"{st_del}/{code_del}")
    del_ok = api.data("DELETE", f"/quotes/{quote1['id']}")
    check("20b. КП без ссылок удаляется мягко",
          bool(del_ok))
    reqs = reqs_of(api, rfq_id)
    r1_after = next(x for x in reqs if x["id"] == r1["id"])
    check("20c. классификация требования пережила удаление КП (история не спрятана)",
          r1_after["requirement_class"] == "MANDATORY")
    clars = api.data("GET", f"/rfqs/{rfq_id}/clarifications")
    cl_hist = next(c for c in clars if c["id"] == cl1["id"])
    check("20d. история ответов уточнения пережила отмену/удаление соседних объектов",
          len(cl_hist.get("answers_history") or []) == 2)
    trace2 = api.data("GET", f"/rfqs/{rfq_id}/requirements/traceability")
    t1b = next(r for r in trace2["requirements"] if r["requirement_id"] == r1["id"])
    check("20e. удалённое КП исчезло из трассировки, но цепочка Q2→договор→проект цела",
          all(i["quote_id"] != quote1["id"] for i in t1b["quote_items"])
          and bool(t1b["contracts"]) and bool(t1b["projects"]))
    no_del = api.error_code("DELETE", f"/rfqs/{rfq_id}/requirements/{r1['id']}")
    check("20f. удаление требования API не предусмотрено (история requirements не теряется)",
          no_del[0] in (404, 405), f"получено {no_del}")

    # --- 18. регрессии канона / смежных контуров (отдельные изолированные прогоны)
    print("\n▶ 18. Регрессии: финансовый канон, P1-5 согласования, Project Truth")
    wait_quiescent(db_path, api.http, HEALTH_ROOT)
    for script in ("tests/regression_financial_canon.py",
                   "tests/e2e_p1_5_quote_approval_version.py",
                   "tests/regression_truth_persistence.py"):
        proc = subprocess.run([sys.executable, script], cwd=str(BACKEND_DIR),
                              capture_output=True, text=True, timeout=600)
        # артефакт: полный вывод вложенного прогона (верифицируемый след)
        report_dir = os.environ.get("MC_SMOKE_REPORT")
        if report_dir:
            try:
                Path(report_dir).with_suffix(f".{Path(script).stem}.out").write_text(
                    proc.stdout or "")
            except OSError:
                pass
        tail = [l for l in (proc.stdout or "").strip().splitlines() if l.strip()][-3:] or ["(нет вывода)"]
        check(f"18. {Path(script).name} проходит в изолированном контуре",
              proc.returncode == 0, f"exit={proc.returncode}; {' | '.join(t[-150:] for t in tail)}")


def _bootstrap_api():
    global Api
    if Api is None:
        from smoke_common import Api as _Api  # noqa: PLC0415
        Api = _Api
    return Api()


def main() -> int:
    print(f"RFQ TRACEABILITY regression · tag={TAG}")
    print(f"Изоляция: {'автономный isolated_backend' if STANDALONE else 'run_isolated.py контур'}")
    print("Рабочая БД и живой backend :3010 не используются.")
    if STANDALONE:
        with isolated_backend() as mc:
            os.environ["MC_SMOKE_BASE"] = mc.base
            os.environ["MC_DB_PATH"] = mc.db_path
            global HEALTH_ROOT
            HEALTH_ROOT = mc.health
            api = _bootstrap_api()
            register(api, f"{TAG}@rt.example.com", f"{TAG} Org A")
            try:
                run_suite(api, mc.db_path)
            except Exception:
                print("\n--- uvicorn log (хвост) ---")
                try:
                    print(Path(mc.log_path).read_text()[-4000:])
                except Exception as exc:  # noqa: BLE001
                    print(f"(лог недоступен: {exc})")
                raise
    else:
        api = _bootstrap_api()
        register(api, f"{TAG}@rt.example.com", f"{TAG} Org A")
        run_suite(api, MC_DB)
    print("\n" + "=" * 72)
    for f in failures:
        print(f"  FAILED: {f}")
    print("=" * 72)
    print(f"ИТОГО RFQ TRACEABILITY: {'ВСЕ ПРОВЕРКИ PASSED' if not failures else f'FAILED={len(failures)}'}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
