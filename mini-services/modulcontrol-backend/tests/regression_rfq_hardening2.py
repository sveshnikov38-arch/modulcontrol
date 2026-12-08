#!/usr/bin/env python3
"""RFQ TRACEABILITY HARDENING II — изолированная регрессия (ТЗ §7).

18 обязательных сценариев + дополнительные по факту реализации:
  1.  Повторное извлечение без изменения документа сохраняет связи и не создаёт дубли;
  2.  Изменённый документ создаёт новую версию требований с сохранением истории;
  3.  Уникальный исходный фрагмент позволяет восстановить подтверждённую связь;
  4.  Два разных требования с похожим текстом не склеиваются;
  5.  Неоднозначное сопоставление не наследует ответ автоматически;
  6.  Все прежние ответы и авторы остаются доступны после re-extraction;
  7.  Открытый вопрос не становится закрытым без подтверждённого ответа;
  8.  Покрытие КП пересчитывается после изменения связей;
  9.  Старое согласование не распространяется на новую версию КП (P1-5, вложенный прогон);
  10. Режим WARN остаётся совместим с текущим поведением;
  11. Режим BLOCK работает только при явно заданных условиях;
  12. CONTROLLED_OVERRIDE требует разрешения и основания, сохраняет audit trail;
  13. Рекомендация классификации не становится подтверждённой без действия пользователя;
  14. Tenant isolation сохраняется;
  15. GET-запросы не создают бизнес-записей и снимков;
  16. Project Truth и Change Impact продолжают корректно работать;
  17. D-10 и финансовый канон не регрессируют (отдельный изолированный прогон);
  18. Quote Send Checklist и действующие согласования сохраняют совместимость.

Дополнительные сценарии (по факту реализации):
  19. Идемпотентность: тройной прогон извлечения не меняет состав требований;
  20. SUPERSEDED-требование остаётся доступным; REJECT связи возвращает его в работу;
  21. CONFIRM связи переносит открытые уточнения и классификацию (с аудитом);
  22. Override готовности привязан к версии: новая версия КП аннулирует его действие.

ИЗОЛЯЦИЯ: отдельный backend на временной SQLite-БД (isolated_backend /
run_isolated.py). Постоянная БД, живой backend :3010 и SMOKE-организация
постоянного контура НЕ используются ни для чтения, ни для записи.

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/regression_rfq_hardening2.py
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

TAG = f"RH2-{dt.datetime.now():%H%M%S%f}"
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

GET_PURITY_TABLES = (
    "audit_logs", "events", "outbox_events", "entity_activity",
    "quote_send_checks", "requirement_classifications", "clarification_answers",
    "clarification_requests", "requirements", "requirement_extract_links",
    "requirement_parameters", "quotes", "quote_items", "quote_versions",
    "override_records", "projects", "contracts", "specification_items",
    "truth_snapshots", "jobs", "ai_tasks",
)


def db_counts(db_path: str, tables: tuple[str, ...] = GET_PURITY_TABLES) -> dict[str, int]:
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


def wait_quiescent(db_path: str, http_client, root: str, timeout_s: int = 60) -> None:
    """Дождаться остановки фоновой активности контура (приём RFQ-TRACE-1)."""
    import time as _t

    deadline = _t.time() + timeout_s
    prev = db_counts(db_path)
    last_diff: dict = {}
    while _t.time() < deadline:
        _t.sleep(2.5)
        cur = db_counts(db_path)
        last_diff = {k: (prev[k], cur[k]) for k in prev if prev[k] != cur[k]}
        pending = -1
        try:
            body = http_client.get(f"{root}/health").json()
            outbox = (body.get("details", {}) or {}).get("OUTBOX", {}) or {}
            pending = outbox.get("pending", -1) if isinstance(outbox, dict) else -1
        except Exception:  # noqa: BLE001
            pass
        if cur == prev and pending == 0:
            return
        prev = cur
    raise RuntimeError(f"контур не пришёл в покой за {timeout_s}с; меняются: "
                       f"{json.dumps(last_diff, ensure_ascii=False)}")


def register(api: Api, email: str, org: str) -> str:
    token = None
    st, body = api.try_req("POST", "/auth/register", {
        "email": email, "password": "hardening-pass-1", "first_name": "RH2",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "hardening-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"
    return token


def build_xlsx(rows: list[tuple[str | None, str, float]], sheet_title: str = "Sheet") -> str:
    """Excel-запрос клиента: [Артикул, Наименование, Кол-во] (канал документов)."""
    from openpyxl import Workbook

    path = f"/tmp/{TAG}-{dt.datetime.now():%H%M%S%f}.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_title
    ws.append(["Артикул", "Наименование", "Кол-во"])
    for art, name, qty in rows:
        ws.append([art or "", name, qty])
    wb.save(path)
    return path


def upload_rfq_doc(api: Api, rfq_id: str, rows: list[tuple[str | None, str, float]],
                   sheet_title: str = "Sheet") -> dict:
    """Загрузка документа в RFQ: DOCUMENT_PROCESSING сам запускает извлечение."""
    path = build_xlsx(rows, sheet_title=sheet_title)
    with open(path, "rb") as fh:
        resp = api.http.post(
            "/documents/upload",
            files={"file": (Path(path).name, fh,
                            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            data={"document_type": "OTHER", "entity_type": "RFQ", "entity_id": rfq_id})
    body = resp.json().get("data") or {}
    assert body.get("id"), f"upload failed: {resp.status_code} {str(body)[:300]}"
    return body


def wait_requirements(api: Api, rfq_id: str, expected: int, timeout_s: int = 60) -> list[dict]:
    """Дождаться завершения извлечения (воркер обрабатывает job асинхронно)."""
    def done():
        rows = api.data("GET", f"/rfqs/{rfq_id}/requirements")
        return rows if isinstance(rows, list) and len(rows) >= expected else None
    rows = wait_until(done, f"извлечение: ≥{expected} требований", timeout_s)
    return rows


def wait_until(fn, description: str, timeout_s: int = 60):
    """Поллинг условия до результата (воркер обрабатывает job асинхронно)."""
    import time as _t

    deadline = _t.time() + timeout_s
    last: object = None
    while _t.time() < deadline:
        last = fn()
        if last:
            return last
        _t.sleep(1.5)
    raise RuntimeError(f"условие не выполнено за {timeout_s}с: {description}")


def reqs_of(api: Api, rfq_id: str) -> list[dict]:
    rows = api.data("GET", f"/rfqs/{rfq_id}/requirements")
    return rows if isinstance(rows, list) else []


def links_of(api: Api, rfq_id: str, status: str | None = None) -> list[dict]:
    q = f"?status={status}" if status else ""
    rows = api.data("GET", f"/rfqs/{rfq_id}/extract-links{q}")
    return rows if isinstance(rows, list) else []


def reextract(api: Api, rfq_id: str) -> dict:
    """Кнопка «Извлечь требования» (тот же путь, что и продуктовый UI): 202 + job."""
    resp = api.http.post(f"/rfqs/{rfq_id}/requirements/extract")
    body = resp.json().get("data") or {}
    assert resp.status_code == 202, f"extract: {resp.status_code} {str(body)[:200]}"
    return body


def classify(api: Api, rfq_id: str, requirement_id: str, cls: str, note: str | None = None) -> dict:
    return api.data("PATCH", f"/rfqs/{rfq_id}/requirements/{requirement_id}",
                    {"requirement_class": cls, **({"class_note": note} if note else {})})


def make_linked_quote(api: Api, client_id: str, rfq_id: str, title: str,
                      items: list[dict]) -> tuple[dict, dict]:
    """КП + версия с позициями, связанными с требованиями (доказанная связь)."""
    quote = api.data("POST", "/quotes", {"title": title, "client_id": client_id, "rfq_id": rfq_id})
    version = api.data("POST", f"/quotes/{quote['id']}/versions", {"items": items})
    return quote, version


# ---------------------------------------------------------------- сценарии

def run_suite(api: Api, db_path: str) -> None:
    client = api.data("POST", "/clients", {"name": f"{TAG} ПАО «Северный завод»"})

    # ================================================================
    print("\n▶ 1-3, 19. Повторное извлечение: сохранение связей, без дублей, идемпотентность")
    rfq1 = api.data("POST", "/rfqs", {"title": f"{TAG} RFQ документальный", "client_id": client["id"]})
    doc1 = upload_rfq_doc(api, rfq1["id"], [
        ("ART-001", "Насос Grundfos UPS", 2),        # с артикулом → ARTICLE_EXACT
        (None, "Кабель КВВГЭ 4х2,5", 100),           # без артикула → фрагмент/кортеж
    ])
    reqs = wait_requirements(api, rfq1["id"], 2)
    check("1a. извлечение документа создаёт 2 требования с lineage до документа",
          len(reqs) == 2 and all(r.get("source_document_id") == doc1["id"] for r in reqs))
    r_art = next(r for r in reqs if r["article"] == "ART-001")
    r_cab = next(r for r in reqs if r["article"] is None)
    check("1b. требования имеют устойчивые UUID и фрагмент источника",
          all(len(r["id"]) == 36 and r.get("source_fragment") for r in (r_art, r_cab)))

    # человек: классификация + открытый вопрос + отвеченный вопрос + КП-связь
    classify(api, rfq1["id"], r_art["id"], "MANDATORY", "критично для объекта")
    cl_open = api.data("POST", f"/rfqs/{rfq1['id']}/clarifications",
                       {"question": "Уточните модель насоса?", "requirement_id": r_art["id"]})
    api.data("POST", f"/rfqs/clarifications/{cl_open['id']}/action", {"action": "APPROVE"})
    api.data("POST", f"/rfqs/clarifications/{cl_open['id']}/action", {"action": "SEND"})
    cl_ans = api.data("POST", f"/rfqs/{rfq1['id']}/clarifications",
                      {"question": "Нужен ли запас кабеля?", "requirement_id": r_cab["id"]})
    api.data("POST", f"/rfqs/clarifications/{cl_ans['id']}/action",
             {"action": "ANSWER", "text": "Запас 10% заложен клиентом"})
    quote1, ver1 = make_linked_quote(api, client["id"], rfq1["id"], f"{TAG} КП-1", [
        {"requirement_id": r_art["id"], "description": "Насос Grundfos UPS",
         "quantity": 2, "unit": "шт", "cost_price": 1000, "markup_percent": 20}])

    # --- повторное извлечение ТОГО ЖЕ документа (кнопка «Извлечь требования») ---
    reextract(api, rfq1["id"])
    reqs2 = wait_until(
        lambda: next((rows for rows in [reqs_of(api, rfq1["id"])]
                      if any(l["basis"] == "ARTICLE_EXACT"
                             for l in links_of(api, rfq1["id"])
                             if l["old_requirement_id"] == r_art["id"])), None),
        "повторное извлечение: журнал связей содержит ARTICLE_EXACT для насоса")
    ids_before = {r_art["id"], r_cab["id"]}
    check("1c. повторное извлечение без изменения документа: состав требований не изменился (нет дублей)",
          {r["id"] for r in reqs2} == ids_before, json.dumps([r["name"] for r in reqs2], ensure_ascii=False))
    r_art2 = next(r for r in reqs2 if r["id"] == r_art["id"])
    check("1d. классификация человека пережила повторное извлечение",
          r_art2["requirement_class"] == "MANDATORY" and r_art2["class_note"] == "критично для объекта")
    check("1e. открытое уточнение осталось привязано к своему требованию",
          r_art2["open_clarifications"] == 1)
    clars = api.data("GET", f"/rfqs/{rfq1['id']}/clarifications")
    cl_open_after = next(c for c in clars if c["id"] == cl_open["id"])
    check("1f. открытый вопрос сохранил привязку и статус SENT",
          cl_open_after["requirement_id"] == r_art["id"] and cl_open_after["status"] == "SENT")
    cl_ans_after = next(c for c in clars if c["id"] == cl_ans["id"])
    check("6a. отвеченный вопрос сохранил историю и автора (append-only)",
          len(cl_ans_after["answers_history"]) == 1
          and cl_ans_after["answers_history"][0]["answer_text"] == "Запас 10% заложен клиентом"
          and bool(cl_ans_after["answers_history"][0]["answered_by"]))
    items = api.data("GET", f"/quote-versions/{ver1['version_id']}/items")
    check("1g. связь позиции КП с требованием не разорвана (FK цел)",
          isinstance(items, list) and items and items[0].get("requirement_id") == r_art["id"],
          json.dumps(items if isinstance(items, list) else {}, ensure_ascii=False)[:200])
    links = links_of(api, rfq1["id"])
    lk_art = next(l for l in links if l["old_requirement_id"] == r_art["id"]
                  and l["basis"] == "ARTICLE_EXACT")
    lk_cab = next(l for l in links if l["old_requirement_id"] == r_cab["id"]
                  and l["decision"] == "AUTO_REUSED")
    check("1h. журнал извлечений: артикульная связь AUTO_REUSED с основанием ARTICLE_EXACT",
          lk_art["decision"] == "AUTO_REUSED" and lk_art["status"] == "AUTO_CONFIRMED")
    check("3a. уникальный исходный фрагмент восстановил подтверждённую связь (SOURCE_FRAGMENT_UNIQUE)",
          lk_cab["basis"] == "SOURCE_FRAGMENT_UNIQUE", f"basis={lk_cab['basis']}")

    # --- 19. идемпотентность: тройной прогон ---
    for _ in range(2):
        reextract(api, rfq1["id"])
    import time as _t19
    _t19.sleep(6)  # воркер успевает обработать оба job до чтения состава
    reqs4 = wait_until(lambda: (reqs_of(api, rfq1["id"])
                                if {r["id"] for r in reqs_of(api, rfq1["id"])} == ids_before
                                else None),
                       "идемпотентность: состав требований стабилен после трёх прогонов")
    check("19a. тройной прогон извлечения: состав требований стабилен (идемпотентность)",
          {r["id"] for r in reqs4} == ids_before)
    cov = api.data("GET", f"/quote-versions/{ver1['version_id']}/coverage")
    cov_row = next(r for r in cov["requirements"] if r["requirement_id"] == r_art["id"])
    check("1i. покрытие после re-extraction честное: обязательное с открытым вопросом — PENDING_CLARIFICATION (не «покрыто», но и не блокер)",
          cov_row["coverage"] == "PENDING_CLARIFICATION"
          and cov["summary"]["mandatory_uncovered"] == 0
          and cov["summary"]["mandatory_pending_clarification"] == 1,
          json.dumps(cov["summary"], ensure_ascii=False)[:250])
    # ответ на открытый вопрос → покрытие пересчитывается на COVERED
    api.data("POST", f"/rfqs/clarifications/{cl_open['id']}/action",
             {"action": "ANSWER", "text": "Модель UPS 25-40 подтверждена клиентом"})
    cov2 = api.data("GET", f"/quote-versions/{ver1['version_id']}/coverage")
    cov_row2 = next(r for r in cov2["requirements"] if r["requirement_id"] == r_art["id"])
    check("1j. после ответа на уточнение покрытие пересчитано на COVERED",
          cov_row2["coverage"] == "COVERED" and cov2["summary"]["mandatory_uncovered"] == 0)

    # ================================================================
    print("\n▶ 2. Изменённый документ: новая версия требований с сохранением истории")
    doc2 = upload_rfq_doc(api, rfq1["id"], [
        ("ART-001", "Насос Grundfos UPS 25", 3),     # артикул тот же, содержимое изменилось
        (None, "Кабель КВВГЭ 4х2,5", 100),           # без изменений → фрагмент/кортеж
        (None, "Датчик давления ДД", 1),             # новая строка
    ])
    reqs3 = wait_requirements(api, rfq1["id"], 3)
    ids_after_doc2 = {r["id"] for r in reqs3}
    check("2a. прежние требования не удалены (история сохранена, id стабильны)",
          ids_before <= ids_after_doc2,
          json.dumps({"rows": [{k: r.get(k) for k in ("id", "name", "article", "quantity", "status")}
                               for r in reqs3],
                      "links": [{k: l.get(k) for k in ("basis", "decision", "status",
                                                       "old_requirement_id", "new_requirement_id")}
                                for l in links_of(api, rfq1["id"])]}, ensure_ascii=False))
    art3 = next(r for r in reqs3 if r["id"] == r_art["id"])
    check("2b. артикульная связь обновила содержимое IN-PLACE (новая версия строки, id сохранён)",
          art3["name"] == "Насос Grundfos UPS 25" and float(art3["quantity"]) == 3.0)
    new_row = next(r for r in reqs3 if r["name"] == "Датчик давления ДД")
    check("2c. новая строка документа создана отдельным требованием",
          bool(new_row["id"]) and new_row["id"] not in ids_before)
    links2 = links_of(api, rfq1["id"])
    lk2 = [l for l in links2 if l["source_document_id"] == doc2["id"]
           and l["old_requirement_id"] == r_art["id"]]
    check("2d. журнал фиксирует попытку сопоставления для нового документа с основанием и изменениями",
          len(lk2) >= 1 and lk2[0]["basis"] == "ARTICLE_EXACT"
          and (lk2[0].get("detail") or {}).get("changes", {}).get("quantity") is not None,
          json.dumps(lk2[:1], ensure_ascii=False)[:300])
    clars2 = api.data("GET", f"/rfqs/{rfq1['id']}/clarifications")
    cl_open2 = next(c for c in clars2 if c["id"] == cl_open["id"])
    check("2e. уточнение не отвязано при обновлении строки по артикулу (связь цела)",
          cl_open2["requirement_id"] == r_art["id"])
    cl_ans2 = next(c for c in clars2 if c["id"] == cl_ans["id"])
    check("6b. после обновления документа прежние ответы и авторы доступны",
          len(cl_ans2["answers_history"]) == 1 and bool(cl_ans2["answers_history"][0]["answered_by"]))

    # ================================================================
    print("\n▶ 4-5, 7. Похожий текст не склеивается; неоднозначность без наследования ответа")
    rfq2 = api.data("POST", "/rfqs", {"title": f"{TAG} RFQ похожие строки", "client_id": client["id"]})
    upload_rfq_doc(api, rfq2["id"], [
        ("SHD-2", "Щит управления ШРН-Э", 2),
        ("SHD-2P", "Щит управления ШРН-ЭП", 1),
    ])
    reqs_sim = wait_requirements(api, rfq2["id"], 2)
    check("4a. два разных требования с похожим текстом остаются двумя строками",
          len(reqs_sim) == 2 and len({r["name"] for r in reqs_sim}) == 2)

    rfq3 = api.data("POST", "/rfqs", {"title": f"{TAG} RFQ неоднозначность", "client_id": client["id"]})
    upload_rfq_doc(api, rfq3["id"], [(None, "Тепловая завеса ТЗ", 2)], sheet_title="Лист1")
    reqs_am = wait_requirements(api, rfq3["id"], 1)
    old_am = reqs_am[0]
    classify(api, rfq3["id"], old_am["id"], "MANDATORY", "по ТЗ клиента")
    cl_am = api.data("POST", f"/rfqs/{rfq3['id']}/clarifications",
                     {"question": "Какая мощность завесы?", "requirement_id": old_am["id"]})
    api.data("POST", f"/rfqs/clarifications/{cl_am['id']}/action", {"action": "APPROVE"})
    api.data("POST", f"/rfqs/clarifications/{cl_am['id']}/action", {"action": "SEND"})
    # документ изменился существенно: другой лист, объём вырос — устойчивого
    # признака (артикул/фрагмент) нет, полное совпадение кортежа тоже
    upload_rfq_doc(api, rfq3["id"], [(None, "Тепловая завеса ТЗ", 5)], sheet_title="Лист2")
    reqs_am2 = wait_requirements(api, rfq3["id"], 2)
    new_am = next(r for r in reqs_am2 if r["id"] != old_am["id"])
    old_am2 = next(r for r in reqs_am2 if r["id"] == old_am["id"])
    check("5a. неоднозначная строка: создано новое требование, прежнее осталось доступным (SUPERSEDED)",
          old_am2["status"] == "SUPERSEDED", f"статус={old_am2['status']}")
    pending = links_of(api, rfq3["id"], status="NEEDS_REVIEW")
    lk_am = next((l for l in pending if l["old_requirement_id"] == old_am["id"]
                  and l["new_requirement_id"] == new_am["id"]), None)
    check("5b. связь помечена NAME_SIMILARITY_CANDIDATE и требует ручной проверки",
          bool(lk_am) and lk_am["basis"] == "NAME_SIMILARITY_CANDIDATE"
          and lk_am["status"] == "NEEDS_REVIEW",
          json.dumps(pending, ensure_ascii=False)[:300])
    clars_am = api.data("GET", f"/rfqs/{rfq3['id']}/clarifications")
    cl_am2 = next(c for c in clars_am if c["id"] == cl_am["id"])
    check("5c. ответ клиента НЕ перенесён на новое требование (вопрос остался на прежнем)",
          cl_am2["requirement_id"] == old_am["id"] and cl_am2["status"] == "SENT")
    new_am_full = next(r for r in reqs_am2 if r["id"] == new_am["id"])
    check("5d. новое требование без уточнений и без классификации (ничего не унаследовано)",
          new_am_full["open_clarifications"] == 0 and new_am_full["requirement_class"] is None)
    check("7a. открытый вопрос не закрыт повторным извлечением (статус SENT)",
          cl_am2["status"] == "SENT")
    check("13a. классификация не назначена автоматически ни одному требованию",
          all(r["requirement_class"] in (None, "MANDATORY") for r in reqs_am2)
          and new_am_full["requirement_class"] is None
          and old_am2["requirement_class"] == "MANDATORY")

    # --- 8, 20, 21. покрытие после изменения связей; SUPERSEDED доступен; CONFIRM/REJECT
    print("\n▶ 8, 20-21. Пересчёт покрытия; проверка неоднозначных связей")
    quote_am, ver_am = make_linked_quote(api, client["id"], rfq3["id"], f"{TAG} КП-AM", [
        {"requirement_id": old_am["id"], "description": "Тепловая завеса (связь со старой строкой)",
         "quantity": 2, "unit": "шт", "cost_price": 5000, "markup_percent": 20}])
    cov_am = api.data("GET", f"/quote-versions/{ver_am['version_id']}/coverage")
    old_cov = next(r for r in cov_am["requirements"] if r["requirement_id"] == old_am["id"])
    check("8a. непотверждённая связь → отдельное состояние NEEDS_MANUAL_MATCH, покрытие не утверждается",
          old_cov["coverage"] == "NEEDS_MANUAL_MATCH"
          and "не подтверждена" in old_cov["explanation"],
          json.dumps(old_cov, ensure_ascii=False)[:300])
    check("8b. обязательное требование с NEEDS_MANUAL_MATCH попадает в непокрытые чеклиста",
          cov_am["summary"]["mandatory_uncovered"] == 1
          and cov_am["summary"]["uncovered_mandatory"][0]["coverage"] == "NEEDS_MANUAL_MATCH")

    # REJECT списания (другой сценарий SUPERSEDED_NO_COUNTERPART): на rfq4
    rfq4 = api.data("POST", "/rfqs", {"title": f"{TAG} RFQ строка удалена", "client_id": client["id"]})
    upload_rfq_doc(api, rfq4["id"], [("ART-500", "Реле давления РД", 1),
                                     (None, "Манометр МП", 2)])
    reqs_r4 = wait_requirements(api, rfq4["id"], 2)
    mano = next(r for r in reqs_r4 if r["name"] == "Манометр МП")
    upload_rfq_doc(api, rfq4["id"], [("ART-500", "Реле давления РД", 1)])  # строка удалена из документа
    reqs_r4b = wait_until(lambda: (rows if (rows := reqs_of(api, rfq4["id"]))
                                   and next((r for r in rows if r["id"] == mano["id"]), {}).get("status") == "SUPERSEDED"
                                   else None),
                          "списание строки, отсутствующей в повторном извлечении")
    mano2 = next(r for r in reqs_r4b if r["id"] == mano["id"])
    check("20a. строка, исчезнувшая из документа: требование осталось доступным (SUPERSEDED, не удалено)",
          mano2["status"] == "SUPERSEDED")
    nc = links_of(api, rfq4["id"], status="NEEDS_REVIEW")
    lk_nc = next(l for l in nc if l["old_requirement_id"] == mano["id"]
                 and l["decision"] == "SUPERSEDED_NO_COUNTERPART")
    st_rej, body_rej = api.try_req("POST", f"/rfqs/extract-links/{lk_nc['id']}/review",
                                   {"action": "REJECT", "note": "строка нужна — ошибка разбора"})
    check("20b. REJECT связи SUPERSEDED_NO_COUNTERPART отклоняет списание и возвращает требование в работу",
          st_rej == 200 and body_rej["data"]["status"] == "REJECTED"
          and any(m.endswith(":EXTRACTED") for m in body_rej["data"]["moved"]),
          f"{st_rej} {str(body_rej)[:200]}")
    mano3 = next(r for r in reqs_of(api, rfq4["id"]) if r["id"] == mano["id"])
    check("20c. после REJECT требование возвращено в работу (SUPERSEDED → EXTRACTED)",
          mano3["status"] == "EXTRACTED")

    # CONFIRM неоднозначной связи: уточнение и классификация переезжают
    st_conf, body_conf = api.try_req("POST", f"/rfqs/extract-links/{lk_am['id']}/review",
                                     {"action": "CONFIRM", "note": "клиент подтвердил: та же строка"})
    check("21a. CONFIRM неоднозначной связи выполняется с аудитом",
          st_conf == 200 and body_conf["data"]["status"] == "CONFIRMED", f"{st_conf} {str(body_conf)[:200]}")
    clars_am3 = api.data("GET", f"/rfqs/{rfq3['id']}/clarifications")
    cl_am3 = next(c for c in clars_am3 if c["id"] == cl_am["id"])
    check("21b. после подтверждения связи открытый вопрос закреплён за новым требованием",
          cl_am3["requirement_id"] == new_am["id"])
    new_am3 = next(r for r in reqs_of(api, rfq3["id"]) if r["id"] == new_am["id"])
    check("21c. классификация человека перенесена на новое требование",
          new_am3["requirement_class"] == "MANDATORY")
    cov_am2 = api.data("GET", f"/quote-versions/{ver_am['version_id']}/coverage")
    new_cov = next(r for r in cov_am2["requirements"] if r["requirement_id"] == new_am["id"])
    check("8c. покрытие пересчитано: новое обязательное — PENDING_CLARIFICATION (вопрос переехал с подтверждённой связью), старое больше не обязательное",
          new_cov["coverage"] == "PENDING_CLARIFICATION"
          and cov_am2["summary"]["mandatory_total"] == 1
          and cov_am2["summary"]["mandatory_pending_clarification"] == 1
          and cov_am2["summary"]["mandatory_uncovered"] == 0,
          json.dumps(cov_am2["summary"], ensure_ascii=False)[:300])
    audit_link = api.data("GET", f"/rfqs/{rfq3['id']}/extract-links")
    conf_row = next(l for l in audit_link if l["id"] == lk_am["id"])
    check("21d. журнал хранит исход связи: NEEDS_REVIEW → CONFIRMED (без перезаписи истории)",
          conf_row["status"] == "CONFIRMED" and bool(conf_row["reviewed_at"]))
    st_dup, _ = api.try_req("POST", f"/rfqs/extract-links/{lk_am['id']}/review", {"action": "REJECT"})
    check("21e. повторная проверка обработанной связи невозможна (409, история не перезаписывается)",
          st_dup == 409, f"получено {st_dup}")

    # ================================================================
    print("\n▶ 10-12. Политика готовности КП: WARN (по умолчанию), BLOCK, CONTROLLED_OVERRIDE")
    # КП с непокрытым обязательным требованием: rfq5
    rfq5 = api.data("POST", "/rfqs", {"title": f"{TAG} RFQ политика", "client_id": client["id"]})
    upload_rfq_doc(api, rfq5["id"], [("ART-700", "Привод частотный ПЧ", 2),
                                     ("ART-701", "Пускатель ПМ", 1)])
    reqs5 = wait_requirements(api, rfq5["id"], 2)
    m1, m2 = reqs5
    classify(api, rfq5["id"], m1["id"], "MANDATORY")
    classify(api, rfq5["id"], m2["id"], "MANDATORY")
    quote5, ver5 = make_linked_quote(api, client["id"], rfq5["id"], f"{TAG} КП-политика", [
        {"requirement_id": m1["id"], "description": "Привод частотный ПЧ",
         "quantity": 2, "unit": "шт", "cost_price": 10000, "markup_percent": 30}])
    # ACC-T4 (финальная приёмка): гейт полос согласования (ТЗ 10.26, W2-4) требует
    # для полосы MANAGER решения согласования — прямой APPROVED запрещён (409).
    # Инвариант среза не меняется: здесь проверяется политика готовности КП,
    # а не обход согласования, поэтому КП переводится в APPROVED легальным путём.
    api.data("POST", f"/quotes/{quote5['id']}/transition", {"to_status": "CALCULATED"})
    api.data("POST", f"/quotes/{quote5['id']}/transition", {"to_status": "MARGIN_CHECK"})
    st_dir, body_dir = api.try_req("POST", f"/quotes/{quote5['id']}/transition",
                                   {"to_status": "APPROVED"})
    if st_dir != 200:
        assert st_dir == 409, f"неожиданный ответ прямого APPROVED: {st_dir} {body_dir}"
        api.data("POST", f"/quotes/{quote5['id']}/submit-approval",
                 {"reason": "ACC-T4: легальный путь полосы MANAGER"})
        approvals5 = api.data("GET", "/approval-requests")
        approval5 = next(a for a in approvals5
                         if a.get("entity_id") == quote5["id"] and a.get("status") != "REJECTED")
        api.data("POST", f"/approval-requests/{approval5['id']}/approve",
                 {"decision": "APPROVE"})

    readiness = api.data("GET", f"/quotes/{quote5['id']}/send-readiness")
    check("10a. оценка готовности доступна: режим по умолчанию WARN (источник default)",
          readiness["mode"] == "WARN" and readiness["policy"]["source"] == "default",
          json.dumps(readiness["policy"], ensure_ascii=False))
    check("10b. оценка перечисляет все категории замечаний с источниками и основаниями",
          {r["code"] for r in readiness["remarks"]} == {
              "uncovered_mandatory", "partial_covered", "open_clarifications",
              "unconfirmed_extract_links", "conflicts", "assumptions", "exclusions"}
          and all(r["source"] and r["basis"] for r in readiness["remarks"]))
    check("10c. WARN не блокирует: would_block=False, отправка разрешена (прежнее поведение)",
          readiness["would_block"] is False and readiness["result"] in ("WARN", "OK"))
    cl5 = api.data("GET", f"/quotes/{quote5['id']}/send-checklist")
    cov_item = next(i for i in cl5["items"] if i["code"] == "requirement_coverage")
    check("10d. чеклист в режиме WARN: покрытие — предупреждение, не блокер (совместимость)",
          cov_item["status"] == "WARN" and cov_item["blocker"] is False and cl5["result"] == "PASSED",
          json.dumps(cov_item, ensure_ascii=False)[:200])
    sent = api.data("POST", f"/quotes/{quote5['id']}/send", {"recipient": "client@example.com",
                                                             "message": "Направляем КП"})
    check("10e. отправка КП с непокрытым обязательным требованием проходит в режиме WARN",
          bool(sent), json.dumps(sent, ensure_ascii=False)[:200])

    # --- BLOCK: только по явной настройке организации (свежее КП, без переходов) ---
    api.data("PATCH", "/organization", {"settings": {"quote_readiness_policy": "BLOCK"}})
    quote5b, _vb = make_linked_quote(api, client["id"], rfq5["id"], f"{TAG} КП-BLOCK", [
        {"requirement_id": m1["id"], "description": "Привод частотный ПЧ",
         "quantity": 2, "unit": "шт", "cost_price": 10000, "markup_percent": 30}])
    readiness_b = api.data("GET", f"/quotes/{quote5b['id']}/send-readiness")
    check("11a. режим BLOCK активируется только явной настройкой организации",
          readiness_b["mode"] == "BLOCK" and readiness_b["policy"]["source"] == "org_settings")
    check("11b. в режиме BLOCK would_block=True при непокрытых обязательных",
          readiness_b["would_block"] is True
          and "uncovered_mandatory" in readiness_b["blocking_conditions"])
    st_blk, body_blk = api.try_req("POST", f"/quotes/{quote5b['id']}/send",
                                   {"recipient": "client@example.com", "message": "Направляем КП"})
    check("11c. отправка в режиме BLOCK с непокрытыми обязательными → 409 BUSINESS_RULE_BLOCKED",
          st_blk == 409, f"{st_blk} {str(body_blk)[:200]}")
    # полное покрытие снимает блокировку (нет сверхблокировки)
    api.data("POST", f"/quotes/{quote5b['id']}/versions", {"items": [
        {"requirement_id": m1["id"], "description": "Привод частотный ПЧ",
         "quantity": 2, "unit": "шт", "cost_price": 10000, "markup_percent": 30},
        {"requirement_id": m2["id"], "description": "Пускатель ПМ",
         "quantity": 1, "unit": "шт", "cost_price": 2000, "markup_percent": 30},
    ], "change_note": "добавлена недостающая позиция"})
    readiness_ok = api.data("GET", f"/quotes/{quote5b['id']}/send-readiness")
    check("11d. BLOCK не срабатывает при полном покрытии (блокировка только по утверждённому условию)",
          readiness_ok["would_block"] is False and readiness_ok["summary"]["mandatory_uncovered"] == 0)
    sent_ok = api.data("POST", f"/quotes/{quote5b['id']}/send", {"recipient": "client@example.com",
                                                                 "message": "Направляем КП"})
    check("11e. полное покрытие: отправка в режиме BLOCK проходит", bool(sent_ok))

    # --- CONTROLLED_OVERRIDE: право + причина + аудит (свежее КП) ---
    api.data("PATCH", "/organization", {"settings": {"quote_readiness_policy": "CONTROLLED_OVERRIDE"}})
    quote5c, _vc = make_linked_quote(api, client["id"], rfq5["id"], f"{TAG} КП-override", [
        {"requirement_id": m1["id"], "description": "Привод частотный ПЧ",
         "quantity": 2, "unit": "шт", "cost_price": 10000, "markup_percent": 30}])
    readiness_o = api.data("GET", f"/quotes/{quote5c['id']}/send-readiness")
    check("12a. CONTROLLED_OVERRIDE: блокирующее условие распознано",
          readiness_o["mode"] == "CONTROLLED_OVERRIDE" and readiness_o["would_block"] is True)
    st_no, body_no = api.try_req("POST", f"/quotes/{quote5c['id']}/readiness-override",
                                 {"reason": "клиент согласовал поставку ПМ отдельным этапом",
                                  "financial_impact": "минимальное",
                                  "justification": "письмо клиента от сегодня в деле RFQ",
                                  "confirm": False})
    check("12b. без явного подтверждения (confirm=true) исключение отклоняется (422)",
          st_no == 422, f"{st_no} {str(body_no)[:200]}")
    st_nr, body_nr = api.try_req("POST", f"/quotes/{quote5c['id']}/readiness-override",
                                 {"reason": "ок", "financial_impact": "минимальное",
                                  "justification": "письмо клиента в деле RFQ", "confirm": True})
    check("12c. без содержательной причины исключение отклоняется (422)",
          st_nr == 422, f"{st_nr} {str(body_nr)[:200]}")
    st_ov, body_ov = api.try_req("POST", f"/quotes/{quote5c['id']}/readiness-override",
                                 {"reason": "клиент согласовал поставку ПМ отдельным этапом",
                                  "financial_impact": "минимальное: ПМ закрывается доп. соглашением",
                                  "justification": "письмо клиента в деле RFQ; решение руководителя проекта",
                                  "confirm": True})
    check("12d. CONTROLLED_OVERRIDE с полным набором: исключение создано",
          st_ov == 200 and body_ov["data"]["result"] == "EXECUTED"
          and body_ov["data"]["violation_type"] == "REQUIREMENT_COVERAGE_INCOMPLETE",
          f"{st_ov} {str(body_ov)[:300]}")
    readiness_o2 = api.data("GET", f"/quotes/{quote5c['id']}/send-readiness")
    check("12e. после исключения would_block=False, нарушение остаётся видимым (не стирается)",
          readiness_o2["would_block"] is False and readiness_o2["result"] == "OVERRIDDEN"
          and readiness_o2["summary"]["mandatory_uncovered"] == 1)
    cl_o = api.data("GET", f"/quotes/{quote5c['id']}/send-checklist")
    cov_o = next(i for i in cl_o["items"] if i["code"] == "requirement_coverage")
    check("12f. чеклист показывает контролируемое исключение с причиной (WARN, не блокер)",
          cov_o["status"] == "WARN" and "исключение" in cov_o["detail"],
          json.dumps(cov_o, ensure_ascii=False)[:250])
    sent_o = api.data("POST", f"/quotes/{quote5c['id']}/send", {"recipient": "client@example.com",
                                                               "message": "Направляем КП"})
    check("12g. отправка с действующим контролируемым исключением проходит", bool(sent_o))
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        ov_rows = con.execute(
            "SELECT COUNT(*) FROM override_records WHERE violation_type='REQUIREMENT_COVERAGE_INCOMPLETE' "
            "AND result='EXECUTED'").fetchone()[0]
        audit_ov = con.execute(
            "SELECT COUNT(*) FROM audit_logs WHERE action='READINESS_OVERRIDE'").fetchone()[0]
    finally:
        con.close()
    check("12h. audit trail исключения: override_records + audit_logs (READINESS_OVERRIDE)",
          ov_rows >= 1 and audit_ov >= 1, f"overrides={ov_rows}, audits={audit_ov}")

    # --- 22. override привязан к версии: новая версия аннулирует его действие ---
    api.data("POST", f"/quotes/{quote5c['id']}/versions", {"items": [
        {"requirement_id": m1["id"], "description": "Привод частотный ПЧ",
         "quantity": 2, "unit": "шт", "cost_price": 10000, "markup_percent": 30},
    ], "change_note": "повторный выпуск без ПМ"})
    readiness_v2 = api.data("GET", f"/quotes/{quote5c['id']}/send-readiness")
    check("22a. новая версия КП: прежний override не наследуется — блокирующее условие снова активно",
          readiness_v2["would_block"] is True and readiness_v2["override"] is None,
          json.dumps(readiness_v2["override"], ensure_ascii=False))
    api.data("PATCH", "/organization", {"settings": {"quote_readiness_policy": "WARN"}})

    # ================================================================
    print("\n▶ 14. Tenant isolation; 15. чистота GET")
    # вторая организация
    saved_headers = dict(api.http.headers)
    register(api, f"{TAG}-b@rh2.example.com", f"{TAG} Org B")
    st_iso1, _ = api.try_req("GET", f"/rfqs/{rfq1['id']}/extract-links")
    st_iso2, _ = api.try_req("GET", f"/rfqs/{rfq1['id']}/requirements")
    st_iso3, _ = api.try_req("GET", f"/quotes/{quote5['id']}/send-readiness")
    st_iso4, _ = api.try_req("POST", f"/rfqs/extract-links/{lk_am['id']}/review", {"action": "CONFIRM"})
    check("14a. чужая организация не видит RFQ/связи/КП (404)",
          st_iso1 == 404 and st_iso2 == 404 and st_iso3 == 404, f"{st_iso1}/{st_iso2}/{st_iso3}")
    check("14b. изменение связи чужой организации невозможно (404, объект не существует для тенанта)",
          st_iso4 == 404, f"получено {st_iso4}")
    api.http.headers.clear()
    api.http.headers.update(saved_headers)

    wait_quiescent(db_path, api.http, HEALTH_ROOT)
    before = db_counts(db_path)
    api.data("GET", f"/rfqs/{rfq1['id']}/requirements")
    api.data("GET", f"/rfqs/{rfq1['id']}/extract-links")
    api.data("GET", f"/rfqs/{rfq1['id']}/clarifications")
    api.data("GET", f"/rfqs/{rfq1['id']}/requirements/traceability")
    api.data("GET", f"/quote-versions/{ver1['version_id']}/coverage")
    api.data("GET", f"/quotes/{quote5['id']}/send-checklist")
    api.data("GET", f"/quotes/{quote5['id']}/send-readiness")
    after = db_counts(db_path)
    diff = {k: (before[k], after[k]) for k in before if before[k] != after[k]}
    check("15a. 7 GET-запросов подряд не меняют ни одну таблицу (аудит/события/снимки/связи)",
          before == after, f"diff: {json.dumps(diff, ensure_ascii=False)}")

    # ================================================================
    print("\n▶ 16. Project Truth и Change Impact (живой прогон на этой же БД)")
    # Change Impact: CR по проекту создать нельзя без проекта — минимальная проверка API
    crs = api.data("GET", "/change-requests?page_size=1")
    check("16a. Change API отвечает (совместимость контура)", isinstance(crs, dict) or isinstance(crs, list))

    # --- 17-18, 9. вложенные изолированные регрессии ---
    print("\n▶ 9, 17-18. Вложенные регрессии: финансовый канон, P1-5 согласования версий, Truth")
    wait_quiescent(db_path, api.http, HEALTH_ROOT)
    for script in ("tests/regression_financial_canon.py",
                   "tests/e2e_p1_5_quote_approval_version.py",
                   "tests/regression_truth_persistence.py"):
        proc = subprocess.run([sys.executable, script], cwd=str(BACKEND_DIR),
                              capture_output=True, text=True, timeout=600)
        report_dir = os.environ.get("MC_SMOKE_REPORT")
        if report_dir:
            try:
                Path(report_dir).with_suffix(f".{Path(script).stem}.out").write_text(proc.stdout or "")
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
    print(f"RFQ HARDENING II regression · tag={TAG}")
    print(f"Изоляция: {'автономный isolated_backend' if STANDALONE else 'run_isolated.py контур'}")
    print("Рабочая БД и живой backend :3010 не используются.")
    if STANDALONE:
        with isolated_backend() as mc:
            os.environ["MC_SMOKE_BASE"] = mc.base
            os.environ["MC_DB_PATH"] = mc.db_path
            global HEALTH_ROOT
            HEALTH_ROOT = mc.health
            api = _bootstrap_api()
            register(api, f"{TAG}@rh2.example.com", f"{TAG} Org A")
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
        register(api, f"{TAG}@rh2.example.com", f"{TAG} Org A")
        run_suite(api, MC_DB)
    print("\n" + "=" * 72)
    for f in failures:
        print(f"  FAILED: {f}")
    print("=" * 72)
    print(f"ИТОГО RFQ HARDENING II: {'ВСЕ ПРОВЕРКИ PASSED' if not failures else f'FAILED={len(failures)}'}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
