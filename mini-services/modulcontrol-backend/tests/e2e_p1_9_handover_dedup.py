#!/usr/bin/env python3
"""E2E (P1-9): HANDOVER NOT_HEALTHY вне словаря + ручной дедуп RESOLVED.

Проверки:
  1. HANDOVER-компонент Project Health: readiness NOT_READY → статус компонента
     CRITICAL (был «NOT_HEALTHY» — вне словаря HEALTHY/WARNING/CRITICAL/UNKNOWN
     из-за chained str.replace: "NOT_READY".replace("READY","HEALTHY") ломал
     подстроку раньше, чем срабатывала замена NOT_READY → CRITICAL);
  2. ручной дедуп: созданная вручную проблема, RESOLVED, затем повторное создание
     той же проблемы → НОВЫЙ активный Issue (NEW), а не RESOLVED-запись;
     история прежнего цикла сохранена (resolution/resolved_at у старой записи);
  3. активный дефицит обязан иметь активный Issue: после повторного создания
     статус NEW, дедуп не «переиспользует» решение прошлого цикла.

Запуск: /home/z/.venv/bin/python3 tests/e2e_p1_9_handover_dedup.py
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke"))

import datetime as dt  # noqa: E402

from smoke_common import Api, register_or_login  # noqa: E402

TAG = f"P19-{dt.datetime.now():%Y%m%d-%H%M%S}"
failures: list[str] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def main() -> int:
    api = Api(register_or_login(Api()))
    suffix = dt.datetime.now().strftime("%H%M%S%f")

    print("\n▶ 1. HANDOVER-компонент: NOT_READY → CRITICAL (не NOT_HEALTHY)")
    client = api.data("POST", "/clients", {"name": f"{TAG} Клиент"})
    prj = api.data("POST", "/projects", {"name": f"{TAG} Проект", "number": f"P19-{suffix}",
                                         "client_id": client["id"]})
    # свежий проект без документов/поставок → handover-проверка NOT_READY
    ho = api.data("POST", f"/projects/{prj['id']}/handover-check", {})
    readiness = ho.get("readiness")
    check("handover-проверка выполнена (NOT_READY для пустого проекта)",
          readiness == "NOT_READY", f"readiness={readiness}")
    health = api.data("GET", f"/projects/{prj['id']}/health")
    handover_status = (health.get("components") or {}).get("HANDOVER", {}).get("status")
    vocab = {"HEALTHY", "WARNING", "CRITICAL", "UNKNOWN"}
    check(f"HANDOVER.status = CRITICAL (в словаре), был NOT_HEALTHY",
          handover_status == "CRITICAL", f"status={handover_status}")
    check("статус HANDOVER принадлежит словарю статусов",
          handover_status in vocab, f"status={handover_status}")
    overall = health.get("overall")
    check("overall с CRITICAL-компонентом = CRITICAL (не искажён вне-словарным)",
          overall == "CRITICAL", f"overall={overall}")

    print("\n▶ 2. Ручной дедуп: RESOLVED не переиспользуется — создаётся активный Issue")
    issue1 = api.data("POST", "/issues", {
        "title": f"{TAG} Ручная проблема", "type": "OTHER", "severity": "MEDIUM",
        "project_id": prj["id"], "description": "первый цикл"})
    check("первая проблема создана (NEW)", issue1.get("status") == "NEW",
          f"status={issue1.get('status')}")
    dup = api.data("POST", "/issues", {
        "title": f"{TAG} Ручная проблема", "type": "OTHER", "severity": "MEDIUM",
        "project_id": prj["id"]})
    check("повтор при открытом Issue → дедуп (тот же id)", dup.get("id") == issue1["id"],
          f"{dup.get('id')} vs {issue1['id']}")
    # resolve
    # ACC-T2 (финальная приёмка): машина ISSUE (MASTER SPEC S4, E-6/E-7):
    # NEW → {UNDER_REVIEW, CONFIRMED}, CONFIRMED → IN_PROGRESS, RESOLVED —
    # только из IN_PROGRESS (через POST /issues/{id}/resolve). Продуктовый
    # инвариант P1-9 сохранён: RESOLVED-запись не переиспользуется дедупом.
    api.data("PATCH", f"/issues/{issue1['id']}", {"status": "CONFIRMED"})
    api.data("PATCH", f"/issues/{issue1['id']}", {"status": "IN_PROGRESS"})
    resolved = api.data("POST", f"/issues/{issue1['id']}/resolve",
                        {"resolution": "P1-9: закрыли вручную", "auto": False})
    check("проблема решена (RESOLVED)", resolved.get("status") == "RESOLVED",
          f"status={resolved.get('status')}")
    # повторное создание той же проблемы после RESOLVED
    issue2 = api.data("POST", "/issues", {
        "title": f"{TAG} Ручная проблема", "type": "OTHER", "severity": "MEDIUM",
        "project_id": prj["id"], "description": "второй цикл"})
    check("после RESOLVED создаётся НОВЫЙ активный Issue (не RESOLVED-запись)",
          issue2.get("id") != issue1["id"] and issue2.get("status") == "NEW",
          f"id={issue2.get('id')} vs {issue1['id']}, status={issue2.get('status')}")
    check("активная проблема существует (GAP>0 обязан иметь активный Issue)",
          issue2.get("status") in ("NEW", "UNDER_REVIEW", "CONFIRMED", "IN_PROGRESS"),
          f"status={issue2.get('status')}")
    # история первого цикла сохранена
    old = api.data("GET", f"/issues/{issue1['id']}")
    check("история прежнего цикла сохранена (RESOLVED с resolution)",
          old.get("status") == "RESOLVED" and bool(old.get("resolution")),
          f"status={old.get('status')}, resolution={bool(old.get('resolution'))}")

    print("\n" + "=" * 72)
    if failures:
        for f in failures:
            print(f"  FAILED: {f}")
        print(f"ИТОГО P1-9: FAILED ({len(failures)})")
        return 1
    print("E2E P1-9: ALL CHECKS PASSED ✓")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
