#!/usr/bin/env python3
"""Контракт-проверка НОВЫХ W15 эндпоинтов (R-05-063, ТЗ 5.63-5.64) — W15-G.

Тянет OpenAPI JSON у ИЗОЛИРОВАННОГО backend (tests.isolated_backend — живой :3010
и рабочая БД не затрагиваются) и сверяет:
  1. путь существует в OpenAPI (regex-сопоставление, параметр-слоты — {…});
  2. все ожидаемые HTTP-методы объявлены у пути;
  3. запрос БЕЗ Authorization → 401 Unauthorized (правило авторизации ТЗ 5.63);
  4. 202-паттерн ТЗ 5.5: у долгих операций, переведённых на 202, response-схема
     пути содержит ответ 202 (rfqs analyze, run-audit, as-built-analysis,
     bulk-action, W15-G: /imports/{id}/confirm).

Exit-код: 0 — всё сошлось; 1 — есть нарушения (каждая — строкой FAIL).

Запуск:
    /home/z/.venv/bin/python3 scripts/w15_contract_check.py [--json PATH]
    (изолированный контур поднимается сам; --json сохраняет отчёт)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR / "tests"))

from isolated_backend import isolated_backend  # noqa: E402

# (имя, regex-пути в OpenAPI, {методы}). Параметр-слоты {…} — имя параметра
# не фиксируем (FastAPI-имена вида {invoice_id} сверяются формой слота).
W15_CONTRACT: list[tuple[str, str, set[str]]] = [
    # W15-D invoices (R-03-072)
    ("invoices list/create", r"^/invoices$", {"GET", "POST"}),
    ("invoices detail", r"^/invoices/\{[^}]+\}$", {"GET", "PATCH", "DELETE"}),
    ("invoices transition", r"^/invoices/\{[^}]+\}/transition$", {"POST"}),
    # W15-D saved-views visibility (R-06-049)
    ("saved-views list/create", r"^/saved-views$", {"GET", "POST"}),
    ("saved-views detail", r"^/saved-views/\{[^}]+\}$", {"PATCH", "DELETE"}),
    # W15-D health findings (R-09-033)
    ("project health-findings", r"^/projects/\{[^}]+\}/health-findings$", {"GET"}),
    # W15-D retention (R-03-061 + R-13-067)
    ("retention-policy", r"^/admin/retention-policy$", {"GET", "PUT"}),
    ("retention apply", r"^/admin/retention/apply$", {"POST"}),
    # W15-A2 workflows versioning (R-10-088)
    ("workflows versions", r"^/workflows/versions$", {"GET"}),
    ("workflows activate", r"^/workflows/activate$", {"POST"}),
    # W15-C AI evaluation (R-11-043/044/045, R-03-048/049/050)
    ("eval datasets", r"^/ai/evaluation/datasets$", {"GET", "POST"}),
    ("eval datasets seed", r"^/ai/evaluation/datasets/seed$", {"POST"}),
    ("eval dataset detail", r"^/ai/evaluation/datasets/\{[^}]+\}/\{[^}]+\}$", {"GET", "DELETE"}),
    ("eval run", r"^/ai/evaluation/run$", {"POST"}),
    ("eval runs list", r"^/ai/evaluation/runs$", {"GET"}),
    ("eval run detail", r"^/ai/evaluation/runs/\{[^}]+\}$", {"GET"}),
    ("eval compare", r"^/ai/evaluation/compare$", {"POST"}),
    ("eval gate-status", r"^/ai/evaluation/gate-status$", {"GET"}),
    ("ai human-review", r"^/ai/human-review$", {"GET"}),
    # W15-E integrations новые (R-12-004, R-08-029, R-08-019, R-08-036, R-08-052)
    ("integrations transports", r"^/integrations/transports$", {"GET"}),
    ("supplier import", r"^/integrations/supplier/import$", {"POST"}),
    ("mime inbound", r"^/integrations/email/mime-inbound$", {"POST"}),
    ("dlq list", r"^/integrations/dlq$", {"GET"}),
    ("dlq resend", r"^/integrations/dlq/\{[^}]+\}/resend$", {"POST"}),
    ("rate-limit override", r"^/integrations/\{[^}]+\}/rate-limit$", {"POST"}),
    # W15-F documents ACL (R-13-017)
    ("documents acl get/put", r"^/documents/\{[^}]+\}/acl$", {"GET", "PUT"}),
    ("project acl get/put", r"^/documents/acl/project/\{[^}]+\}$", {"GET", "PUT"}),
    ("documents list (ACL)", r"^/documents$", {"GET"}),
    # W15-G 202-паттерн (R-05-005): долгие операции
    ("rfq analyze (202)", r"^/rfqs/\{[^}]+\}/analyze$", {"POST"}),
    ("project run-audit (202)", r"^/projects/\{[^}]+\}/run-audit$", {"POST"}),
    ("as-built-analysis (202)", r"^/projects/\{[^}]+\}/as-built-analysis$", {"POST"}),
    ("bulk-action (202 >50)", r"^/\{[^}]+\}/bulk-action$", {"POST"}),
    ("imports confirm (202, W15-G)", r"^/imports/\{[^}]+\}/confirm$", {"POST"}),
]

# ТЗ 5.5: эти пути обязаны объявлять 202 среди ответов
EXPECT_202 = {
    r"^/rfqs/\{[^}]+\}/analyze$",
    r"^/projects/\{[^}]+\}/run-audit$",
    r"^/projects/\{[^}]+\}/as-built-analysis$",
    r"^/\{[^}]+\}/bulk-action$",
    r"^/imports/\{[^}]+\}/confirm$",
}


def _match_path(pattern: str, paths: dict) -> str | None:
    for path in paths:
        if re.match(pattern, path):
            return path
    return None


def _request_no_auth(base: str, method: str, path: str) -> int:
    """Статус запроса без Authorization (ожидаем 401 — не 200/404)."""
    url = base + path
    data = b"{}" if method in ("POST", "PUT", "PATCH") else None
    content_type = "application/json" if data else None
    req = urllib.request.Request(url, data=data, method=method)
    if content_type:
        req.add_header("Content-Type", content_type)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except Exception:  # noqa: BLE001 — сеть/таймаут считаем нарушением ниже
        return -1


def run_check(base: str, openapi_url: str) -> tuple[int, list[str]]:
    with urllib.request.urlopen(openapi_url, timeout=15) as resp:
        spec = json.loads(resp.read().decode())
    # Пути в OpenAPI включают префикс /api/v1 — нормализуем к относительному виду
    paths = {p.replace("/api/v1", "", 1) if p.startswith("/api/v1/") else p: v
             for p, v in (spec.get("paths") or {}).items()}
    failures: list[str] = []

    for name, pattern, methods in W15_CONTRACT:
        matched = _match_path(pattern, paths)
        if not matched:
            failures.append(f"FAIL путь отсутствует в OpenAPI: {name} (/{pattern})")
            continue
        declared = set((paths[matched] or {}).keys()) & {"get", "post", "put", "patch", "delete"}
        missing = {m.lower() for m in methods} - declared
        if missing:
            failures.append(f"FAIL методы {sorted(m.upper() for m in missing)} не объявлены: {name} → {matched}")
        if pattern in EXPECT_202 and "202" not in json.dumps(paths[matched].get("post", {}).get("responses", {})):
            failures.append(f"FAIL 202-паттерн (ТЗ 5.5): {name} → {matched} не объявляет 202")

    # 401 без токена на GET/POST репрезентативного набора (правила авторизации)
    probe = [
        ("GET", "/invoices"), ("POST", "/invoices"), ("GET", "/saved-views"),
        ("GET", "/admin/retention-policy"), ("PUT", "/admin/retention-policy"),
        ("POST", "/admin/retention/apply"), ("GET", "/workflows/versions"),
        ("POST", "/workflows/activate"), ("GET", "/ai/evaluation/datasets"),
        ("GET", "/ai/evaluation/gate-status"), ("POST", "/ai/evaluation/compare"),
        ("GET", "/integrations/transports"), ("GET", "/integrations/dlq"),
        ("POST", "/integrations/supplier/import"),
        ("POST", "/integrations/email/mime-inbound"),
        ("GET", "/documents"), ("GET", "/jobs/nonexistent-probe"),
    ]
    for method, path in probe:
        status = _request_no_auth(base, method, path)
        if status != 401:
            failures.append(f"FAIL 401 без токена: {method} {path} → {status}")

    return (1 if failures else 0), failures


def main() -> int:
    parser = argparse.ArgumentParser(description="W15 contract check (R-05-063)")
    parser.add_argument("--json", dest="json_path", default=None,
                        help="сохранить отчёт в JSON-файл")
    args = parser.parse_args()

    with isolated_backend() as mc:
        print(f"Изолированный контур: {mc.base}")
        root = mc.base.rsplit("/api/v1", 1)[0]  # OpenAPI вне префикса /api/v1: /api/openapi.json
        code, failures = run_check(mc.base, root + "/api/openapi.json")

    report = {"total_checks": len(W15_CONTRACT) + 17, "failures": failures,
              "result": "PASS" if code == 0 else "FAIL"}
    if args.json_path:
        Path(args.json_path).write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                        encoding="utf-8")
    if code == 0:
        print(f"CONTRACT CHECK: PASS — {len(W15_CONTRACT)} путей/методов + 401-пробы сошлись")
    else:
        print(f"CONTRACT CHECK: FAIL — {len(failures)} нарушений:")
        for line in failures:
            print(" ", line)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
