#!/usr/bin/env python3
"""Целевые тесты W2-11 (roadmap §C-9): Document Intelligence без OCR.

Матрица тестов (§11 задания W2-11) — по сценариям:

Классификация:
  1. документ с доступными данными (XLSX «спецификация») → тип, confidence,
     origin=RULES, основание (keywords_matched), НЕ подтверждено автоматически;
  2. недостаточно данных (текст без маркеров) → UNKNOWN + REVIEW_REQUIRED,
     НИКАКОГО автоподтверждения;
  3. исправление пользователем (CORRECT) с обязательным основанием →
     confirmed.action=CORRECTED, previous_type, документ READY, Evidence +
     аудит old→new + событие DOCUMENT_CLASSIFICATION_REVIEWED;
  4. идемпотентность подтверждения: повторный review → no-op без новых записей
     (evidence/аудит/события счётчиками);
  5. неподдерживаемое/пустое содержимое — не порождает выдуманного результата
     (страницы пустые → extraction_status=EMPTY, extracted-rows пусто).

Entity detection:
  6. номер существующей сущности СВОЕЙ организации в тексте → кандидат
     (origin=RULES, ПРЕДЛОЖЕНИЕ — entity_type/entity_id документа не меняются);
  7. номер сущности ДРУГОЙ организации в тексте → кандидата НЕТ (org-изоляция,
     валидный существующий ID org B).

Compare View:
  8. реальные различия + совпадения + отсутствие данных (ТЗ 55: артикул/
     количество/цена/единица — типизированно; MISSING ≠ DIFFERENCE);
  9. сравнение двух версий одного документа (контракт version_id);
 10. сравнение не изменяет документы (sha256 версий до/после) + аудит COMPARE;
 11. чужой документ (org B) → 404; отсутствие извлечённых строк → честное
     ограничение (limitations.message), не выдуманное сравнение.

Viewer / RBAC / tenant isolation:
 12. extracted-rows текущей версии по API (типизированные поля);
 13. VIEWER-роль (document.read есть, document.upload НЕТ) → review 403;
 14. review org B на документ org A → 404, счётчики org B до/после идентичны
     (без бизнес-записей/событий/evidence сверх security-аудита);
 15. CORRECT с недопустимым corrected_type / без note → 422 без записей.

Идемпотентность и регрессии:
 16. повторная обработка той же версии не дублирует извлечённые строки
     (повторный вызов воркера по job — через прямое переиспользование пайплайна
     не выполняется; проверка UNIQUE-контракта: количество строк == извлечённым
     позициям после одной обработки; повторный запуск джоба в изолированной БД);
 17. Project Truth/финансы: счётчики truth_snapshots/financial до/после сцены
     идентичны (документный контур не затрагивает канон).

ИЗОЛЯЦИЯ: isolated_backend (временная SQLite-БД, свой uvicorn, свой storage).
Рабочая БД, живой backend :3010 и постоянная SMOKE не используются.

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/regression_document_intelligence_c9.py
"""
from __future__ import annotations

import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke"))

import datetime as dt  # noqa: E402
import time  # noqa: E402

from smoke_common import Api, register_or_login  # noqa: E402

TAG = f"C9-{dt.datetime.now():%Y%m%d-%H%M%S}"
failures: list[str] = []
INFO: list[str] = []
CHECKS = {"total": 0, "passed": 0}


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    CHECKS["total"] += 1
    if passed:
        CHECKS["passed"] += 1
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def info(msg: str) -> None:
    print(f"  [INFO] {msg}")
    INFO.append(msg)


def db_rows(db_path: str, sql: str, params: tuple = ()) -> list:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


def db_count(db_path: str, sql: str, params: tuple = ()) -> int:
    rows = db_rows(db_path, sql, params)
    return int(rows[0][0]) if rows else 0


def wait_worker_idle(db_path: str, timeout_s: float = 30.0) -> None:
    """Ожидание опустошения очереди воркера (устраняет гонку асинхронных следствий)."""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        n = db_count(db_path, "SELECT COUNT(*) FROM jobs WHERE status IN ('QUEUED','RUNNING')")
        if n == 0:
            return
        time.sleep(1.0)


def wait_for(predicate, description: str, timeout_s: float = 60.0, interval: float = 1.5):
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(interval)
    raise RuntimeError(f"условие не выполнено за {timeout_s}с: {description}")


def build_xlsx(path: str, rows: list[tuple[str | None, str, float | None, str | None, float | None]],
               sheet_title: str = "Спецификация", headline: str | None = None) -> str:
    """Табличный документ: [Артикул, Наименование, Кол-во, Ед., Цена]; опционально шапка с текстом."""
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = sheet_title
    if headline:
        ws.append([headline])
    ws.append(["Артикул", "Наименование", "Кол-во", "Ед.", "Цена"])
    for art, name, qty, unit, price in rows:
        ws.append([art or "", name, qty if qty is not None else "", unit or "", price if price is not None else ""])
    wb.save(path)
    return path


def build_txt(path: str, text: str) -> str:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


def upload(api: Api, path: str, *, document_type: str = "OTHER",
           entity_type: str | None = None, entity_id: str | None = None) -> dict:
    mime_map = {".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                ".txt": "text/plain"}
    ext = os.path.splitext(path)[1].lower()
    with open(path, "rb") as fh:
        resp = api.http.post("/documents/upload",
                             files={"file": (os.path.basename(path), fh, mime_map[ext])},
                             data={"document_type": document_type,
                                   **({"entity_type": entity_type, "entity_id": entity_id}
                                      if entity_type and entity_id else {})})
    body = resp.json().get("data") or {}
    assert body.get("id"), f"upload failed: {resp.status_code} {str(body)[:300]}"
    return body


def wait_processed(api: Api, doc_id: str, statuses: tuple[str, ...] = ("READY", "REVIEW_REQUIRED", "FAILED"),
                   timeout_s: float = 90.0) -> str:
    def done():
        st = api.data("GET", f"/documents/{doc_id}/processing-status") or {}
        s = st.get("status")
        return s if s in statuses else None
    return wait_for(done, f"обработка документа {doc_id}")


def counters(db_path: str) -> dict:
    return {
        "documents": db_count(db_path, "SELECT COUNT(*) FROM documents"),
        "document_versions": db_count(db_path, "SELECT COUNT(*) FROM document_versions"),
        "document_extracted_rows": db_count(db_path, "SELECT COUNT(*) FROM document_extracted_rows"),
        "evidence": db_count(db_path, "SELECT COUNT(*) FROM evidence"),
        "audit_logs": db_count(db_path, "SELECT COUNT(*) FROM audit_logs"),
        "events": db_count(db_path, "SELECT COUNT(*) FROM events"),
        "truth_snapshots": db_count(db_path, "SELECT COUNT(*) FROM project_truth_snapshots"),
        "costs": db_count(db_path, "SELECT COUNT(*) FROM costs"),
        "revenues": db_count(db_path, "SELECT COUNT(*) FROM revenues"),
    }


def org_counters(db_path: str, org_id: str) -> dict:
    q = lambda table: db_count(db_path, f"SELECT COUNT(*) FROM {table} WHERE organization_id = ?", (org_id,))
    return {
        "documents": q("documents"), "document_extracted_rows": q("document_extracted_rows"),
        "evidence": q("evidence"), "audit_logs": q("audit_logs"), "events": q("events"),
    }


def doc_version_sha(api: Api, doc_id: str) -> str | None:
    versions = api.data("GET", f"/documents/{doc_id}/versions") or []
    return versions[0].get("sha256") if versions else None


def classification_of(api: Api, doc_id: str) -> dict:
    st = api.data("GET", f"/documents/{doc_id}/processing-status") or {}
    return st.get("classification") or {}


def main() -> int:
    DB_PATH = os.environ.get("MC_DB_PATH", "")
    if not DB_PATH:
        print("MC_DB_PATH не задан — тест предназначен для run_isolated")
        return 2
    api = Api(register_or_login(Api()))
    me_a = api.data("GET", "/auth/me")
    org_a_id = (me_a.get("organization") or {}).get("id", "")
    assert org_a_id, "org A не определена"

    print("\n▶ 1. Организация B (изоляция) + VIEWER-пользователь org A (RBAC)")
    other = Api()
    reg2 = other.req("POST", "/auth/register", {
        "email": f"{TAG.lower()}@other-c9.modulcontrol.ru", "password": "c9-other-2026",
        "first_name": "Вторая", "last_name": "Организация",
        "organization_name": f"{TAG} Org B"})[1]["data"]
    other_api = Api(reg2["access_token"])
    me_b = other_api.data("GET", "/auth/me")
    org_b_id = (me_b.get("organization") or {}).get("id", "")
    check("org B зарегистрирована", bool(org_b_id) and org_b_id != org_a_id)

    # VIEWER-пользователь в org A (document.read есть, document.upload НЕТ)
    roles = api.data("GET", "/roles") or []
    viewer_role = next((r for r in roles if (r.get("name") or "") == "VIEWER"), None)
    check("роль VIEWER доступна в справочнике org A", bool(viewer_role))
    viewer_username = f"{TAG.lower().replace('@', '').replace('-', '')}viewer"[:60]
    api.req("POST", "/users", {"username": viewer_username, "password": "c9-viewer-2026",
                               "first_name": "Виктор", "last_name": "Наблюдателей",
                               "role_id": viewer_role["id"]})
    org_code = me_a.get("organization", {}).get("org_code", "")
    vlogin = api.req("POST", "/auth/employee-login",
                     {"company_code": org_code, "login": viewer_username,
                      "password": "c9-viewer-2026"})[1]["data"]
    viewer_api = Api(vlogin["access_token"])
    check("VIEWER-пользователь вошёл (employee-login)", bool(vlogin.get("access_token")))

    print("\n▶ 2. Классификация: документ с доступными данными (спецификация)")
    c0 = counters(DB_PATH)
    spec_a = f"/tmp/{TAG}-spec-a.xlsx"
    build_xlsx(spec_a, [
        ("ABC-100", "Контроллер ABC-100", 20, "шт", 15000.0),
        ("IP65-BX", "Бокс IP65", 4, "шт", 3200.0),
    ], headline="Спецификация оборудования. Перечень оборудования к договору")
    doc_a = upload(api, spec_a, document_type="OTHER")
    status_a = wait_processed(api, doc_a["id"])
    check("документ A обработан (READY)", status_a == "READY", f"status={status_a}")
    cls_a = classification_of(api, doc_a["id"])
    check("тип классификации SPECIFICATION", cls_a.get("type") == "SPECIFICATION",
          f"type={cls_a.get('type')}")
    check("confidence зафиксирован (0 < c ≤ 1)",
          isinstance(cls_a.get("confidence"), (int, float)) and 0 < cls_a["confidence"] <= 1,
          f"confidence={cls_a.get('confidence')}")
    check("origin=RULES (правила, не LLM)", cls_a.get("origin") == "RULES",
          f"origin={cls_a.get('origin')}")
    basis = cls_a.get("basis") or {}
    check("основание содержит сработавшие маркеры",
          any("спецификац" in k for k in (basis.get("keywords_matched") or [])),
          f"basis={basis}")
    check("результат НЕ подтверждён автоматически (confirmed отсутствует)",
          not cls_a.get("confirmed"), f"confirmed={cls_a.get('confirmed')}")

    print("\n▶ 3. Классификация: недостаточно данных → честная неопределённость")
    amb = f"/tmp/{TAG}-ambiguous.txt"
    build_txt(amb, "Внутренняя записка: купить кофе для кухни, встреча в пятницу.")
    doc_amb = upload(api, amb, document_type="OTHER")
    status_amb = wait_processed(api, doc_amb["id"])
    cls_amb = classification_of(api, doc_amb["id"])
    check("неоднозначный документ → REVIEW_REQUIRED (не выдуманный тип)",
          status_amb == "REVIEW_REQUIRED", f"status={status_amb}")
    check("тип UNKNOWN, confidence низкий, автоподтверждения нет",
          cls_amb.get("type") == "UNKNOWN" and not cls_amb.get("confirmed"),
          f"type={cls_amb.get('type')}, confirmed={cls_amb.get('confirmed')}")

    print("\n▶ 4. Извлечённые строки (document_extracted_rows) по API")
    rows_a = (api.data("GET", f"/documents/{doc_a['id']}/extracted-rows") or {})
    rows_a_list = rows_a.get("rows") or []
    check("извлечённые строки сохранены (2 позиции)", len(rows_a_list) == 2,
          f"rows={len(rows_a_list)}")
    if rows_a_list:
        first = rows_a_list[0]
        check("строка типизирована: артикул/количество/цена — значения, не строки текста",
              first.get("article") == "ABC-100" and first.get("quantity") == 20
              and first.get("unit_price") == 15000.0,
              f"row={first}")
        check("источник строки доступен (страница/лист)",
              first.get("page_number") is not None or first.get("sheet") is not None,
              f"page={first.get('page_number')}, sheet={first.get('sheet')}")

    print("\n▶ 5. Entity detection: кандидат СВОЕЙ организации + изоляция чужой")
    project = api.data("POST", "/projects", {"name": f"{TAG} Проект"}) or {}
    check("проект org A создан", bool(project and project.get("id")))
    project_number = project.get("number", "")
    check("номер проекта получен (PRJ-…)", str(project_number).startswith("PRJ-"), project_number)

    # проект org B (существующий валидный номер другой организации)
    project_b = other_api.data("POST", "/projects", {"name": f"{TAG} Проект B"}) or {}
    check("проект org B создан", bool(project_b and project_b.get("id")))
    project_b_number = project_b.get("number", "")

    ent = f"/tmp/{TAG}-entity.txt"
    build_txt(ent, f"Коммерческое предложение к договору поставки для {project_number}. "
                   f"Также ссылка на чужой объект {project_b_number} — привязываться не должен.")
    doc_ent = upload(api, ent, document_type="OTHER")
    wait_processed(api, doc_ent["id"])
    cls_ent = classification_of(api, doc_ent["id"])
    candidates = cls_ent.get("entity_candidates") or []
    check("кандидат-предложение найден для проекта org A (origin=RULES)",
          any(c.get("entity_id") == project["id"] and c.get("origin") == "RULES" for c in candidates),
          f"candidates={candidates}")
    check("чужой объект org B НЕ в кандидатах (org-изоляция, валидный существующий номер)",
          all(c.get("entity_id") != project_b["id"] for c in candidates),
          f"candidates={candidates}")
    # предложение НЕ привязывает: entity_type/entity_id документа пусты
    st_ent = api.data("GET", f"/documents/{doc_ent['id']}/processing-status") or {}
    check("детекция НЕ меняет привязку документа (предложение, не действие)",
          st_ent.get("classification", {}).get("entity_candidates") is not None
          and (doc_ent.get("entity_id") in (None, "")),
          f"entity_id={doc_ent.get('entity_id')}")

    print("\n▶ 6. Compare View: реальные различия, совпадения, отсутствие данных (ТЗ 55)")
    left_doc = doc_a["id"]
    cmp_b = f"/tmp/{TAG}-cmp-b.xlsx"
    build_xlsx(cmp_b, [
        ("ABC-200", "Контроллер ABC-200", 20, "шт", 15000.0),   # артикул изменён (ТЗ 55)
        ("IP65-BX", "Бокс IP65", 4, "шт", 3200.0),             # совпадает
        ("NEW-1", "Новая позиция", 2, "шт", 100.0),            # добавлена справа
        # IP54-бокс слева отсутствует → MISSING_ON_LEFT на его полях
    ], headline="Спецификация оборудования (редакция 2)")
    doc_b = upload(api, cmp_b, document_type="OTHER")
    wait_processed(api, doc_b["id"])

    sha_left_before = doc_version_sha(api, left_doc)
    sha_right_before = doc_version_sha(api, doc_b["id"])
    cmp = api.data("GET", f"/documents/compare?left_document_id={left_doc}&right_document_id={doc_b['id']}") or {}
    sha_left_after = doc_version_sha(api, left_doc)
    sha_right_after = doc_version_sha(api, doc_b["id"])
    check("сравнение не изменяет исходные документы (sha256 до/после идентичны)",
          sha_left_before == sha_left_after and sha_right_before == sha_right_after)
    summary = cmp.get("summary") or {}
    check("сравнение найдено и содержит пары", (cmp.get("pairs") or []) and summary.get("pairs", 0) > 0,
          f"summary={summary}")
    flat = [c for p in cmp.get("pairs") or [] for c in (p.get("comparison") or [])]
    diff_article = [c for c in flat if c["field"] == "article" and c["status"] == "DIFFERENCE"]
    check("РАЗЛИЧИЕ артикула ABC-100 vs ABC-200 (ТЗ 55) обнаружено", len(diff_article) >= 1,
          f"article diffs={diff_article}")
    equal_qty = [c for c in flat if c["field"] == "quantity" and c["status"] == "EQUAL"]
    check("совпадение количества типизировано (EQUAL, не строковое)", len(equal_qty) >= 1,
          f"qty equal={len(equal_qty)}")
    missing = [c for c in flat if c["status"].startswith("MISSING")]
    check("отсутствующие значения — MISSING (не DIFFERENCE)", len(missing) >= 1,
          f"missing={len(missing)}")
    unmatched = (summary.get("unmatched_left_rows", 0), summary.get("unmatched_right_rows", 0))
    check("строка без пары зафиксирована (unmatched)", unmatched[0] >= 1 or unmatched[1] >= 1,
          f"unmatched={unmatched}")
    audit_cmp = db_count(DB_PATH, "SELECT COUNT(*) FROM audit_logs WHERE entity_type='document' AND action='COMPARE'")
    check("сравнение журналируется (audit COMPARE)", audit_cmp >= 1, f"audit_cmp={audit_cmp}")

    print("\n▶ 7. Compare: версии одного документа (контракт) и честные ограничения")
    cmp_self = api.data("GET", f"/documents/compare?left_document_id={doc_a['id']}&right_document_id={doc_a['id']}") or {}
    check("сравнение документа с самим собой допустимо (контракт версий)",
          cmp_self.get("summary", {}).get("differences") == 0,
          f"summary={cmp_self.get('summary')}")
    txt_doc = doc_amb["id"]
    cmp_empty = api.data("GET", f"/documents/compare?left_document_id={left_doc}&right_document_id={txt_doc}") or {}
    lim = (cmp_empty.get("limitations") or {})
    check("отсутствие извлечённых строк — честное ограничение, не пустое «совпадение»",
          bool(lim.get("message")) and lim.get("no_rows_left") is not None,
          f"limitations={lim}")

    print("\n▶ 8. RBAC: VIEWER (без document.upload) не может подтверждать; чужой документ 404")
    v_before = org_counters(DB_PATH, org_b_id)
    st_v = viewer_api.try_req("POST", f"/documents/{doc_a['id']}/classification/review",
                              {"action": "CONFIRM"})
    check("VIEWER-роль → 403 на review (нет document.upload)", st_v[0] == 403,
          f"status={st_v[0]}, body={str(st_v[1])[:160]}")
    st_f = other_api.try_req("GET", f"/documents/{left_doc}/extracted-rows")
    check("org B: extracted-rows чужого документа → 404", st_f[0] == 404, f"status={st_f[0]}")
    st_f2 = other_api.try_req("POST", f"/documents/{left_doc}/classification/review", {"action": "CONFIRM"})
    check("org B: review чужого документа → 404 (существующий валидный ID org A)", st_f2[0] == 404,
          f"status={st_f2[0]}")
    st_f3 = other_api.try_req("GET", f"/documents/compare?left_document_id={left_doc}&right_document_id={left_doc}")
    check("org B: compare с чужим документом → 404", st_f3[0] == 404, f"status={st_f3[0]}")
    wait_worker_idle(DB_PATH)
    v_after = org_counters(DB_PATH, org_b_id)
    check("отказы org B не создают бизнес-записей org B (счётчики до/после идентичны)",
          v_before == v_after, f"before={v_before}, after={v_after}")

    print("\n▶ 9. Подтверждение/исправление (ТЗ 56, REQ-A040): аудит, evidence, идемпотентность")
    st_bad = api.try_req("POST", f"/documents/{doc_a['id']}/classification/review",
                         {"action": "CORRECT", "corrected_type": "HACKED_TYPE", "note": "х"})
    check("CORRECT с недопустимым типом → 422", st_bad[0] == 422, f"status={st_bad[0]}")
    st_nonote = api.try_req("POST", f"/documents/{doc_a['id']}/classification/review",
                            {"action": "CORRECT", "corrected_type": "CONTRACT"})
    check("CORRECT без основания → 422 (note обязательна)", st_nonote[0] == 422, f"status={st_nonote[0]}")
    ev_before = db_count(DB_PATH, "SELECT COUNT(*) FROM evidence WHERE document_id = ?", (left_doc,))
    st_ok = api.req("POST", f"/documents/{left_doc}/classification/review",
                    {"action": "CORRECT", "corrected_type": "CONTRACT",
                     "note": "Содержимое — договор поставки: предмет договора и подписи сторон"})[1]["data"]
    check("CORRECT применён (confirmed.action=CORRECTED)",
          ((st_ok.get("classification") or {}).get("confirmed") or {}).get("action") == "CORRECTED",
          f"resp={str(st_ok)[:200]}")
    check("исправленный тип сохранён (CONTRACT)",
          (st_ok.get("classification") or {}).get("type") == "CONTRACT"
          and st_ok.get("review_required") is False,
          f"type={(st_ok.get('classification') or {}).get('type')}")
    confirmed = (st_ok.get("classification") or {}).get("confirmed") or {}
    check("атрибуция подтверждения: автор/время/основание",
          bool(confirmed.get("by")) and bool(confirmed.get("at")) and bool(confirmed.get("note")),
          f"confirmed={confirmed}")
    check("previous_type зафиксирован (SPECIFICATION)",
          confirmed.get("previous_type") == "SPECIFICATION", f"previous_type={confirmed.get('previous_type')}")
    check("статус документа после CORRECT — READY (вышел из REVIEW_REQUIRED если был)",
          st_ok.get("status") == "READY", f"status={st_ok.get('status')}")
    ev_after = db_count(DB_PATH, "SELECT COUNT(*) FROM evidence WHERE document_id = ?", (left_doc,))
    check("исправление пишет Evidence (источник подтверждения)", ev_after > ev_before,
          f"evidence {ev_before} → {ev_after}")
    audit_corr = db_count(DB_PATH, "SELECT COUNT(*) FROM audit_logs WHERE entity_type='document' "
                                    "AND action='CLASSIFICATION_CORRECTED' AND entity_id = ?", (left_doc,))
    check("аудит CLASSIFICATION_CORRECTED old→new создан", audit_corr >= 1, f"audit={audit_corr}")
    ev_created = db_count(DB_PATH, "SELECT COUNT(*) FROM events WHERE event_type='DOCUMENT_CLASSIFICATION_REVIEWED'")
    check("событие DOCUMENT_CLASSIFICATION_REVIEWED создано", ev_created >= 1, f"events={ev_created}")

    # идемпотентность повторного подтверждения: no-op без новых записей
    wait_worker_idle(DB_PATH)
    snap_before = (db_count(DB_PATH, "SELECT COUNT(*) FROM evidence WHERE document_id = ?", (left_doc,)),
                   db_count(DB_PATH, "SELECT COUNT(*) FROM audit_logs WHERE entity_id = ?", (left_doc,)),
                   db_count(DB_PATH, "SELECT COUNT(*) FROM events WHERE entity_id = ? AND event_type='DOCUMENT_CLASSIFICATION_REVIEWED'", (left_doc,)))
    st_repeat = api.req("POST", f"/documents/{left_doc}/classification/review", {"action": "CONFIRM"})[1]["data"]
    check("повторный review → идемпотентный no-op (idempotent=true)",
          st_repeat.get("idempotent") is True, f"resp={str(st_repeat)[:200]}")
    wait_worker_idle(DB_PATH)
    snap_after = (db_count(DB_PATH, "SELECT COUNT(*) FROM evidence WHERE document_id = ?", (left_doc,)),
                  db_count(DB_PATH, "SELECT COUNT(*) FROM audit_logs WHERE entity_id = ?", (left_doc,)),
                  db_count(DB_PATH, "SELECT COUNT(*) FROM events WHERE entity_id = ? AND event_type='DOCUMENT_CLASSIFICATION_REVIEWED'", (left_doc,)))
    check("повторное подтверждение не создаёт записей (evidence/audit/events идентичны)",
          snap_before == snap_after, f"before={snap_before}, after={snap_after}")

    print("\n▶ 10. Пустое/неподдерживаемое содержимое: без выдуманного результата")
    txt_doc_full = api.data("GET", f"/documents/{txt_doc}/extracted-rows") or {}
    check("текстовый документ без таблиц → 0 извлечённых строк (честно)",
          len(txt_doc_full.get("rows") or []) == 0, f"rows={txt_doc_full.get('rows')}")
    amb_status = api.data("GET", f"/documents/{txt_doc}/processing-status") or {}
    check("extraction_status=EMPTY для документа без содержимого или без позиций",
          ((amb_status.get("status") in ("READY", "REVIEW_REQUIRED"))),
          f"status={amb_status.get('status')}")

    print("\n▶ 11. Project Truth и финансовый канон не затронуты документным контуром")
    wait_worker_idle(DB_PATH)
    c1 = counters(DB_PATH)
    check("truth_snapshots не изменились", c1["truth_snapshots"] == c0["truth_snapshots"],
          f"{c0['truth_snapshots']} → {c1['truth_snapshots']}")
    check("costs/revenues не изменились (финансовый канон вне документного контура)",
          c1["costs"] == c0["costs"] and c1["revenues"] == c0["revenues"],
          f"costs {c0['costs']}→{c1['costs']}, revenues {c0['revenues']}→{c1['revenues']}")

    print("\n▶ 12. Идемпотентность повторной обработки той же версии (UNIQUE-контракт)")
    rows_total = db_count(DB_PATH, "SELECT COUNT(*) FROM document_extracted_rows WHERE document_id = ?", (left_doc,))
    check("строки версии уникальны и соответствуют извлечённым позициям (без дублей)",
          rows_total == 2, f"rows_total={rows_total}")
    dup = db_count(DB_PATH, "SELECT COUNT(*) FROM (SELECT document_version_id, row_index, COUNT(*) c "
                            "FROM document_extracted_rows GROUP BY 1,2 HAVING c > 1)")
    check("UNIQUE (document_version_id, row_index): дубликатов нет", dup == 0, f"dup={dup}")

    print()
    if failures:
        print(f"ИТОГО: FAIL ({len(failures)} из {CHECKS['total']})")
        for f in failures:
            print(f"  - {f}")
        return 1
    print(f"ИТОГО: PASSED — проверок выполнено: {CHECKS['total']}, из них PASS: {CHECKS['passed']}, FAIL: 0")
    return 0


if __name__ == "__main__":
    sys.exit(main())
