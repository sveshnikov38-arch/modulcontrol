#!/usr/bin/env python3
"""MASTER SPEC W7 — Knowledge Engine: версии, отклонение, отзыв, гибридный
поиск, аудит использования, использование знаний ассистентом с источниками
(MASTER SPEC PROMPT 2, раздел 7; ТЗ 57 ч.1, 56 ч.1, 9.79, 11.33, 32 ч.2).

До волны: правка знания = перезапись content без истории; отклонения не было
(только ARCHIVED); поиска как первого класса не было (LIKE внутри AI-инструмента);
использование не аудировалось (кроме ai_tool_calls); ассистент знания не
показывал.

Изолированный контур. CANDIDATE → APPROVED только человеком (записи,
созданные через POST /knowledge, приходят с заданным статусом — проверяется
и этот контракт).
"""
from __future__ import annotations

import datetime as dt
import os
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
    from isolated_backend import isolated_backend  # noqa: E402

TAG = f"W7-{dt.datetime.now():%H%M%S%f}"
failures: list[str] = []
CHECKS = {"n": 0}


def check(name: str, passed: bool, detail: str = "") -> bool:
    CHECKS["n"] += 1
    print(f"[{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def db_q(db_path: str, sql: str, args: tuple = ()) -> list[tuple]:
    import sqlite3

    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def register(api, email: str, org: str) -> None:
    st, body = api.try_req("POST", "/auth/register", {
        "email": email, "password": "w7-pass-1", "first_name": "W7",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "w7-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"


def run_suite(api, db_path: str) -> None:
    register(api, f"owner-{TAG.lower()}@w7.example.com", f"{TAG}-org")

    print("\n▶ C. Кандидат → подтверждение/отклонение человеком")
    prj = api.data("POST", "/projects", {"name": f"Проект W7 {TAG}"})
    st, k1 = api.try_req("POST", "/knowledge", {
        "title": f"{TAG} Аналог ACS580", "type": "TECHNICAL_KNOWLEDGE", "status": "CANDIDATE",
        "content": "Проверено: замена SINAMICS G120 на ACS580 требует пересчёта уставок",
        "entity_type": "project", "entity_id": prj["id"], "confidence": 0.9})
    check("C1. Кандидат создан", st == 200 and (k1.get("data") or {}).get("id"), f"st={st}")
    kid = (k1.get("data") or {}).get("id") or ""

    st, body = api.try_req("POST", f"/knowledge/{kid}/reject", {})
    check("C2. Отклонение без причины → 422", st == 422, f"st={st}")
    st, body = api.try_req("POST", f"/knowledge/{kid}/approve", {"reason": "W7: подтверждено инженером"})
    check("C3. Подтверждение кандидата → APPROVED", st == 200
          and (body.get("data") or {}).get("status") == "APPROVED", f"st={st} body={str(body)[:120]}")
    st, body = api.try_req("POST", f"/knowledge/{kid}/reject", {"reason": "поздно"})
    check("C4. Повторное отклонение APPROVED → 422", st == 422, f"st={st}")

    st, k2 = api.try_req("POST", "/knowledge", {
        "title": f"{TAG} Ошибочный аналог", "type": "AI_LEARNING", "status": "CANDIDATE",
        "content": "Неправильная гипотеза"})
    kid2 = (k2.get("data") or {}).get("id") or ""
    st, body = api.try_req("POST", f"/knowledge/{kid2}/reject", {"reason": "Проверка не подтвердила"})
    check("C5. Отклонение кандидата с причиной → REJECTED",
          st == 200 and (body.get("data") or {}).get("status") == "REJECTED", f"st={st}")
    st, q = api.try_req("GET", "/knowledge/search?q=Ошибочный")
    items = (q.get("data") or {}).get("items") if isinstance(q.get("data"), dict) else []
    check("C6. REJECTED знание не в поиске", not any(i.get("id") == kid2 for i in (items or [])),
          f"items={str(items)[:120]}")

    print("\n▶ R. Ревизии: правка пишет историю")
    st, upd = api.try_req("PATCH", f"/knowledge/{kid}", {
        "content": "Обновлено: требуется также проверка монтажных размеров",
        "reason": "W7: уточнение после проверки"})
    check("R1. Управляемая правка принята", st == 200, f"st={st} body={str(upd)[:120]}")
    st, revs = api.try_req("GET", f"/knowledge/{kid}/revisions")
    rev_items = revs.get("data") if isinstance(revs.get("data"), list) else []
    check("R2. Ревизии: APPROVED + UPDATED с причинами",
          len(rev_items) >= 2 and {r["action"] for r in rev_items} >= {"APPROVED", "UPDATED"},
          f"actions={[r.get('action') for r in rev_items]}")
    check("R3. Ревизия UPDATED содержит причину",
          any(r.get("reason") == "W7: уточнение после проверки" for r in rev_items),
          f"reasons={[r.get('reason') for r in rev_items]}")

    print("\n▶ A. Отзыв (устаревание): APPROVED → ARCHIVED с причиной")
    st, body = api.try_req("POST", f"/knowledge/{kid}/archive", {})
    check("A1. Отзыв без причины → 422", st == 422, f"st={st}")
    st, body = api.try_req("POST", f"/knowledge/{kid}/archive", {"reason": "Устарело: модель снята с производства"})
    check("A2. Отзыв → ARCHIVED", st == 200 and (body.get("data") or {}).get("status") == "ARCHIVED",
          f"st={st}")
    st, q = api.try_req("GET", "/knowledge/search?q=ACS580")
    items = (q.get("data") or {}).get("items") if isinstance(q.get("data"), dict) else []
    check("A3. ARCHIVED знание не в поиске", not any(i.get("id") == kid for i in (items or [])),
          f"items={str(items)[:120]}")

    print("\n▶ S. Гибридный поиск: keyword + метаданные; семантика честна")
    st, ok_entry = api.try_req("POST", "/knowledge", {
        "title": "Политика маржи W7", "type": "COMPANY_POLICY", "status": "APPROVED",
        "content": "Минимальная маржа по КП — 18%; ниже — согласование финансового директора."})
    st, q = api.try_req("GET", "/knowledge/search?q=маржа")
    data = q.get("data") or {}
    items = data.get("items") if isinstance(data, dict) else []
    check("S1. Поиск по ключевому слову находит APPROVED знание",
          any(i.get("title") == "Политика маржи W7" for i in (items or [])),
          f"items={str(items)[:160]}")
    check("S2. Семантический слой честно помечен (mock-эмбеддинги)",
          isinstance(data, dict) and data.get("meta", {}).get("semantic") == "unavailable_mock_embeddings",
          f"meta={data.get('meta') if isinstance(data, dict) else None}")
    st, q = api.try_req("GET", "/knowledge/search?q=маржа&type=COMPANY_POLICY")
    items = (q.get("data") or {}).get("items") if isinstance(q.get("data"), dict) else []
    check("S3. Метаданные-фильтр (type) работает",
          bool(items) and all(i.get("type") == "COMPANY_POLICY" for i in items), f"n={len(items or [])}")

    print("\n▶ U. Аудит использования: человек и агент")
    st, _ = api.try_req("GET", f"/knowledge/{ok_entry['data']['id']}")
    check("U1. Чтение карточки — 200", st == 200)
    rows = db_q(db_path, "SELECT COUNT(*) FROM knowledge_usage_log WHERE entry_id=? AND used_by_type='USER'",
                (ok_entry["data"]["id"],))[0][0]
    check("U2. USER-использование зафиксировано", rows >= 1, f"rows={rows}")

    # агент: KNOWLEDGE_AGENT search-режим через /ai/analyze? Проще — прямой прогон
    # инструмента через RFQ_ANALYZER не использует знания; используем ASSISTANT (ветка знаний)
    st, chat = api.try_req("POST", "/assistant/chat",
                           {"message": "какая политика по марже?", "context": {}})
    answer = (chat.get("data") or {}).get("answer") or ""
    check("U3. Ассистент находит знание по запросу", "маржи" in answer.lower()
          or "Политика маржи" in answer, f"answer={answer[:140]}")
    rows = db_q(db_path, "SELECT COUNT(*) FROM knowledge_usage_log WHERE used_by_type='AGENT' "
                          "AND agent_code='ASSISTANT'")[0][0]
    check("U4. AGENT-использование зафиксировано (ASSISTANT)", rows >= 1, f"rows={rows}")
    st, usage = api.try_req("GET", f"/knowledge/{ok_entry['data']['id']}/usage")
    u_items = usage.get("data") if isinstance(usage.get("data"), list) else []
    check("U5. Журнал использования доступен по API",
          st == 200 and len(u_items) >= 2
          and {u["used_by_type"] for u in u_items} >= {"USER", "AGENT"},
          f"n={len(u_items)}")
    st, evid = api.try_req("GET", f"/knowledge/{ok_entry['data']['id']}")
    check("U6. Ответ содержит источники/провенанс записи",
          "source_type" in (evid.get("data") or {}), f"keys={list((evid.get('data') or {}).keys())[:8]}")


if __name__ == "__main__":
    if STANDALONE:
        with isolated_backend() as mc:
            os.environ["MC_SMOKE_BASE"] = mc.base
            os.environ["MC_SMOKE_HEALTH"] = mc.health
            os.environ["MC_DB_PATH"] = mc.db_path
            from smoke_common import Api  # noqa: E402
            api = Api()
            register(api, f"owner-{TAG.lower()}@w7.example.com", f"{TAG}-org")
            run_suite(api, mc.db_path)
    else:
        from smoke_common import Api  # noqa: E402
        api = Api()
        register(api, f"owner-{TAG.lower()}@w7.example.com", f"{TAG}-org")
        run_suite(api, MC_DB)

    print(f"\n=== W7 knowledge: {CHECKS['n'] - len(failures)}/{CHECKS['n']} PASS ===")
    if failures:
        print("FAILURES:")
        for f in failures:
            print(" -", f)
        sys.exit(1)
    print("W7 KNOWLEDGE ALL PASS")
