"""Smoke-контур MODULCONTROL — общий каркас (P0-1).

Назначение: минимальный защитный слой, который не позволяет P0-доработкам
сломать основной workflow (quote, margin guard, approvals, project creation,
demand, delivery audit, issues, project closure).

Принципы:
- прогон по живому HTTP API бэкенда (3010) — проверяется весь стек:
  auth, tenant guard, статус-машины, ворота, аудит;
- изоляция от демо-стенда: всё выполняется в отдельной SMOKE-организации
  (register-or-login фиксированного пользователя smoke@modulcontrol.test);
- идемпотентность: перед прогоном SMOKE-хвосты прошлых прогонов удаляются
  через API (children-first); остатки (issues/shortages/approvals — без
  DELETE-эндпоинтов) живут только внутри SMOKE-организации;
- никаких процентов готовности: только PASSED / FAILED / KNOWN_CONFLICT
  по каждому шагу и итог вердиктом.

Запуск: /home/z/.venv/bin/python3 tests/smoke/run_smoke.py
"""
from __future__ import annotations

import datetime as dt
import functools
import json
import os
import traceback
from dataclasses import dataclass, field
from typing import Any

import httpx

# P0-интеграция (15.10.2026): живой контур :3010 по умолчанию ЗАПРЕЩЁН.
# Прогон smoke-набора возможен ТОЛЬКО на изолированном backend (run_isolated.py
# выставляет MC_SMOKE_BASE/MC_SMOKE_HEALTH на случайный порт + tempdir-БД).
# Молчаливый fallback на :3010 создавал риск записи в живой контур (§0.2
# P0 INTEGRITY HARDENING) — теперь отсутствие явной цели = отказ на старте.
BASE = os.environ.get("MC_SMOKE_BASE", "")
HEALTH_URL = os.environ.get("MC_SMOKE_HEALTH", "")
if not BASE or ":3010" in BASE or ":3010" in HEALTH_URL:
    raise RuntimeError(
        "MC_SMOKE_BASE не задан или указывает на живой :3010. Прогон smoke-набора "
        "разрешён только через tests/run_isolated.py (изолированный контур); "
        "прямые прогоны против живого backend запрещены (P0 INTEGRITY HARDENING §0.2)")
SMOKE_EMAIL = os.environ.get("MC_SMOKE_EMAIL", "smoke@modulcontrol.ru")
SMOKE_PASSWORD = os.environ.get("MC_SMOKE_PASSWORD", "smoke-modul-2026")
SMOKE_ORG = "SMOKE Контур MODULCONTROL"
REPORT_PATH = os.environ.get(
    "MC_SMOKE_REPORT",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "last_report.json"))

RUN_ID = f"SMOKE-{dt.datetime.now():%Y%m%d-%H%M%S}"


# ---------------------------------------------------------------- harness

@dataclass
class Check:
    scenario: str
    name: str
    status: str  # PASSED | FAILED | KNOWN_CONFLICT
    detail: str = ""


@dataclass
class Runner:
    checks: list[Check] = field(default_factory=list)
    current_scenario: str = "—"

    def check(self, name: str, passed: bool, detail: str = "") -> bool:
        self.checks.append(Check(self.current_scenario, name,
                                 "PASSED" if passed else "FAILED", detail))
        mark = "PASS" if passed else "FAIL"
        print(f"    [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
        return passed

    def known_conflict(self, name: str, detected: bool, detail: str = "") -> None:
        """Проверка известного CONFLICT (зафиксирован аудитом, чинится отдельной P0-задачей).

        Не роняет прогон: если CONFLICT всё ещё воспроизводится — статус KNOWN_CONFLICT;
        если вдруг перестал воспроизводиться (починен) — FAILED, чтобы убрать запись
        из списка известных и переработать проверку.
        """
        status = "KNOWN_CONFLICT" if detected else "FAILED"
        self.checks.append(Check(self.current_scenario, name, status, detail))
        print(f"    [{status}] {name}" + (f" — {detail}" if detail else ""))

    @property
    def failed(self) -> list[Check]:
        return [c for c in self.checks if c.status == "FAILED"]

    @property
    def known(self) -> list[Check]:
        return [c for c in self.checks if c.status == "KNOWN_CONFLICT"]


class StepFailure(RuntimeError):
    """Фатальный сбой шага: продолжать сценарий бессмысленно."""


# ---------------------------------------------------------------- HTTP client

class Api:
    """Тонкий клиент API с единым конвертом {data, meta} / {error}."""

    def __init__(self, token: str | None = None):
        # MASTER SPEC W9: base_url читается на каждый экземпляр — тесты,
        # поднимающие СОБСТВЕННЫЕ изолированные контуры (multi-contour),
        # переключают os.environ["MC_SMOKE_BASE"] перед Api(); для обычных
        # наборов значение идентично BASE (env выставлен до импорта).
        base = os.environ.get("MC_SMOKE_BASE") or BASE
        self.http = httpx.Client(base_url=base, timeout=30.0)
        if token:
            self.http.headers["Authorization"] = f"Bearer {token}"

    def req(self, method: str, path: str, json: Any = None,
            expect: int | tuple[int, ...] = 200) -> tuple[int, dict]:
        allowed = (expect,) if isinstance(expect, int) else expect
        resp = self._send(method, path, json, allowed)
        try:
            body: dict = resp.json()
        except Exception as exc:  # pragma: no cover
            raise StepFailure(f"{method} {path}: не-JSON ответ ({exc})") from exc
        return resp.status_code, body

    def _send(self, method: str, path: str, json: Any,
              allowed: tuple[int, ...]) -> Any:
        """Отправка с ретраем 429 (sliding-window лимит 600/мин на все /api/v1)
        и с однократным ретраем транспортных ошибок (connection reset/timeout).

        Полный прогон 16 сценариев делает >600 запросов в минуту — 429 между
        сценариями это артефакт объёма прогона, а не дефект API: ждём
        Retry-After и повторяем (производственный лимит не трогаем).
        Connection reset / таймаут в песочнице — артефакт самовосстановления
        supervisor'а под нагрузкой (uvicorn пересоздаётся, keep-alive
        соединения старого процесса сбрасываются): один повтор на запрос.
        """
        import time as _time

        last_transport_error: Exception | None = None
        for attempt in range(3):
            try:
                resp = self.http.request(method, path, json=json)
            except (httpx.TransportError, httpx.StreamError) as exc:
                last_transport_error = exc
                if attempt < 2:
                    print(f"    [{type(exc).__name__}] {method} {path} — ожидание 2с и повтор")
                    _time.sleep(2.0)
                    continue
                raise StepFailure(f"{method} {path}: транспортная ошибка ({exc})") from exc
            if resp.status_code == 429 and attempt < 2:
                try:
                    retry_after = float(resp.headers.get("Retry-After") or 5)
                except Exception:
                    retry_after = 5.0
                print(f"    [429] {method} {path} — ожидание {retry_after:g}с и повтор")
                _time.sleep(min(retry_after, 65.0) + 0.5)
                continue
            if resp.status_code not in allowed:
                detail = resp.text[:300]
                raise StepFailure(f"{method} {path} → {resp.status_code} (ожидался {allowed}): {detail}")
            return resp
        raise StepFailure(f"{method} {path}: недостижимо (last={last_transport_error})")

    def data(self, method: str, path: str, json: Any = None,
             expect: int | tuple[int, ...] = 200) -> Any:
        return self.req(method, path, json=json, expect=expect)[1].get("data")

    def try_req(self, method: str, path: str, json: Any = None) -> tuple[int, dict]:
        """Как req, но любой статус считается валидным (для проверок ожидаемых ошибок).
        429 — не ожидаемый статус: ретраится тем же механизмом."""
        resp = self._send(method, path, json, tuple(range(100, 600)))
        try:
            return resp.status_code, resp.json()
        except Exception:
            return resp.status_code, {}

    def error_code(self, method: str, path: str, json: Any = None) -> tuple[int, str]:
        status, body = self.try_req(method, path, json)
        return status, (body.get("error") or {}).get("code", "")


def _items_payload(body: dict) -> list[dict]:
    data = body.get("data")
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        items = data.get("items")
        if isinstance(items, list):
            return items
    return []


# ---------------------------------------------------------------- auth + isolation

def register_or_login(api: Api) -> str:
    """SMOKE-организация: register при первом прогоне, login при последующих."""
    status, body = api.try_req("POST", "/auth/register", {
        "email": SMOKE_EMAIL, "password": SMOKE_PASSWORD,
        "first_name": "Smoke", "last_name": "Контур",
        "organization_name": SMOKE_ORG,
    })
    if status == 200:
        return body["data"]["access_token"]
    if status == 409:  # USER_EXISTS — организация уже создана прошлым прогоном
        status, body = api.try_req("POST", "/auth/login",
                                   {"email": SMOKE_EMAIL, "password": SMOKE_PASSWORD})
        if status == 200:
            return body["data"]["access_token"]
        raise StepFailure(f"SMOKE-пользователь существует, но login не удался: {status} {body}")
    raise StepFailure(f"register → неожиданный статус {status}: {str(body)[:300]}")


def approve_request_for_order(api: Api, pr_id: str) -> None:
    """Легальный путь заявки к согласованию (P1-2): DRAFT → IN_REVIEW → APPROVED.

    APPROVED — единственный статус, из которого place-order разрешён
    (state machine PROCUREMENT_REQUEST; IN_REVIEW → APPROVED требует
    procurement.approve). У SMOKE-пользователя (OWNER) право есть.
    """
    api.data("PATCH", f"/procurement-requests/{pr_id}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr_id}", {"status": "APPROVED"})


# Удаление SMOKE-хвостов: children-first (порядок важен и для before_delete-гардов).
PURGE_ORDER = [
    ("deliveries", ("number", "waybill_number")),
    ("purchase-orders", ("number",)),
    ("procurement-requests", ("number",)),
    ("specifications", ("name",)),
    ("projects", ("name", "number")),
    ("contracts", ("name", "number")),
    ("quotes", ("title", "number")),
    ("rfqs", ("title", "number")),
    ("leads", ("name",)),
    ("clients", ("name",)),
    ("suppliers", ("name",)),
    ("equipment", ("name",)),
    # P0-5: склады smoke-прогонов (остатки stock-items не именованы — живут
    # в изолированной SMOKE-организации и не мешают прогонам: новая позиция
    # оборудования = новый UNIQUE-ключ (warehouse, equipment))
    ("warehouses", ("name",)),
]


def purge_smoke_leftovers(api: Api) -> int:
    """Удалить сущности прошлых прогонов (префикс SMOKE-). Возвращает сколько удалено.

    Ошибки удаления игнорируются (запись может защищаться гардом) — на
    детерминизм текущего прогона это не влияет: сценарии работают только
    с созданными в этом прогоне id.
    """
    removed = 0
    for resource, fields in PURGE_ORDER:
        try:
            rows = _items_payload(api.req("GET", f"/{resource}?page=1&page_size=100")[1])
        except StepFailure:
            continue
        for row in rows:
            values = " ".join(str(row.get(f) or "") for f in fields)
            if not values.startswith("SMOKE-"):
                continue
            try:
                api.req("DELETE", f"/{resource}/{row['id']}")
                removed += 1
            except StepFailure:
                pass
    return removed


# ---------------------------------------------------------------- report

def write_report(runner: Runner, extra: dict[str, Any]) -> None:
    report = {
        "run_id": RUN_ID,
        "base": BASE,
        "total": len(runner.checks),
        "passed": sum(1 for c in runner.checks if c.status == "PASSED"),
        "failed": len(runner.failed),
        "known_conflicts": len(runner.known),
        "checks": [c.__dict__ for c in runner.checks],
        **extra,
    }
    with open(REPORT_PATH, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)


def print_summary(runner: Runner) -> int:
    scenarios: dict[str, list[Check]] = {}
    for c in runner.checks:
        scenarios.setdefault(c.scenario, []).append(c)
    print("\n" + "=" * 72)
    for name, checks in scenarios.items():
        failed = [c for c in checks if c.status == "FAILED"]
        known = [c for c in checks if c.status == "KNOWN_CONFLICT"]
        verdict = "FAILED" if failed else ("KNOWN_CONFLICT" if known else "PASSED")
        print(f"{verdict:15} {name}: {len(checks) - len(failed) - len(known)}/{len(checks)} ok"
              + (f", known_conflicts: {len(known)}" if known else ""))
        for c in failed:
            print(f"                 x {c.name}: {c.detail}")
        for c in known:
            print(f"                 ! {c.name} (известный CONFLICT): {c.detail}")
    print("=" * 72)
    total, failed, known = len(runner.checks), len(runner.failed), len(runner.known)
    print(f"ИТОГО: {total - failed - known}/{total} шагов ok"
          f", failed={failed}, known_conflicts={known}")
    print(f"Отчёт: {REPORT_PATH}")
    return 1 if failed else 0


def scenario(fn):
    """Декоратор сценария: фатальный сбой шага не останавливает остальные сценарии."""
    @functools.wraps(fn)
    def wrapper(runner: Runner, api: Api, ctx: dict):
        runner.current_scenario = (fn.__doc__ or fn.__name__).split("—")[0].strip()
        print(f"\n▶ {runner.current_scenario}")
        try:
            fn(runner, api, ctx)
        except StepFailure as exc:
            runner.check("сценарий выполнен полностью", False, str(exc))
        except Exception as exc:  # pragma: no cover
            runner.check("неожиданное исключение", False,
                         f"{exc} | {traceback.format_exc()[-400:]}")
    return wrapper
