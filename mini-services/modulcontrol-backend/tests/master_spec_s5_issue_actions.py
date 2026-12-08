#!/usr/bin/env python3
"""MASTER SPEC S5 — действия по проблемам, эскалации по возрасту, merge дублей.

Новый промпт §11 (группа G): один экран управляет реальными проблемами;
сущность действий с ответственным/сроком/статусом/историей; эскалация по
возрасту и серьёзности; ручной dedup НЕ переводит проблему в RESOLVED.

Изолированный контур (FINAL HARDENING §5). Фиксируется:
  A. POST/GET /issues/{id}/actions — Task(source=USER, issue_id), машина TASK,
     аудит + событие ISSUE_ACTION_ASSIGNED; терминальной проблеме действие
     запрещено.
  B. POST /issues/{id}/merge — дубль → CLOSED (НЕ RESOLVED) с merged_into_id,
     occurrence_count переносится на первичную, первичная остаётся активной;
     само-merge/merge в закрытую/повторный merge — 422; переход валидирует
     машина ISSUE; события ISSUE_MERGED.
  C. Эскалация по возрасту: пороги CRITICAL 2/HIGH 5/MEDIUM 10/LOW 20 дн;
     notify owner+PM (дедуп 24ч) + одна открытая ESCALATION-задача на проблему.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os
import sqlite3
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR / "tests" / "smoke"))
sys.path.insert(0, str(BACKEND_DIR))

MC_BASE = os.environ.get("MC_SMOKE_BASE", "")
MC_DB = os.environ.get("MC_DB_PATH", "")
STANDALONE = not (MC_BASE and MC_DB)
if STANDALONE:
    from isolated_backend import isolated_backend  # noqa: E402

TAG = f"MS5-{dt.datetime.now():%H%M%S%f}"
ORG = f"{TAG}-org"
failures: list[str] = []
CHECKS = {"n": 0}


def check(name: str, passed: bool, detail: str = "") -> None:
    CHECKS["n"] += 1
    print(f"[{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")


def register(api, email: str, org: str) -> None:
    st, body = api.try_req("POST", "/auth/register", {
        "email": email, "password": "ms5-pass-1", "first_name": "MS5",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "ms5-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"


def db_rows(db_path: str, sql: str, args: tuple = ()) -> list[tuple]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def _mk_project(api) -> dict:
    return api.data("POST", "/projects", {"name": f"Проект MS5 {TAG}"})


def _mk_issue(api, project_id: str, severity: str = "MEDIUM", title: str | None = None) -> dict:
    return api.data("POST", "/issues", {
        "project_id": project_id, "type": "QUANTITY_MISMATCH", "severity": severity,
        "title": title or f"Проблема MS5 {TAG} {severity}"})


def _outbox_types(db_path: str) -> list[str]:
    return [r[0] for r in db_rows(db_path, "SELECT event_type FROM outbox_events ORDER BY created_at")]


def run_suite(api, db_path: str) -> None:
    project = _mk_project(api)

    print("\n▶ A. Действия по проблеме (Task, source=USER)")
    issue = _mk_issue(api, project["id"])
    st, body = api.try_req("POST", f"/issues/{issue['id']}/actions", {
        "title": f"Связаться с поставщиком MS5 {TAG}", "priority": "HIGH"})
    check("A1. POST /issues/{id}/actions создаёт Task NEW",
          st == 200 and body["data"]["status"] == "NEW" and body["data"]["issue_id"] == issue["id"],
          f"status={st} body={str(body)[:140]}")
    task_id = body["data"]["id"]

    st, body = api.try_req("GET", f"/issues/{issue['id']}/actions")
    check("A2. GET возвращает действие",
          st == 200 and body["data"]["count"] == 1 and body["data"]["items"][0]["id"] == task_id,
          f"status={st} count={body['data'].get('count') if st == 200 else '-'}")

    st, body = api.try_req("PATCH", f"/tasks/{task_id}", {"status": "IN_PROGRESS"})
    check("A3. Действие живёт по машине TASK (NEW→IN_PROGRESS)", st == 200, f"status={st}")

    st, body = api.try_req("POST", f"/issues/{issue['id']}/actions", {
        "title": "Дубль-действие", "assignee_id": "nonexistent-user"})
    check("A4. Несуществующий исполнитель → 422", st == 422, f"status={st}")

    st, body = api.try_req("POST", f"/issues/{issue['id']}/resolve",
                           {"resolution": "риск принят владельцем", "accept_risk": True})
    check("A5. Проблема переведена в ACCEPTED_RISK (терминальная)",
          st == 200 and body["data"]["status"] == "ACCEPTED_RISK", f"status={st}")
    st, body = api.try_req("POST", f"/issues/{issue['id']}/actions", {"title": "позднее действие"})
    check("A6. Действие терминальной проблеме → 422", st == 422, f"status={st}")

    outbox = _outbox_types(db_path)
    check("A7. Событие ISSUE_ACTION_ASSIGNED в outbox", "ISSUE_ACTION_ASSIGNED" in outbox,
          f"types={outbox[-6:]}")

    print("\n▶ B. Merge дублей: дубль → CLOSED (не RESOLVED), первичная активна")
    # разные типы — дедуп создания по fingerprint не склеивает их в одну запись
    primary = _mk_issue(api, project["id"], severity="HIGH", title=f"Первичная MS5 {TAG}")
    primary = {**primary, "type": "QUANTITY_MISMATCH"}
    dup = api.data("POST", "/issues", {
        "project_id": project["id"], "type": "PRICE_DEVIATION", "severity": "HIGH",
        "title": f"Дубль MS5 {TAG}"})

    st, body = api.try_req("POST", f"/issues/{dup['id']}/merge", {"primary_issue_id": dup["id"]})
    check("B1. Само-merge → 422", st == 422, f"status={st}")

    st, body = api.try_req("POST", f"/issues/{dup['id']}/merge",
                           {"primary_issue_id": primary["id"], "reason": "дубль по fingerprint"})
    check("B2. Merge → 200", st == 200, f"status={st} body={str(body)[:140]}")
    if st == 200:
        check("B3. Дубль CLOSED (не RESOLVED)", body["data"]["duplicate_status"] == "CLOSED",
              f"status={body['data']['duplicate_status']}")
        check("B4. occurrence_count перенесён (1+1=2)", body["data"]["occurrence_count"] == 2,
              f"count={body['data']['occurrence_count']}")

    st, body = api.try_req("GET", f"/issues/{dup['id']}")
    merged_into = body["data"].get("merged_into_id") if st == 200 else None
    check("B5. merged_into_id указывает на первичную", merged_into == primary["id"],
          f"merged_into_id={merged_into}")

    st, body = api.try_req("GET", f"/issues/{primary['id']}")
    check("B6. Первичная осталась активной (не закрыта автоматически)",
          st == 200 and body["data"]["status"] not in ("CLOSED", "ACCEPTED_RISK", "RESOLVED"),
          f"status={body['data']['status'] if st == 200 else '-'}")

    st, body = api.try_req("POST", f"/issues/{dup['id']}/merge", {"primary_issue_id": primary["id"]})
    check("B7. Повторный merge закрытого дубля → 422", st == 422, f"status={st}")

    outbox = _outbox_types(db_path)
    check("B8. Событие ISSUE_MERGED в outbox", "ISSUE_MERGED" in outbox, f"types={outbox[-6:]}")

    merges = db_rows(db_path, "SELECT action FROM audit_logs WHERE action IN ('MERGE','MERGE_TARGET')")
    check("B9. Аудит MERGE на дубле и MERGE_TARGET на первичной",
          {m[0] for m in merges} == {"MERGE", "MERGE_TARGET"}, f"actions={[m[0] for m in merges]}")

    print("\n▶ C. Эскалация по возрасту и серьёзности")
    me = api.data("GET", "/auth/me")
    me_id = (me.get("user") or me)["id"]
    aged = _mk_issue(api, project["id"], severity="CRITICAL", title=f"Старая CRITICAL MS5 {TAG}")
    # другой тип — дедуп создания не склеит с aged; владелец — для адресации уведомления
    fresh = api.data("POST", "/issues", {
        "project_id": project["id"], "type": "PRICE_DEVIATION", "severity": "LOW",
        "title": f"Свежая LOW MS5 {TAG}", "owner_user_id": me_id})
    api.data("PATCH", f"/issues/{aged['id']}", {"owner_user_id": me_id})
    con = sqlite3.connect(db_path)
    try:
        # naive-UTC строка — DATETIME-колонки SQLite хранят naive (app.core.db.utcnow)
        old = (dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
               - dt.timedelta(days=6)).isoformat(sep=" ")
        con.execute("UPDATE issues SET created_at=? WHERE id IN (?,?)", (old, aged["id"], fresh["id"]))
        con.commit()
    finally:
        con.close()

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    # тест-процесс открывает собственную async-сессию к изолированной БД:
    # MC_DATABASE_URL обязан указывать туда же (иначе settings соберёт пустой URL)
    os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path}"
    os.environ.setdefault("MODULCONTROL_TEST_STORAGE_ROOT", str(Path(db_path).parent))
    from app.workers.scheduler import issue_age_escalation

    async def _escalate():
        engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as s:
            notified = await issue_age_escalation(s)
        await engine.dispose()
        return notified

    notified = asyncio.run(_escalate())
    # ВАЖНО: изолированный backend запускает собственный воркер (планировщик ~60с),
    # который мог эскалировать раньше probe-вызова — тогда счётчик 0 из-за ЧЕСТНОГО
    # дедупа. Атрибутом проверки является состояние БД, а не возврат конкретного
    # процесса: ESCALATION-уведомление владельцу должно существовать.
    escalations = db_rows(db_path, "SELECT user_id, title FROM notifications WHERE type='ESCALATION' AND entity_id=?", (aged["id"],))
    check("C1. Эскалация сработала (CRITICAL 6д > порога 2д: ESCALATION-уведомление в БД)",
          len(escalations) >= 1, f"notified={notified} escalations={len(escalations)}")

    tasks = api.data("GET", "/tasks?project_id=" + project["id"] + "&page_size=100")
    items = tasks if isinstance(tasks, list) else tasks.get("items") or tasks.get("data") or []
    esc = [t for t in items if t.get("source_type") == "ESCALATION" and t.get("issue_id") == aged["id"]]
    check("C2. Одна открытая ESCALATION-задача на старую проблему",
          len(esc) == 1 and esc[0]["status"] == "NEW", f"esc={len(esc)}")

    esc_fresh = [t for t in items if t.get("source_type") == "ESCALATION" and t.get("issue_id") == fresh["id"]]
    check("C3. Свежая LOW-проблема не эскалирована (6д < 20д)", len(esc_fresh) == 0,
          f"esc_fresh={len(esc_fresh)}")

    notified2 = asyncio.run(_escalate())
    tasks2 = (lambda r: r if isinstance(r, list) else r.get("items") or [])(
        api.data("GET", "/tasks?project_id=" + project["id"] + "&page_size=100"))
    esc_after = [t for t in tasks2 if t.get("source_type") == "ESCALATION" and t.get("issue_id") == aged["id"]]
    check("C4. Повторный прогон не плодит задачи (дедуп по открытой ESCALATION)",
          len(esc_after) == 1, f"esc={len(esc_after)}")

    issue_after = api.data("GET", f"/issues/{aged['id']}")
    check("C5. Эскалация не меняет статус проблемы",
          issue_after["status"] == "NEW", f"status={issue_after['status']}")


if __name__ == "__main__":
    if STANDALONE:
        with isolated_backend() as mc:
            os.environ["MC_SMOKE_BASE"] = mc.base
            os.environ["MC_SMOKE_HEALTH"] = mc.health
            os.environ["MC_DB_PATH"] = mc.db_path
            from smoke_common import Api  # noqa: E402
            api = Api()
            register(api, f"owner-{TAG.lower()}@ms5.example.com", ORG)
            run_suite(api, mc.db_path)
    else:
        from smoke_common import Api  # noqa: E402
        api = Api()
        register(api, f"owner-{TAG.lower()}@ms5.example.com", ORG)
        run_suite(api, MC_DB)

    print(f"\n=== MS5 S5: {CHECKS['n'] - len(failures)}/{CHECKS['n']} PASS ===")
    if failures:
        print("FAILURES:")
        for f in failures:
            print(" -", f)
        sys.exit(1)
    print("MS5 S5 ALL PASS")
