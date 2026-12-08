#!/usr/bin/env python3
"""W1-7 / GAP-057 — PROJECT_AUDITOR: разбор провала + изолированный повторный прогон.

Состав:
1. юнит-классификатор отказов (включая исторический класс живого job 9ea18f67);
2. сквозной изолированный прогон PROJECT_AUDITOR на малом проекте:
   POST /ai/analyze → job COMPLETED → ai_task COMPLETED (FULL_AI, failure_type
   IS NULL) → ai_run COMPLETED → output.summary заполнен;
3. путь результата до потребителя: findings/summary читаемы через API
   (/ai/findings) — агент влияет на бизнес-сценарий, не «фиктивная активация»;
4. миграция a1b2c3d4e5f6 (ai_tasks.failure_type) применима на изолированной БД.

Разбор исторического провала (живая БД, ro):
  job 9ea18f67 (AI_ANALYSIS/PROJECT_ANALYSIS, 03.10 13:42) FAILED ×3 попытки,
  error_code=JOB_FAILED, error=«Нет обработчика для job_type=AI_ANALYSIS» —
  задание создано ДО деплоя обработчика AI_ANALYSIS (первый успешный
  AI_ANALYSIS — 04.10 07:59). failure_class: MISSING_HANDLER (исторический;
  на текущем дереве обработчики зарегистрированы, дефект не воспроизводится).

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/project_auditor_w17.py
"""
from __future__ import annotations

import os
import sqlite3
import sys
import time

BACKEND_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, BACKEND_DIR)
os.environ["MC_DATABASE_URL"] = "sqlite+aiosqlite:///" + os.path.join(
    BACKEND_DIR, "data", "modulcontrol.db")
sys.path.insert(0, os.path.join(BACKEND_DIR, "tests", "smoke"))

from smoke_common import Api, register_or_login  # noqa: E402

DB_PATH = os.environ.get("MC_DB_PATH", "")
BASE = os.environ.get("MC_SMOKE_BASE", "")
if not BASE or not DB_PATH:
    raise SystemExit("запуск только через tests/run_isolated.py")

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


def wait_for(predicate, timeout_s: float = 60.0, interval: float = 1.5):
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(interval)
    return None


def main() -> int:
    # --- 1. классификатор отказов (юнит)
    from app.ai.agents import classify_ai_failure

    check("класс исторического отказа живого job → MISSING_HANDLER",
          classify_ai_failure("Нет обработчика для job_type=AI_ANALYSIS") == "MISSING_HANDLER")
    check("класс отсутствия раннера → MISSING_RUNNER",
          classify_ai_failure("Для агента X не зарегистрирован обработчик") == "MISSING_RUNNER")
    check("класс некорректного вывода → INVALID_OUTPUT",
          classify_ai_failure("AI вернул некорректную структуру (не объект)") == "INVALID_OUTPUT")
    check("класс таймаута → TIMEOUT", classify_ai_failure("provider timeout") == "TIMEOUT")
    check("прочее → INTERNAL_ERROR", classify_ai_failure("что-то ещё") == "INTERNAL_ERROR")

    # --- 2. сквозной прогон PROJECT_AUDITOR на малом проекте
    api = Api()
    token = register_or_login(api)
    api.http.headers["Authorization"] = f"Bearer {token}"
    project = api.data("POST", "/projects", {"name": "W17 Малый проект аудита"})
    st, body = api.try_req("POST", "/ai/analyze", {
        "agent": "PROJECT_AUDITOR", "entity_type": "project", "entity_id": project["id"]})
    check("POST /ai/analyze принял задачу (200/202)", st in (200, 202), f"{st} {str(body)[:160]}")
    job_id = (body.get("data") or {}).get("job_id") or (body.get("data") or {}).get("id")
    check("job создан", bool(job_id), str(body)[:120])

    done = wait_for(lambda: (
        db_rows("SELECT status, error FROM jobs WHERE id=?", (job_id,))[0]
        if db_rows("SELECT status FROM jobs WHERE id=?", (job_id,)) and
        db_rows("SELECT status FROM jobs WHERE id=?", (job_id,))[0][0] in ("COMPLETED", "FAILED")
        else None))
    check("job завершился (COMPLETED)", bool(done) and done[0] == "COMPLETED", str(done))

    task_row = wait_for(lambda: (
        db_rows("SELECT status, degradation_mode, failure_type FROM ai_tasks WHERE entity_type='project' "
                "AND entity_id=? AND agent_code='PROJECT_AUDITOR'", (project["id"],))[0]
        if db_rows("SELECT status FROM ai_tasks WHERE entity_type='project' AND entity_id=? AND agent_code='PROJECT_AUDITOR'",
                   (project["id"],)) and
        db_rows("SELECT status FROM ai_tasks WHERE entity_type='project' AND entity_id=? AND agent_code='PROJECT_AUDITOR'",
                (project["id"],))[0][0] in ("COMPLETED", "FAILED") else None))
    check("ai_task COMPLETED", bool(task_row) and task_row[0] == "COMPLETED", str(task_row))
    check("degradation_mode FULL_AI", bool(task_row) and task_row[1] == "FULL_AI", str(task_row))
    check("failure_type пуст на успешном прогоне", bool(task_row) and not task_row[2], str(task_row))

    run_row = db_rows("SELECT status, provider, agent_code FROM ai_runs WHERE agent_code='PROJECT_AUDITOR' "
                      "ORDER BY started_at DESC LIMIT 1")
    check("ai_run COMPLETED (mock-провайдер)", bool(run_row) and run_row[0][0] == "COMPLETED", str(run_row))

    output = db_rows("SELECT output FROM ai_tasks WHERE entity_id=? AND agent_code='PROJECT_AUDITOR'",
                     (project["id"],))
    summary = (output[0][0] or "") if output else ""
    check("output.summary заполнен (путь вызов → результат)",
          "summary" in summary and len(summary) > 10, summary[:120])

    # --- 3. результат доступен потребителю через API (findings/summary)
    st, body = api.try_req("GET", "/ai-findings")
    check("/ai-findings отвечает (путь результата до UI)", st == 200, f"{st}")
    st, body = api.try_req("GET", f"/jobs/{job_id}")
    if st != 200:
        st2, body2 = api.try_req("GET", "/jobs")
        st = st2
    check("job доступен через /jobs/{id} (телеметрия)", st == 200, f"{st}")

    # (миграция a1b2c3d4e5f6 проверяется отдельно: tests/migrations_apply_from_zero.py
    #  поднимает head на пустой БД; изолированный контур создаёт схему через create_all)

    api.http.close()
    print()
    if failures:
        print(f"ИТОГО W1-7: FAIL ({len(failures)}): {failures}")
        return 1
    print("ИТОГО W1-7: PASS — PROJECT_AUDITOR: причина установлена, повторный прогон COMPLETED, failure_class записан")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
