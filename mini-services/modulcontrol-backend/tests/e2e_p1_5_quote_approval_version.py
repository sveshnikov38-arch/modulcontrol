#!/usr/bin/env python3
"""E2E (P1-5): QUOTE APPROVAL ↔ VERSION — одобрение привязано к версии КП.

Доказываемая цепочка:

  КП v1 → submit-approval → APPROVE
    → КП APPROVED, v1 APPROVED (привязка версии в payload согласования)
  → создание v2 (изменение контента)
    → v1 становится SUPERSEDED (история сохраняется)
    → КП возвращается в DRAFT (одобрение НЕ наследуется новой версией молча)
    → отправка неутверждённого контента невозможна (DRAFT→SENT = 422)
  → повторный submit-approval (по v2) → APPROVE
    → КП APPROVED, v2 APPROVED (утверждена именно просмотренная версия)
  → submit-approval → создание v3
    → PENDING-согласование отменяется (пересмотр) → решение по нему невозможно

Запуск: /home/z/.venv/bin/python3 tests/e2e_p1_5_quote_approval_version.py
Изоляция: SMOKE-организация (register_or_login из smoke_common).
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke"))

import datetime as dt  # noqa: E402

from smoke_common import Api, register_or_login  # noqa: E402

TAG = f"P15-{dt.datetime.now():%Y%m%d-%H%M%S}"
failures: list[str] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def versions_of(api: Api, quote_id: str) -> dict[int, dict]:
    rows = api.data("GET", f"/quotes/{quote_id}/versions")
    return {v["version_number"]: v for v in rows}


def items_payload(margin_kind: str) -> list[dict]:
    """Позиции с достаточной маржей (margin_kind=ok) и критически низкой (low)."""
    if margin_kind == "ok":
        return [{"description": f"{TAG} Насос", "quantity": 10, "cost_price": 1000,
                 "markup_percent": 30}]
    return [{"description": f"{TAG} Насос low", "quantity": 10, "cost_price": 1000,
             "markup_percent": 3}]


def main() -> int:
    api = Api(register_or_login(Api()))

    print("\n▶ 1. КП v1: создание → согласование → APPROVED")
    quote = api.data("POST", "/quotes", {"title": f"{TAG} КП"})
    v1 = api.data("POST", f"/quotes/{quote['id']}/versions",
                  {"items": items_payload("ok"), "change_note": "v1"})
    # W17-FINAL S5: поиск по approval_id из ответа submit-approval (детерминизм):
    # движок правил может асинхронно создать доп. PENDING-заявку по этому КП,
    # и поиск по entity_id хватает новую (created_at DESC) запись без пиннинга.
    _sub = api.data("POST", f"/quotes/{quote['id']}/submit-approval", {"reason": "P1-5 e2e"})
    pendings = api.data("GET", "/approval-requests")
    approval = next(a for a in pendings if a["id"] == _sub["approval_id"])
    pinned = (approval.get("payload") or {}).get("quote_version_id")
    check("согласование привязано к версии (payload.quote_version_id = v1)",
          pinned == v1["version_id"], f"pinned={pinned}, v1={v1['version_id']}")
    api.data("POST", f"/approval-requests/{approval['id']}/approve", {"decision": "APPROVE"})
    q = api.data("GET", f"/quotes/{quote['id']}")
    vs = versions_of(api, quote["id"])
    check("после решения: КП APPROVED", q.get("status") == "APPROVED", f"status={q.get('status')}")
    check("после решения: v1 APPROVED", vs[1]["status"] == "APPROVED", f"v1={vs[1]['status']}")

    print("\n▶ 2. Изменение контента: v2 — одобрение v1 НЕ наследуется")
    v2 = api.data("POST", f"/quotes/{quote['id']}/versions",
                  {"items": [{"description": f"{TAG} Насос v2", "quantity": 12,
                              "cost_price": 1000, "markup_percent": 30}],
                   "change_note": "v2 — количество 10 → 12"})
    q = api.data("GET", f"/quotes/{quote['id']}")
    vs = versions_of(api, quote["id"])
    check("v2 создана", v2["version_number"] == 2, f"v2={v2.get('version_number')}")
    check("КП returned в DRAFT (одобрение не распространяется молча)",
          q.get("status") == "DRAFT", f"status={q.get('status')}")
    check("v1 → SUPERSEDED (история сохранена)", vs[1]["status"] == "SUPERSEDED",
          f"v1={vs[1]['status']}")
    check("v2 DRAFT (не унаследовала APPROVED)", vs[2]["status"] == "DRAFT", f"v2={vs[2]['status']}")
    check("ответ create_version сигнализирует инвалидацию", v2.get("approval_invalidated") is True,
          str(v2.get("approval_invalidated")))

    print("\n▶ 3. Отправка неутверждённого контента невозможна")
    st, body = api.try_req("POST", f"/quotes/{quote['id']}/transition", {"to_status": "SENT"})
    check("DRAFT→SENT заблокирован статус-машиной (422)", st == 422,
          f"status={st}, body={str(body)[:120]}")

    print("\n▶ 4. Повторное согласование по v2: утверждена именно просмотренная версия")
    _sub2 = api.data("POST", f"/quotes/{quote['id']}/submit-approval", {"reason": "P1-5 e2e v2"})
    pendings = api.data("GET", "/approval-requests")
    approval2 = next(a for a in pendings if a["id"] == _sub2["approval_id"])
    check("новое согласование привязано к v2",
          (approval2.get("payload") or {}).get("quote_version_id") == v2["version_id"])
    api.data("POST", f"/approval-requests/{approval2['id']}/approve", {"decision": "APPROVE"})
    q = api.data("GET", f"/quotes/{quote['id']}")
    vs = versions_of(api, quote["id"])
    check("КП снова APPROVED (по v2)", q.get("status") == "APPROVED", f"status={q.get('status')}")
    check("v2 APPROVED", vs[2]["status"] == "APPROVED", f"v2={vs[2]['status']}")
    check("v1 остаётся SUPERSEDED (переписана не была)", vs[1]["status"] == "SUPERSEDED")

    print("\n▶ 5. Контент изменился при активном согласовании → пересмотр")
    _sub3 = api.data("POST", f"/quotes/{quote['id']}/submit-approval", {"reason": "P1-5 e2e v3"})
    pendings = api.data("GET", "/approval-requests")
    approval3 = next(a for a in pendings if a["id"] == _sub3["approval_id"])
    check("PENDING-согласование создано", approval3["status"] == "PENDING")
    api.data("POST", f"/quotes/{quote['id']}/versions",
             {"items": items_payload("ok"), "change_note": "v3 — контент изменился"})
    pendings_after = api.data("GET", "/approval-requests")
    still_pending = [a for a in pendings_after if a["id"] == approval3["id"]]
    check("PENDING-согласование отменено при изменении контента (пересмотр)",
          not still_pending, f"pending={[a['id'] for a in still_pending]}")
    st, body = api.try_req("POST", f"/approval-requests/{approval3['id']}/approve",
                           {"decision": "APPROVE"})
    msg = str((body.get("error") or {}).get("message", ""))
    check("решение по устаревшему согласованию невозможно (422: версия изменилась)",
          st == 422 and "устарело" in msg, f"status={st}, body={msg[:150]}")

    print("\n" + "=" * 72)
    if failures:
        for f in failures:
            print(f"  FAILED: {f}")
        print(f"ИТОГО P1-5: FAILED ({len(failures)})")
        return 1
    print("E2E P1-5: ALL CHECKS PASSED ✓")
    print("Одобрение КП привязано к версии; изменение контента инвалидирует "
          "одобрение; отправка неутверждённого контента невозможна.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
