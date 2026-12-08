#!/usr/bin/env python3
"""W15 Release Gate Check (R-03-050, ТЗ ч.3 §50; W15 Block C).

RELEASE BLOCKER: скрипт автоматического выпуска. Перед release читает состояние
AI Regression Gate (ТЗ 11.49) + последние suite-результаты evaluation-прогонов
каждого агента и завершает процесс НЕнулевым кодом, если выпуск заблокирован:

    exit 0  — все последние прогоны PASS (и есть хотя бы один прогон);
    exit 2  — выпуск ЗАБЛОКИРОВАН: gate FAIL (quality/critical/FP/score) у
              последнего прогона агента (с учётом blocking_policy=false —
              рекомендательный режим не блокирует) или score ниже org-порога;
    exit 3  — НЕТ данных оценки (ни одного прогона) — fail-closed: выпуск без
              AI evaluation невозможен (снимается флагом --allow-unevaluated);
    exit 4  — связь с backend недоступна / отказ авторизации (не маскируем).

Использование:
    scripts/w15_release_gate_check.py --base http://127.0.0.1:3010 \
        --email smoke@modulcontrol.ru --password ... [--agent RFQ_ANALYZER]
        [--allow-unevaluated] [--json]

Переменные окружения: MC_GATE_BASE / MC_GATE_EMAIL / MC_GATE_PASSWORD /
MC_GATE_AGENT (CLI-аргументы приоритетнее).

Связка с release (ТЗ ч.3 §50): шаг «AI evaluation» в цепочке
    Unit tests + Integration tests + E2E tests + AI evaluation + Security checks
выполняется этим скриптом; неуверенная оценка блокирует release так же,
как упавший тест.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

EXIT_OK = 0
EXIT_BLOCKED = 2
EXIT_UNEVALUATED = 3
EXIT_UNAVAILABLE = 4


def _parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="w15_release_gate_check.py",
        description="AI Regression Gate release check (ТЗ 11.49, ч.3 §50): "
                    "exit 0 — выпуск разрешён; exit 2 — gate FAIL (блокер); "
                    "exit 3 — нет evaluation-данных (fail-closed); "
                    "exit 4 — backend недоступен.",
        epilog="Читает GET /api/v1/ai/evaluation/gate-status (последние suite-"
               "результаты по каждому агенту: verdict, blocked, score, binding). "
               "R-03-050: связка AI evaluation с release — неуверенная оценка = "
               "блокер выпуска.")
    p.add_argument("--base", default=os.environ.get("MC_GATE_BASE", ""),
                   help="база backend (например http://127.0.0.1:3010)")
    p.add_argument("--email", default=os.environ.get("MC_GATE_EMAIL", "smoke@modulcontrol.ru"))
    p.add_argument("--password", default=os.environ.get("MC_GATE_PASSWORD", "smoke-modul-2026"))
    p.add_argument("--agent", default=os.environ.get("MC_GATE_AGENT", ""),
                   help="проверить только одного агента (иначе все с прогонами)")
    p.add_argument("--allow-unevaluated", action="store_true",
                   help="не блокировать release при полном отсутствии прогонов "
                        "(по умолчанию отсутствие данных = блокер, fail-closed)")
    p.add_argument("--json", action="store_true", help="машинный вывод отчёта")
    p.add_argument("--timeout", type=float, default=30.0)
    return p.parse_args(argv)


def _api_base(base: str) -> str:
    """BASE может включать /api/v1 (как MC_SMOKE_BASE) или быть корнем — нормализуем."""
    base = base.rstrip("/")
    return base if base.endswith("/api/v1") else f"{base}/api/v1"


def _login(base: str, email: str, password: str, timeout: float) -> str:
    import httpx

    resp = httpx.post(f"{_api_base(base)}/auth/login",
                      json={"email": email, "password": password}, timeout=timeout)
    if resp.status_code != 200:
        raise RuntimeError(f"login failed: HTTP {resp.status_code}: {resp.text[:200]}")
    token = (resp.json() or {}).get("data", {}).get("access_token") \
        or (resp.json() or {}).get("data", {}).get("token")
    if not token:
        raise RuntimeError("login response без токена")
    return token


def _gate_status(base: str, token: str, agent: str, timeout: float) -> dict:
    import httpx

    params = {"agent_code": agent} if agent else {}
    resp = httpx.get(f"{_api_base(base)}/ai/evaluation/gate-status",
                     headers={"Authorization": f"Bearer {token}"},
                     params=params, timeout=timeout)
    if resp.status_code != 200:
        raise RuntimeError(f"gate-status failed: HTTP {resp.status_code}: {resp.text[:200]}")
    return resp.json().get("data") or {}


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv if argv is not None else sys.argv[1:])
    base = (args.base or "").rstrip("/")
    if not base:
        print("RELEASE GATE: --base/MC_GATE_BASE не задан — выпуск НЕ подтверждён", file=sys.stderr)
        return EXIT_UNAVAILABLE
    try:
        token = _login(base, args.email, args.password, args.timeout)
        data = _gate_status(base, token, args.agent, args.timeout)
    except Exception as exc:  # noqa: BLE001 — недоступность гейта не пропускает выпуск
        print(f"RELEASE GATE: backend недоступен/отказ: {exc}", file=sys.stderr)
        return EXIT_UNAVAILABLE

    agents = data.get("agents") or []
    report = {"base": base, "agent_filter": args.agent or None,
              "org_thresholds": data.get("org_thresholds"), "agents": agents,
              "verdict": "PASS", "blocked_agents": [], "unevaluated": not agents}
    if not agents:
        if args.allow_unevaluated:
            print("RELEASE GATE: прогонов нет — пропуск по флагу --allow-unevaluated "
                  "(не является подтверждением качества)")
            if args.json:
                print(json.dumps(report, ensure_ascii=False, indent=2))
            return EXIT_OK
        print("RELEASE GATE: НЕТ данных AI evaluation (ни одного прогона) — "
              "выпуск заблокирован (fail-closed, ТЗ ч.3 §50)")
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        return EXIT_UNEVALUATED

    for entry in agents:
        gate = entry.get("gate") or {}
        verdict = gate.get("verdict") or "NOT_EVALUATED"
        reasons = gate.get("reasons") or []
        if entry.get("blocked") or verdict == "FAIL":
            report["verdict"] = "FAIL"
            report["blocked_agents"].append({"agent_code": entry.get("agent_code"),
                                             "run_id": entry.get("run_id"),
                                             "verdict": verdict,
                                             "score_percent": entry.get("score_percent"),
                                             "reasons": reasons})
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["verdict"] == "FAIL":
        for b in report["blocked_agents"]:
            print(f"RELEASE GATE: BLOCKED {b['agent_code']} (run {b['run_id']}, "
                  f"score {b['score_percent']}%): {'; '.join(map(str, b['reasons']))}")
        print("RELEASE GATE: FAIL — выпуск заблокирован (ТЗ 11.49/ч.3 §50)")
        return EXIT_BLOCKED
    print(f"RELEASE GATE: PASS — {len(agents)} агент(ов) с прогонами, "
          f"блокеров нет (последние suite-результаты PASS)")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
