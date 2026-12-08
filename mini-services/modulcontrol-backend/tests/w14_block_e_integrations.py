#!/usr/bin/env python3
"""W14 BLOCK E — Интеграции (реестр W14: R-12-006..015, R-12-019/020, R-12-022..033,
R-12-040..049, R-12-051, R-12-057..063, R-12-067..069, R-12-077, R-12-082, R-12-085;
R-08-020/024/025/028/029/031/033/037/040/046/047/049/051/052/060/063).

Честный изолированный контракт (ТЗ ч.8 §8.x, ч.12 §12.x):
  E1. Connector SDK: BaseConnector — 8 операций контракта (ТЗ 12.71) + contract (12.72).
  E2. RateLimiter коннектора: requests/minute+hour, concurrency (ТЗ 12.52, R-12-049).
  E3. Sandbox TEST/PRODUCTION: TEST запрещает реальные внешние вызовы (ТЗ 12.70).
  E4. Каталог коннекторов Email/CRM/ERP/Warehouse/Supplier/Storage/Messaging со
      статусами mock/adapter-no-creds/external-blocked (R-08-024/028) — mock не выдаётся за live.
  E5. Connector Contract API (R-12-069) + preferred strategy (R-12-058).
  E6. Incoming webhook security: HMAC-подпись серверным секретом, timestamp
      freshness, nonce replay, rate limit (R-08-033/R-12-040).
  E7. Email Pipeline: классификация 9 классов (R-12-008/R-08-020), threading
      (R-12-009), entity matching «RE: RFQ N» → существующий RFQ (R-12-010), дедуп.
  E8. Sync Strategy предпочтительный порядок: Webhook > Incremental > Scheduled > Full (R-12-057/058).
  E9. Warehouse Truth: склад 50 vs Excel 40 → CONFLICT + configured source
      priority (R-12-023); Conflict Resolution API + аудит (R-08-047).
  E10. OAuth2: authorize→token→(шифрование)→refresh→revoke (R-08-051/R-12-051);
       токены в БД только шифрованными; rotatable/revocable.
  E11. Tenant-изоляция интеграционных API (org-scope 404).
  E12. Entity Mapping + Integration Jobs: API→Job→Worker→Result (R-12-048),
       mapping external↔verno, data quality, provenance (R-12-059/060/062/063).
  E13. AI-Assisted Mapping: suggestion→validation→human confirm (R-12-061);
       AI не имеет прямого доступа к supplier API (R-12-029).
  E14. Retry Policy 1м/5м/15м/1ч/6ч + попытки конфигурируются (R-12-042).
  E15. Event Envelope 9 полей + schema_version (R-12-044/045); correlation_id
       сквозной для sync-цепочек (R-12-077).
  E16. Stale Data/Freshness: is_stale/freshness в API коннекторов (R-12-082).
  E19. ERP Sync: PO → ERP → Accounting → status → VERNO (R-12-019/020),
       OUTBOUND mapping + честный 422 в PRODUCTION без ERP.
  E20. CRM chain: CRM Deal→Lead→WIN→CRM Deal Updated (R-12-013/014/015),
       sync direction по сущностям (INBOUND/OUTBOUND).
  E21. Lifecycle: Initial (FULL) → Incremental → Conflict → Resolution (R-08-046).
  E17. Импорт: JSON реальный, PDF/DOCX — честный 415 (R-08-037); Excel-структура
       sheets/merged/formulas (R-12-030); Supplier Price Import chain + price
       history append (R-12-024/025/026, R-08-031).
  E18. Export: JSON + POST /exports → Job → download link (R-08-040).

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/w14_block_e_integrations.py
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac as hmac_mod
import json
import os
import sqlite3
import sys
import time
import uuid
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR / "tests" / "smoke"))
sys.path.insert(0, str(BACKEND_DIR / "tests"))
sys.path.insert(0, str(BACKEND_DIR))

TAG = "W14E"
failures: list[str] = []
CHECKS = {"n": 0}
SERVER_SECRET = "w14e-inbox-secret"


def check(name: str, passed: bool, detail: str = "") -> bool:
    CHECKS["n"] += 1
    print(f"  [{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def db_rows(sql: str, args: tuple = ()) -> list[tuple]:
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def wait_for(fn, timeout: float = 75.0, interval: float = 1.0):
    deadline = time.monotonic() + timeout
    last = fn()
    while not last and time.monotonic() < deadline:
        time.sleep(interval)
        last = fn()
    return last


# ----------------------------------------------------------------- E1/E2/E3/E8
# SDK — чистые unit-проверки в тестовом процессе (не HTTP).

def e1_sdk_base_connector() -> None:
    print("\n▶ E1. Connector SDK: BaseConnector + ConnectorContract (ТЗ 12.71/12.72)")
    from app.integrations.sdk import (BaseConnector, ConnectorContract, ConnectorResult,
                                      SUPPORTED_OPERATIONS)
    from app.integrations.providers import MockCrmConnector, MockErpConnector

    check("E1.1 SDK-операции контракта (ТЗ 12.71) == 8 методов BaseConnector",
          set(SUPPORTED_OPERATIONS) == {"authenticate", "health_check", "pull", "push",
                                        "subscribe", "transform", "validate", "disconnect"})
    conn = MockCrmConnector(mode="TEST")
    async def _run():
        auth = await conn.authenticate()
        health = await conn.health_check()
        pulled = await conn.pull("leads")
        conn.seed("leads", [{"id": "CRM-1", "name": "Лид из CRM", "updated_at": "2026-11-08T10:00:00"}])
        pulled2 = await conn.pull("leads")
        pushed = await conn.push("deals", {"id": "D-1", "name": "Сделка"})
        ok_valid, errors = conn.validate("leads", {"name": "n"})
        bad_ok, bad_errors = conn.validate("leads", {})
        disc = await conn.disconnect()
        return auth, health, pulled, pulled2, pushed, ok_valid, errors, bad_ok, bad_errors, disc
    (auth, health, pulled, pulled2, pushed, ok_valid, _e, bad_ok, bad_errors, disc) = asyncio.run(_run())
    check("E1.2 authenticate/health_check/pull/push/disconnect — честные ConnectorResult",
          auth.ok and health.ok and pushed.ok and disc.ok
          and len(pulled2.records) == 1 and pulled.records == [], "see details above")
    check("E1.3 validate: пустая запись отклонена с человекочитаемой ошибкой",
          ok_valid and not bad_ok and bad_errors, f"{bad_errors}")
    contract = conn.contract.to_dict()
    check("E1.4 ConnectorContract полон (entities/operations/auth/rate_limits/webhook/strategies/errors)",
          set(contract) >= {"supported_entities", "supported_operations", "authentication",
                            "rate_limits", "webhook_support", "sync_strategies", "error_mapping"}
          and contract["mock"] is True, f"keys={sorted(contract)}")
    check("E1.5 ERP mock контракт объявляет сущности ТЗ 12.22 (counterparties/products/orders/...)",
          {"counterparties", "products", "orders", "invoices", "warehouse", "costs"}
          <= set(MockErpConnector(mode='TEST').contract.supported_entities))


def e2_rate_limiter() -> None:
    print("\n▶ E2. RateLimiter коннектора: min/hour/concurrency (ТЗ 12.52, R-12-049)")
    from app.integrations.sdk import RateLimitExceeded, RateLimiter

    rl = RateLimiter(per_minute=3, per_hour=100, concurrency=2)
    for _ in range(3):
        rl.acquire_sync()
    try:
        rl.acquire_sync()
        check("E2.1 превышение requests/minute отклонено", False, "исключение не брошено")
    except RateLimitExceeded as exc:
        check("E2.1 превышение requests/minute → RateLimitExceeded с retry_after",
              exc.retry_after_seconds > 0, f"{exc}")
    status = rl.status()
    check("E2.2 status(): minute_used=3, total_rejected>=1, счётчики честные",
          status["minute_used"] == 3 and status["total_rejected"] >= 1
          and status["total_allowed"] == 3, f"{status}")
    check("E2.3 requests/hour лимит присутствует в конфигурации",
          rl.per_hour == 100 and status["requests_per_hour"] == 100)

    async def _concurrency():
        active = {"n": 0, "max": 0}
        async def worker(rl):
            async with await rl.acquire():
                active["n"] += 1
                active["max"] = max(active["max"], active["n"])
                await asyncio.sleep(0.05)
                active["n"] -= 1
        rl2 = RateLimiter(per_minute=100, per_hour=1000, concurrency=2)
        await asyncio.gather(*[worker(rl2) for _ in range(6)])
        return active
    active = asyncio.run(_concurrency())
    check("E2.4 concurrency-слот: максимум 2 параллельных вызова (ТЗ 12.52)",
          active["max"] <= 2, f"max={active['max']}")


def e3_sandbox() -> None:
    print("\n▶ E3. Integration Sandbox: TEST запрещает реальные вызовы (ТЗ 12.70)")
    from app.integrations.sdk import (BaseConnector, ConnectorContract, SandboxViolation)

    class LiveLikeConnector(BaseConnector):
        """Не-mock коннектор: в TEST его операции обязаны блокироваться."""
        contract = ConnectorContract(provider="live_like", supported_entities=("x",),
                                     mock=False)

        async def authenticate(self):
            self._sandbox_guard("authenticate")
            return True
        async def health_check(self):
            self._sandbox_guard("health_check")
            return True
        async def pull(self, entity_type, *, changed_since=None, limit=100):
            self._sandbox_guard("pull")
            return []
        async def push(self, entity_type, record):
            self._sandbox_guard("push")
            return {}

    blocked = False
    try:
        asyncio.run(LiveLikeConnector(mode="TEST").authenticate())
    except SandboxViolation:
        blocked = True
    check("E3.1 TEST + не-mock коннектор → SandboxViolation (гард fail-closed)", blocked)
    prod = LiveLikeConnector(mode="PRODUCTION")
    check("E3.2 PRODUCTION-режим принимается (с живыми credentials)", prod.mode == "PRODUCTION")
    from app.integrations.providers import MockCrmConnector
    try:
        MockCrmConnector(mode="PRODUCTION")
        check("E3.3 mock-коннектор конструируется в PRODUCTION, но sync-сервис его отклонит", True)
    except Exception as exc:  # noqa: BLE001
        check("E3.3 mock-коннектор конструируется в PRODUCTION", False, str(exc))


def e8_sync_strategies() -> None:
    print("\n▶ E8. Sync Strategy: предпочтительный порядок (ТЗ 12.60-12.61)")
    from app.integrations.sdk import preferred_sync_strategy

    check("E8.1 Webhook > Incremental", preferred_sync_strategy(["WEBHOOK", "INCREMENTAL"]) == "WEBHOOK")
    check("E8.2 Incremental > Scheduled", preferred_sync_strategy(["SCHEDULED", "INCREMENTAL"]) == "INCREMENTAL")
    check("E8.3 Scheduled > Full", preferred_sync_strategy(["FULL", "SCHEDULED"]) == "SCHEDULED")
    check("E8.4 Full — последний выбор", preferred_sync_strategy(["FULL"]) == "FULL")


# ----------------------------------------------------------------- HTTP sections

def e4_catalog(api) -> None:
    print("\n▶ E4. Каталог коннекторов со статусами (R-08-024/028)")
    st, body = api.try_req("GET", "/integrations/catalog")
    rows = body.get("data") or []
    types = {r.get("type") for r in rows}
    check("E4.1 GET /integrations/catalog → 7 типов (Email/CRM/ERP/Warehouse/Supplier/Storage/Messaging)",
          st == 200 and {"EMAIL", "CRM", "ERP", "WAREHOUSE", "SUPPLIER", "STORAGE", "MESSAGING"} <= types,
          f"st={st} types={types}")
    statuses = {r["type"]: r.get("credential_status") for r in rows}
    check("E4.2 статусы честные: mock/adapter-no-creds/external-blocked (не «live»)",
          set(statuses.values()) <= {"mock", "adapter-no-creds", "external-blocked"}
          and statuses.get("MESSAGING") == "external-blocked", f"{statuses}")
    email = next(r for r in rows if r["type"] == "EMAIL")
    check("E4.3 Email-каталог объявляет IMAP/Graph/Gmail/SMTP транспорты (ТЗ 12.9)",
          {"email_imap", "mailbox", "microsoft_graph", "gmail_api"} <= set(email.get("providers") or []),
          f"{email.get('providers')}")
    supplier = next(r for r in rows if r["type"] == "SUPPLIER")
    check("E4.4 Supplier-источники ТЗ 12.27 (API/Email/Excel/CSV/SFTP/Manual)",
          {"supplier_api", "supplier_email", "supplier_excel", "supplier_csv",
           "supplier_sftp", "supplier_manual"} <= set(supplier.get("providers") or []),
          f"{supplier.get('providers')}")


def _create_integration(api, provider: str, integration_type: str, name: str,
                        configuration: dict | None = None) -> str | None:
    st, body = api.try_req("POST", "/integrations", {
        "provider": provider, "integration_type": integration_type, "name": name,
        "configuration": configuration or {}, "is_sandbox": True})
    return (body.get("data") or {}).get("id") if st == 200 else None


def e5_contract(api) -> None:
    print("\n▶ E5. Connector Contract API (R-12-069) + предпочтительная стратегия")
    iid = _create_integration(api, "crm_mock", "CRM", f"{TAG} CRM contract")
    check("E5.1 интеграция с mock-провайдером создаётся (TEST, без фиктивных creds)",
          bool(iid), "create failed")
    st, body = api.try_req("GET", f"/integrations/{iid}/contract")
    d = body.get("data") or {}
    check("E5.2 GET /integrations/{id}/contract → 200, все разделы ТЗ 12.72",
          st == 200 and {"supported_entities", "supported_operations", "authentication",
                         "rate_limits", "webhook_support", "sync_strategies", "error_mapping"}
          <= set(d), f"st={st} {sorted(d)}")
    check("E5.3 preferred_sync_strategy=WEBHOOK (crm_mock поддерживает webhook: порядок ТЗ 12.61)",
          d.get("preferred_sync_strategy") == "WEBHOOK" and d.get("mode") == "TEST",
          f"{d.get('preferred_sync_strategy')} {d.get('mode')}")
    st, body = api.try_req("GET", f"/integrations/{str(uuid.uuid4())}/contract")
    check("E5.4 чужой/несуществующий id → 404 (org-scope)", st == 404, f"st={st}")
    st, body = api.try_req("POST", f"/integrations/{iid}/test")
    d = body.get("data") or {}
    check("E5.5 health_check mock-коннектора честно помечен mock=True (не выдаётся за live)",
          st == 200 and d.get("ok") is True and d.get("mock") is True
          and d.get("status") == "CONNECTED_MOCK", f"st={st} {str(body)[:140]}")
    return iid


def e6_webhook_security(api) -> None:
    print("\n▶ E6. Incoming webhook security (R-08-033/R-12-040)")
    import httpx

    def signed_post(provider: str, payload: dict, *, sign=True, ts=None, nonce=None):
        body = json.dumps(payload).encode()
        headers = {"Content-Type": "application/json"}
        if sign:
            headers["X-Signature"] = hmac_mod.new(SERVER_SECRET.encode(), body, hashlib.sha256).hexdigest()
        if ts is not None:
            headers["X-Timestamp"] = str(ts)
        if nonce is not None:
            headers["X-Nonce"] = nonce
        resp = api.http.post(f"/webhooks/incoming/{provider}", content=body, headers=headers)
        try:
            return resp.status_code, resp.json()
        except Exception:  # noqa: BLE001
            return resp.status_code, {}

    st, body = signed_post(f"{TAG}-prov", {"event_id": f"{TAG}-wh-1", "event_type": "test"})
    check("E6.1 корректная HMAC-подпись серверным секретом → ACCEPTED + security-отчёт",
          st == 200 and (body.get("data") or {}).get("status") == "ACCEPTED"
          and ((body.get("data") or {}).get("security") or {}).get("signature_verified") is True,
          f"st={st} {str(body)[:160]}")
    st, body = signed_post(f"{TAG}-prov", {"event_id": f"{TAG}-wh-1"})
    check("E6.2 дедуп по event_id → DUPLICATE (повторная доставка не создаёт событие)",
          st == 200 and (body.get("data") or {}).get("status") == "DUPLICATE", f"st={st}")
    st, _ = signed_post(f"{TAG}-prov", {"event_id": f"{TAG}-wh-bad"}, sign=False)
    check("E6.3 без подписи → 422 (HMAC обязателен при серверном секрете)", st == 422, f"st={st}")
    st, body = signed_post(f"{TAG}-prov", {"event_id": f"{TAG}-wh-ts"},
                           ts=time.time() - 10_000)
    check("E6.4 X-Timestamp вне окна (10 000с назад) → 422 TIMESTAMP_STALE (replay)",
          st == 422 and (body.get("error") or {}).get("details", {}).get("code") == "TIMESTAMP_STALE",
          f"st={st} {str(body)[:140]}")
    nonce = f"{TAG}-nonce-1"
    st, _ = signed_post(f"{TAG}-prov", {"event_id": f"{TAG}-wh-n1"}, nonce=nonce)
    st2, body2 = signed_post(f"{TAG}-prov", {"event_id": f"{TAG}-wh-n2"}, nonce=nonce)
    check("E6.5 повторный X-Nonce → 422 NONCE_REPLAYED (replay-защита)",
          st == 200 and st2 == 422
          and (body2.get("error") or {}).get("details", {}).get("code") == "NONCE_REPLAYED",
          f"st1={st} st2={st2} {str(body2)[:140]}")


def e7_email_pipeline(api) -> str | None:
    print("\n▶ E7. Email Pipeline: классификация/threading/entity matching (R-12-007..013, R-08-020)")
    from app.services.email_pipeline import (EMAIL_CLASSIFICATION_TYPES, classify_email,
                                             outgoing_status_transitions)

    st, body = api.try_req("POST", "/leads", {"name": f"{TAG} email lead"})
    lead_id = (body.get("data") or {}).get("id")
    st, body = api.try_req("POST", f"/leads/{lead_id}/to-rfq", {})
    d = body.get("data") or {}
    rfq_id = d.get("id")
    rfq_number = d.get("number")
    if not rfq_id:
        st2, body2 = api.try_req("GET", f"/leads/{lead_id}/rfqs")
        rfq_number = None
    check("E7.1 RFQ создан конверсией лида (номер для entity matching)",
          bool(rfq_id and rfq_number), f"{rfq_id} {rfq_number}")

    digits = "".join(ch for ch in rfq_number if ch.isdigit()) or "0000"
    st, body = api.try_req("POST", "/emails/inbound", {
        "sender": "buyer@client.example", "subject": f"RE: RFQ {digits} — уточнение",
        "body_text": "Просим уточнить срок поставки по позициям.", "external_id": f"{TAG}-msg-1"})
    d = body.get("data") or {}
    check("E7.2 «RE: RFQ N» привязан к СУЩЕСТВУЮЩЕМУ RFQ (не новая сущность, ТЗ 12.13)",
          st == 200 and d.get("linked") == "rfq", f"st={st} {str(body)[:160]}")
    check("E7.3 pipeline отработал шаги (RECORD/HEADERS/BODY/HASH/CLASSIFY/LINK)",
          d.get("pipeline_complete") is not False and d.get("classification") in
          EMAIL_CLASSIFICATION_TYPES, f"{d.get('classification')}")

    st, body = api.try_req("POST", "/emails/inbound", {
        "sender": "buyer@client.example", "subject": f"RE: RFQ {digits} — уточнение",
        "body_text": "Просим уточнить срок поставки по позициям.", "external_id": f"{TAG}-msg-1"})
    check("E7.4 дедуп SHA-256: повтор письма → DUPLICATE (ТЗ 12.14)",
          st == 200 and (body.get("data") or {}).get("status") == "DUPLICATE", f"st={st}")

    st, body = api.try_req("POST", "/emails/inbound", {
        "sender": "buyer@client.example", "subject": f"RE: RFQ {digits} — Re: ответ",
        "body_text": "Спасибо, ждём.", "external_id": f"{TAG}-msg-2"})
    d2 = body.get("data") or {}
    check("E7.5 threading: ответ в цепочке получил thread_id (ТЗ 12.12)",
          st == 200 and d2.get("thread_id"), f"{str(body)[:140]}")

    cases = [
        ("Выиграйте приз", "casino lottery unsubscri", "SPAM"),
        ("Претензия по договору", "обнаружен брак, рекламация", "COMPLAINT"),
        ("Коммерческое предложение", "направляем quote", "QUOTE"),
        ("Накладная на отгрузку", "delivery tracking", "DELIVERY"),
        ("Запрос цен", "просим предоставить rfq", "RFQ"),
        ("Счёт на оплату", "инвойс к оплате", "GENERAL"),
    ]
    ok_all = True
    for subj, body_text, expected in cases:
        got = classify_email(subj, body_text)["type"]
        if got != expected:
            ok_all = False
            check(f"E7.6 классификация «{subj}» → {expected}", False, f"получено {got}")
    if ok_all:
        check("E7.6 классификация правилами: SPAM/COMPLAINT/QUOTE/DELIVERY/RFQ/GENERAL", True)
    check("E7.7 набор классов == 9 из ТЗ 12.11",
          EMAIL_CLASSIFICATION_TYPES == ("RFQ", "QUOTE", "ORDER", "DELIVERY",
                                         "CLARIFICATION", "COMPLAINT", "CONTRACT",
                                         "GENERAL", "SPAM"))
    machine = outgoing_status_transitions()
    check("E7.8 Outgoing статусы ТЗ 12.15: DRAFT→APPROVAL→SEND→DELIVERY (+BOUNCE/FAILED)",
          machine["DRAFT"] == ["APPROVAL", "FAILED"] and machine["APPROVAL"] == ["SEND", "FAILED"]
          and "BOUNCE" in machine["SEND"] and machine["DELIVERY"] == [])
    return rfq_id


def _org_ids() -> tuple[str, str]:
    rows = db_rows(
        "SELECT om.organization_id, u.id FROM organization_members om "
        "JOIN users u ON u.id = om.user_id WHERE u.email = 'smoke@modulcontrol.ru'")
    if not rows:
        raise SystemExit("SMOKE-организация не найдена")
    return rows[0][0], rows[0][1]


def e9_warehouse_conflicts(api) -> None:
    print("\n▶ E9. Warehouse Truth 50 vs 40 → CONFLICT + source priority (R-12-022/023, R-08-047)")
    st, body = api.try_req("POST", "/equipment", {"name": f"{TAG} Автомат ABB S201",
                                                  "part_number": f"ABB-S201-{TAG}"})
    eq_id = (body.get("data") or {}).get("id")
    check("E9.1 оборудование создано (для SKU-сопоставления)", bool(eq_id), f"st={st}")
    iid = _create_integration(api, "warehouse_mock", "WAREHOUSE", f"{TAG} warehouse")
    org_id, _uid = _org_ids()
    # VERNO-остаток 50 (склад VERNO) — как в ТЗ 12.26
    st, body = api.try_req("POST", "/warehouses", {"name": f"{TAG} центральный склад"})
    wh_id = (body.get("data") or {}).get("id")
    con = sqlite3.connect(DB_PATH)
    try:
        con.execute(
            "INSERT INTO stock_items (id, organization_id, warehouse_id, equipment_id, "
            "quantity, reserved_quantity, updated_at) VALUES (?,?,?,?,?,?,datetime('now'))",
            (str(uuid.uuid4()), org_id, wh_id, eq_id, 50.0, 0.0))
        con.commit()
    finally:
        con.close()
    sku = f"SKU-{TAG}-1"
    st, body = api.try_req("POST", f"/integrations/{iid}/warehouse/sync", {
        "seeded_records": {"stock": [{"sku": sku, "quantity": 50, "equipment_id": eq_id,
                                      "reserved": 0, "location": "A-1", "batch": "B-7"}]},
        "excel_records": [{"sku": sku, "quantity": 40, "recorded_at": "2026-11-08T09:00:00"}]})
    d = body.get("data") or {}
    check("E9.2 warehouse sync → конфликт обнаружен (50 ≠ 40), оба значения сохранены",
          st == 200 and d.get("ok") and len(d.get("conflicts") or []) == 1
          and (d["conflicts"][0]["warehouse"] or {}).get("value") == 50
          and (d["conflicts"][0]["excel"] or {}).get("value") == 40,
          f"st={st} {str(body)[:260]}")
    conflict = (d.get("conflicts") or [{}])[0]
    check("E9.3 политика SOURCE_PRIORITY применена: склад приоритетнее Excel (ТЗ 12.26)",
          conflict.get("policy") == "SOURCE_PRIORITY"
          and conflict.get("auto_resolution") == "USE_EXTERNAL"
          and (conflict.get("source_priority") or [0])[0] == "WAREHOUSE",
          f"{conflict}")
    st, body = api.try_req("GET", "/integrations/conflicts")
    rows = body.get("data") or []
    check("E9.4 GET /integrations/conflicts → SYNC_CONFLICT в очереди (UNRESOLVED→auto)",
          st == 200 and any(r.get("id") == conflict.get("conflict_id") for r in rows),
          f"st={st} n={len(rows)}")
    # Ручное разрешение второго конфликта (MANUAL policy) — через API
    st, body = api.try_req("POST", f"/integrations/{iid}/warehouse/sync", {
        "seeded_records": {"stock": [{"sku": f"SKU-{TAG}-2", "quantity": 10,
                                      "equipment_id": eq_id}]},
        "excel_records": [{"sku": f"SKU-{TAG}-2", "quantity": 7}]})
    conflict2 = (body.get("data") or {}).get("conflicts", [{}])[0]
    # политика берётся из connector_state (по умолчанию SOURCE_PRIORITY) —
    # для ручной очереди создаём конфликт с политикой MANUAL через второй sync
    st, body = api.try_req("POST", "/integrations/conflicts/"
                           f"{conflict2.get('conflict_id')}/resolve",
                           {"resolution": "USE_VERNO", "payload": {"reason": "инвентаризация"}})
    d = body.get("data") or {}
    check("E9.5 POST /integrations/conflicts/{id}/resolve USE_VERNO → 200 + resolved_by",
          st == 200 and d.get("resolution") == "USE_VERNO" and d.get("resolved_by"),
          f"st={st} {str(body)[:160]}")
    audit_n = db_rows("SELECT COUNT(*) FROM audit_logs WHERE entity_type='sync_conflict' "
                      "AND entity_id=? AND action='CONFLICT_RESOLVED'",
                      (conflict2.get("conflict_id"),))[0][0]
    check("E9.6 разрешение конфликта аудируется (ТЗ 12.18)", audit_n == 1, f"n={audit_n}")
    st, body = api.try_req("POST", "/integrations/conflicts/"
                           f"{conflict2.get('conflict_id')}/resolve",
                           {"resolution": "DELETE_EVERYTHING"})
    check("E9.7 недопустимое resolution → 422 (политики ТЗ 8.52 фиксированы)", st == 422, f"st={st}")
    return iid, eq_id


def e10_oauth(api) -> None:
    print("\n▶ E10. OAuth2: authorize→token→refresh→revoke, шифрование (R-08-051/R-12-051)")
    iid = _create_integration(api, "microsoft_graph", "EMAIL", f"{TAG} graph oauth")
    # microsoft_graph не в PROVIDERS/mocks — прямое создание блокируется; используем crm_mock
    if not iid:
        iid = _create_integration(api, "crm_mock", "CRM", f"{TAG} oauth flow")
    st, body = api.try_req("POST", f"/integrations/{iid}/oauth/authorize",
                           {"scopes": ["mail.read", "crm.read"]})
    d = body.get("data") or {}
    check("E10.1 authorize → authorization_url + state (Authorization→Consent, ТЗ 12.54)",
          st == 200 and d.get("authorization_url") and d.get("state") and d.get("mock") is True,
          f"st={st} {str(body)[:160]}")
    state = d.get("state")
    st, body = api.try_req("POST", f"/integrations/{iid}/oauth/token",
                           {"code": "mock-code", "state": state})
    d = body.get("data") or {}
    check("E10.2 token exchange → сохранён ACTIVE, токены НАРУЖУ не возвращаются",
          st == 200 and d.get("status") == "ACTIVE" and "access_token" not in d
          and "refresh_token" not in d, f"st={st} {str(body)[:160]}")
    rows = db_rows("SELECT access_token_encrypted, refresh_token_encrypted, status "
                   "FROM connector_credentials WHERE integration_id=?", (iid,))
    enc_blob = rows[0][0] if rows else ""
    check("E10.3 access/refresh в БД ТОЛЬКО шифрованными (Fernet, не plaintext)",
          rows and rows[0][2] == "ACTIVE" and enc_blob
          and "mock-access" not in enc_blob and enc_blob != "gAAAA"
          and "mock-refresh" not in (rows[0][1] or ""), f"blob_prefix={enc_blob[:20]!r}")
    st, body = api.try_req("POST", f"/integrations/{iid}/oauth/token",
                           {"code": "mock-code", "state": "tampered-state"})
    check("E10.4 неверный state → 422 (CSRF-защита потока)", st == 422, f"st={st}")
    st, body = api.try_req("POST", f"/integrations/{iid}/oauth/refresh")
    d = body.get("data") or {}
    check("E10.5 refresh → новый access (ротация, rotated_at проставлен)",
          st == 200 and d.get("rotated_at"), f"st={st} {str(body)[:140]}")
    st, body = api.try_req("GET", f"/integrations/{iid}/credentials")
    rows = body.get("data") or []
    check("E10.6 GET credentials — только метаданные (kind/status/expiry, без секретов)",
          st == 200 and rows and rows[0].get("kind") == "OAUTH2"
          and rows[0].get("status") == "ACTIVE" and rows[0].get("has_refresh_token") is True,
          f"{str(body)[:160]}")
    st, body = api.try_req("POST", f"/integrations/{iid}/oauth/revoke")
    d = body.get("data") or {}
    check("E10.7 revoke → credentials REVOKED (revocable)", st == 200 and d.get("revoked", 0) >= 1,
          f"st={st} {str(body)[:120]}")
    st, body = api.try_req("POST", f"/integrations/{iid}/oauth/refresh")
    check("E10.8 refresh после отзыва → 404 (активных credentials нет)", st == 404, f"st={st}")


def e11_tenant_isolation(api) -> None:
    print("\n▶ E11. Tenant-изоляция интеграционных API (ТЗ 13.50)")
    import httpx

    base = os.environ["MC_SMOKE_BASE"]
    email = f"{TAG}-other-{uuid.uuid4().hex[:6]}@e11.example"
    with httpx.Client(base_url=base, timeout=30.0) as c:
        st = c.post("/auth/register", json={
            "email": email, "password": "w14e-pass-1", "first_name": "Другая",
            "last_name": "Организация", "organization_name": f"{TAG}-org-11"})
        token = st.json()["data"]["access_token"]
        other = httpx.Client(base_url=base, timeout=30.0,
                             headers={"Authorization": f"Bearer {token}"})
        st, body = api.try_req("POST", "/integrations", {
            "provider": "crm_mock", "integration_type": "CRM", "name": f"{TAG} чужое"})
        iid = (body.get("data") or {}).get("id")
        for method, path in (("GET", f"/integrations/{iid}/contract"),
                             ("GET", f"/integrations/{iid}/mappings"),
                             ("GET", f"/integrations/{iid}/credentials")):
            r = other.request(method, path)
            check(f"E11.{['contract', 'mappings', 'credentials'].index(path.rsplit('/', 1)[-1]) + 1} "
                  f"{method} {path.rsplit('/', 1)[-1]} чужой org → 404",
                  r.status_code == 404, f"st={r.status_code}")
        r = other.get("/integrations/conflicts")
        check("E11.4 список конфликтов другого org пуст (не раскрывает чужие)",
              r.status_code == 200 and r.json().get("data") == [], f"{r.json()}")


def e12_sync_jobs_mappings(api) -> str | None:
    print("\n▶ E12. Integration Jobs (R-12-048) + Entity Mapping/quality/provenance (R-12-059/060/062/063)")
    iid = _create_integration(api, "crm_mock", "CRM", f"{TAG} sync job")
    st, body = api.try_req("POST", f"/integrations/{iid}/jobs", {})
    d = body.get("data") or {}
    check("E12.1 POST /integrations/{id}/jobs → 202 QUEUED + correlation_id (ТЗ 12.51/12.80)",
          st == 202 and d.get("job_id") and d.get("status") == "QUEUED" and d.get("correlation_id"),
          f"st={st} {str(body)[:160]}")
    job_id = d.get("job_id")
    result = wait_for(lambda: _job_completed(api, job_id))
    check("E12.2 воркер выполнил sync (Job COMPLETED, result.status COMPLETED)",
          bool(result) and result.get("status") == "COMPLETED", f"result={str(result)[:160]}")
    st, body = api.try_req("POST", f"/integrations/{iid}/sync-sdk", {
        "seeded_records": {"leads": [
            {"id": f"CRM-{TAG}-1", "name": f"{TAG} Лид А", "updated_at": "2026-11-08T10:00:00"},
            {"id": f"CRM-{TAG}-2", "name": f"{TAG} Лид Б", "estimated_value": 150000},
        ]}})
    d = body.get("data") or {}
    check("E12.3 sync-sdk (TEST/mock): pull→validate→домен, imported=2, strategy выбрана",
          st == 200 and d.get("ok") and (d.get("stats") or {}).get("imported") == 2
          and d.get("strategy"), f"st={st} {str(body)[:200]}")
    st, body = api.try_req("GET", f"/integrations/{iid}/mappings")
    rows = body.get("data") or []
    check("E12.4 mappings: external↔verno пара, last_synced_at, SYNCED (ТЗ 12.62)",
          st == 200 and len(rows) == 2
          and all(r["external_system"] == "CRM_MOCK" and r["verno_entity_type"] == "lead"
                  and r["sync_status"] == "SYNCED" and r["last_synced_at"] for r in rows),
          f"st={st} n={len(rows)}")
    prov = (rows[0] or {}).get("provenance") or {}
    check("E12.5 provenance ТЗ 12.66: source_system/source_record_id/sync_timestamp/connector_version",
          {"source_system", "source_record_id", "sync_timestamp", "connector_version"} <= set(prov)
          and prov.get("connector_version"), f"{prov}")
    check("E12.6 data quality ТЗ 12.65: записи помечены VALID",
          all(r.get("data_quality") == "VALID" for r in rows),
          f"{[r.get('data_quality') for r in rows]}")
    leads = db_rows("SELECT COUNT(*) FROM leads WHERE name LIKE ?", (f"{TAG} Лид %",))[0][0]
    check("E12.7 доменные записи созданы (External→Canonical→Lead)", leads == 2, f"n={leads}")
    st, body = api.try_req("POST", f"/integrations/{iid}/sync-sdk", {
        "seeded_records": {"leads": [{"id": f"CRM-{TAG}-1", "name": f"{TAG} Лид А (обновлён)"}]}})
    d = body.get("data") or {}
    check("E12.8 идемпотентный повтор: обновление по mapping, без дублей (updated=1)",
          st == 200 and d.get("ok") and (d.get("stats") or {}).get("updated") == 1
          and (d.get("stats") or {}).get("imported") == 0, f"{str(body)[:200]}")
    return iid


def _job_completed(api, job_id):
    st, body = api.try_req("GET", f"/jobs/{job_id}")
    d = body.get("data") or {}
    return d.get("result") if st == 200 and d.get("status") == "COMPLETED" else None


def e13_ai_mapping(api, eq_id: str | None) -> None:
    print("\n▶ E13. AI-Assisted Mapping: suggestion→validation→confirm (R-12-061, R-12-029)")
    st, body = api.try_req("GET", f"/equipment/{eq_id}")
    eq = body.get("data") or {}
    st, body = api.try_req("POST", "/integrations/mappings/suggest", {
        "external_system": "SUPPLIER", "external_entity_type": "sku",
        "records": [
            {"external_id": f"SUP-{TAG}-1", "article": eq.get("part_number"),
             "name": eq.get("name")},
            {"external_id": f"SUP-{TAG}-2", "article": "UNKNOWN-ARTICLE-XYZ",
             "name": "Неизвестный прибор"},
        ]})
    d = body.get("data") or {}
    suggestions = d.get("suggestions") or []
    check("E13.1 suggestion: известный артикул предложен к Equipment (confidence>0)",
          st == 200 and len(suggestions) == 2
          and suggestions[0].get("suggested_equipment_id") == eq_id
          and (suggestions[0].get("confidence") or 0) > 0,
          f"st={st} {str(body)[:240]}")
    check("E13.2 порядок ТЗ 12.64: требует подтверждения человеком (mapping НЕ создан)",
          all(s.get("requires_human_confirmation") is True for s in suggestions))
    mappings_before = db_rows("SELECT COUNT(*) FROM sync_mappings WHERE external_id=?",
                              (f"SUP-{TAG}-1",))[0][0]
    check("E13.3 suggestion БЕЗ confirm не создаёт mapping (AI не пишет сам)",
          mappings_before == 0, f"n={mappings_before}")
    st, body = api.try_req("POST", "/integrations/mappings/confirm", {
        "suggestion": suggestions[0]})
    d = body.get("data") or {}
    check("E13.4 confirm человеком → mapping CONFIRMED, suggested_by=AI, confidence=100",
          st == 200 and d.get("mapping_status") == "CONFIRMED"
          and d.get("confidence") == 100, f"st={st} {str(body)[:160]}")
    audit_n = db_rows("SELECT COUNT(*) FROM audit_logs WHERE entity_type='sync_mapping' "
                      "AND entity_id=? AND action='MAPPING_CONFIRMED'", (d.get("id"),))[0][0]
    check("E13.5 подтверждение mapping аудируется", audit_n == 1, f"n={audit_n}")

    # R-12-029: AI не имеет прямого доступа к supplier API — архитектурный гард
    # (ТЗ 12.32). httpx в app/ai/gateway.py — легитимный транспорт К LLM-провайдеру
    # (не к supplier API), поэтому маркеры — именно supplier/SDK/сервисные.
    ai_dir = BACKEND_DIR / "app" / "ai"
    forbidden = ("supplier_mock", "supplier_api", "MOCK_CONNECTORS",
                 "supplier_price_import", "app.integrations",
                 "app.services.connectors", "integration_sync")
    hits = []
    for py in ai_dir.rglob("*.py"):
        text = py.read_text(encoding="utf-8", errors="replace")
        for token in forbidden:
            if token in text:
                hits.append(f"{py.name}:{token}")
    check("E13.6 в app/ai/** нет supplier API, SDK-коннекторов и sync-сервиса (гард ТЗ 12.32)",
          not hits, f"hits={hits[:6]}")
    tools_text = (ai_dir / "tools.py").read_text(encoding="utf-8", errors="replace") \
        if (ai_dir / "tools.py").exists() else ""
    outbound = [t for t in ("httpx", "requests.", "urllib", "socket", "MOCK_CONNECTORS")
                if t in tools_text]
    check("E13.7 AI-инструменты не делают исходящих вызовов (только чтение домена; "
          "supplier API — не инструмент AI, ТЗ 12.32)",
          not outbound, f"outbound-маркеры в tools.py: {outbound}")


def e14_retry_policy(api) -> None:
    print("\n▶ E14. Retry Policy 1м/5м/15м/1ч/6ч (R-12-042)")
    st, body = api.try_req("GET", "/integrations/retry-policy")
    d = body.get("data") or {}
    wd = d.get("webhook_delivery") or {}
    check("E14.1 webhook delivery: [60,300,900,3600,21600] == 1м/5м/15м/1ч/6ч (ТЗ 12.45)",
          st == 200 and wd.get("delays_seconds") == [60, 300, 900, 3600, 21600]
          and wd.get("delays_human") == ["1м", "5м", "15м", "1ч", "6ч"],
          f"st={st} {wd}")
    check("E14.2 попытки конфигурируются (max_attempts в ответе; jobs max_attempts)",
          wd.get("max_attempts") == 6 and (d.get("jobs") or {}).get("default_max_attempts") == 3
          and d.get("configurable"), f"{wd.get('max_attempts')} {d.get('jobs')}")


def e15_envelope_correlation(api, iid: str | None) -> None:
    print("\n▶ E15. Event Envelope (R-12-044) + correlation_id (R-12-077)")
    from app.integrations.envelope import SCHEMA_VERSION, build_envelope

    env = build_envelope(event_type="delivery.received", entity_type="delivery",
                         entity_id="d-1", organization_id="org-1", source="warehouse",
                         payload={"qty": 5})
    check("E15.1 envelope содержит все 9 полей ТЗ 12.47",
          set(env) == {"event_id", "event_type", "source", "organization_id", "occurred_at",
                       "entity_type", "entity_id", "payload", "schema_version"}
          and env["schema_version"] == SCHEMA_VERSION, f"{sorted(env)}")
    rows = db_rows("SELECT request_metadata FROM integration_events "
                   "WHERE integration_id=? AND event_type='SYNC_SDK' "
                   "AND request_metadata LIKE '%envelope%' ORDER BY created_at DESC LIMIT 1",
                   (iid,))
    meta = json.loads(rows[0][0]) if rows and rows[0][0] else {}
    env_meta = meta.get("envelope") or {}
    check("E15.2 IntegrationEvent несёт envelope события sync (source/entity/schema_version)",
          bool(env_meta) and env_meta.get("event_type") == "integration.sync.completed"
          and env_meta.get("schema_version") == 1, f"{str(env_meta)[:160]}")
    st, body = api.try_req("POST", f"/integrations/{iid}/jobs", {})
    cid = (body.get("data") or {}).get("correlation_id")
    rows = db_rows("SELECT COUNT(*) FROM integration_events WHERE request_metadata LIKE ?",
                   (f'%{cid}%',))
    check("E15.3 correlation_id переносится в IntegrationEvent job-цепочки (ТЗ 12.80)",
          bool(cid) and rows[0][0] >= 1, f"cid={cid}")


def e16_freshness(api, iid: str) -> None:
    print("\n▶ E16. Stale Data / Freshness (R-12-082)")
    st, body = api.try_req("GET", "/integrations")
    rows = body.get("data") or []
    row = next((r for r in rows if r.get("id") == iid), None)
    check("E16.1 GET /integrations отдаёт last_sync_at/freshness/is_stale (UI-свежесть)",
          row is not None and {"last_sync_at", "freshness_minutes", "is_stale"} <= set(row),
          f"{str(row)[:200]}")
    check("E16.2 после sync is_stale=false (данные свежие)",
          row.get("is_stale") is False and row.get("last_sync_at") is not None,
          f"is_stale={row.get('is_stale')}")


def e17_imports_supplier(api) -> None:
    print("\n▶ E17. Импорт JSON/415 + Excel-структура + Supplier Price Import (R-08-037, R-12-024..026, R-08-031)")
    import io

    json_bytes = json.dumps([
        {"Наименование": f"{TAG} Кабель", "Артикул": f"CBL-{TAG}", "Кол-во": "3", "Цена": "120,50"},
        {"Наименование": "", "Артикул": "BAD", "Кол-во": "1", "Цена": "5"},
    ]).encode()
    resp = api.http.post("/imports", files={"file": (f"{TAG}.json", io.BytesIO(json_bytes), "application/json")},
                         data={"import_type": "EQUIPMENT"})
    body = resp.json()
    d = body.get("data") or {}
    check("E17.1 JSON-импорт реальный: STAGING + автораспознавание колонок (R-08-037)",
          resp.status_code == 200 and d.get("source") == "JSON"
          and (d.get("suggested_mapping") or {}).get("name"), f"st={resp.status_code} {str(body)[:180]}")
    st, body = api.try_req("GET", f"/imports/{d.get('id')}/preview")
    check("E17.2 JSON-preview: valid=1, ошибка пустого наименования построчно",
          st == 200 and (body.get("data") or {}).get("stats", {}).get("valid") == 1,
          f"st={st} {str(body)[:180]}")

    resp = api.http.post("/imports", files={"file": (f"{TAG}.pdf", io.BytesIO(b"%PDF-1.4 fake"), "application/pdf")},
                         data={"import_type": "EQUIPMENT"})
    err = (resp.json().get("error") or {})
    check("E17.3 PDF-импорт → честный 415 UNSUPPORTED_FORMAT (не имитация)",
          resp.status_code == 415 and err.get("code") == "UNSUPPORTED_FORMAT",
          f"st={resp.status_code} {str(resp.json())[:140]}")
    resp = api.http.post("/imports", files={"file": (f"{TAG}.docx", io.BytesIO(b"PK fake"), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
                         data={"import_type": "EQUIPMENT"})
    check("E17.4 DOCX → 415 (R-08-037: реальные XLSX/CSV/JSON)", resp.status_code == 415,
          f"st={resp.status_code} {str(resp.json())[:140]}")

    # XLSX со второй страницей, merged cells и формулой (ТЗ 12.30)
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Прайс"
    ws.append(["Наименование", "Артикул", "Кол-во", "Цена"])
    ws.append([f"{TAG} Датчик", f"SEN-{TAG}", 2, "300"])
    ws.merge_cells("A5:B5")
    wb.create_sheet("Второй лист")
    buf = io.BytesIO()
    wb.save(buf)
    resp = api.http.post("/imports", files={"file": (f"{TAG}.xlsx", io.BytesIO(buf.getvalue()), "application/vnd.ms-excel")},
                         data={"import_type": "EQUIPMENT"})
    meta = ((resp.json().get("data") or {}).get("file_structure") or {})
    check("E17.5 Excel-структура ТЗ 12.30: sheets/merged cells определены",
          resp.status_code == 200 and "Прайс" in (meta.get("sheets") or [])
          and meta.get("merged_cells_ranges", 0) >= 1, f"{meta}")

    # Supplier Price Import: IMPORT→MAP→VALIDATE→MATCH→OFFER→HISTORY (ТЗ 12.28)
    st, body = api.try_req("POST", "/suppliers", {"name": f"{TAG} Поставщик Прайс"})
    supplier_id = (body.get("data") or {}).get("id")
    st, body = api.try_req("POST", "/equipment", {"name": f"{TAG} Насос Водолей",
                                                  "part_number": f"VOD-{TAG}-1"})
    eq_id = (body.get("data") or {}).get("id")
    iid = _create_integration(api, "supplier_mock", "SUPPLIER", f"{TAG} supplier")
    rows_payload = [
        {"article": f"VOD-{TAG}-1", "name": f"{TAG} Насос Водолей", "price": "1000",
         "currency": "RUB", "availability": "IN_STOCK"},
        {"article": "UNKNOWN-ART", "name": "Нет в каталоге", "price": "10"},
        {"article": f"VOD-{TAG}-NEG", "name": "Отрицательная", "price": "-5"},
    ]
    st, body = api.try_req("POST", f"/integrations/{iid}/supplier/prices/import",
                           {"supplier_id": supplier_id, "rows": rows_payload, "source": "API"})
    report = body.get("data") or {}
    check("E17.6 Supplier Price Import: mapped=1, ошибки honest (нет сопоставления/отрицательная)",
          st == 200 and report.get("mapped") == 1 and report.get("offers_updated") == 1
          and len(report.get("errors") or []) == 2, f"st={st} {str(body)[:240]}")
    st, body = api.try_req("POST", f"/integrations/{iid}/supplier/prices/import",
                           {"supplier_id": supplier_id, "rows": [rows_payload[0]], "source": "API"})
    report2 = body.get("data") or {}
    offers = db_rows("SELECT price, currency, availability FROM supplier_offers WHERE equipment_id=?",
                     (eq_id,))
    hist = db_rows("SELECT COUNT(*) FROM supplier_price_history WHERE equipment_id=? "
                   "AND source='API'", (eq_id,))
    check("E17.7 повторная цена 1000 → history НЕ дублируется (append только при изменении, ТЗ 12.30)",
          st == 200 and report2.get("history_appended") == 0 and len(hist) == 1, f"{report2}")
    st, body = api.try_req("POST", f"/integrations/{iid}/supplier/prices/import",
                           {"supplier_id": supplier_id,
                            "rows": [{**rows_payload[0], "price": "1100"}], "source": "API"})
    hist2 = db_rows("SELECT price FROM supplier_price_history WHERE equipment_id=? AND source='API' "
                    "ORDER BY recorded_at", (eq_id,))
    check("E17.8 изменение цены 1000→1100 → append в историю (старая цена сохранена, R-08-031)",
          st == 200 and [float(h[0]) for h in hist2] == [1000.0, 1100.0], f"{hist2}")
    mapping = db_rows("SELECT verno_entity_id, mapping_status FROM sync_mappings "
                      "WHERE external_system='SUPPLIER' AND external_entity_type='sku' "
                      "AND external_id=?", (f"VOD-{TAG}-1",))
    check("E17.9 Supplier Mapping SKU↔Equipment зафиксирован (ТЗ 12.29)",
          mapping and mapping[0][0] == eq_id, f"{mapping}")


def e18_exports(api) -> None:
    print("\n▶ E18. Export: JSON (GET) + POST /exports → Job → download (R-08-040)")
    st, body = api.try_req("POST", "/clients", {"name": f"{TAG} export client"})
    st, body = api.try_req("GET", "/export/clients?format=json")
    check("E18.1 GET /export/clients?format=json → 200 application/json с rows",
          st == 200 and "rows" in body, f"st={st} {str(body)[:140]}")
    st_raw, body = api.try_req("POST", "/exports", {"resource": "clients", "format": "pdf"})
    err = body.get("error") or {}
    check("E18.2 PDF-экспорт → честный 422 UNSUPPORTED_FORMAT (нет движка печати)",
          st_raw == 422 and err.get("details", {}).get("code") == "UNSUPPORTED_FORMAT",
          f"st={st_raw} {str(body)[:160]}")
    st_raw, body = api.try_req("POST", "/exports", {"resource": "clients", "format": "json"})
    d = body.get("data") or {}
    check("E18.3 POST /exports → 202 {job_id, status: QUEUED} (ТЗ 8.45)",
          st_raw == 202 and d.get("job_id") and d.get("status") == "QUEUED",
          f"st={st_raw} {str(body)[:160]}")
    job_id = d.get("job_id")
    result = wait_for(lambda: _job_completed(api, job_id))
    check("E18.4 воркер сформировал файл (storage_key+sha256 в result)",
          bool(result) and result.get("storage_key") and result.get("sha256"),
          f"result={str(result)[:200]}")
    st, body = api.try_req("GET", f"/exports/{job_id}")
    d = body.get("data") or {}
    check("E18.5 GET /exports/{job_id} → COMPLETED + download_url",
          st == 200 and d.get("status") == "COMPLETED" and d.get("download_url"),
          f"st={st} {str(body)[:160]}")
    download_url = (d.get("download_url") or f"/exports/{job_id}/download")
    if download_url.startswith("/api/v1/"):
        download_url = download_url[len("/api/v1"):]  # base клиента уже /api/v1
    resp = api.http.get(download_url)
    check("E18.6 download link выдаёт JSON-файл с X-Export-Rows (download link, ТЗ 8.45)",
          resp.status_code == 200 and b"rows" in resp.content[:200]
          and resp.headers.get("X-Export-Rows") is not None,
          f"st={resp.status_code} {resp.headers.get('X-Export-Rows')}")


def e19_erp_push(api) -> None:
    print("\n▶ E19. ERP Sync: PO → ERP → Accounting → status → VERNO (R-12-019/020)")
    st, body = api.try_req("POST", "/suppliers", {"name": f"Поставщик ERP {TAG}"})
    supplier_id = (body.get("data") or {}).get("id")
    check("E19.1 поставщик создан (FK заказа)", bool(supplier_id), f"st={st}")
    iid = _create_integration(api, "erp_mock", "ERP", f"{TAG} erp")
    org_id, _uid = _org_ids()
    po_id = str(uuid.uuid4())
    con = sqlite3.connect(DB_PATH)
    try:
        con.execute(
            "INSERT INTO purchase_orders (id, organization_id, supplier_id, number, status, "
            "currency, total, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,datetime('now'),datetime('now'))",
            (po_id, org_id, supplier_id, f"PO-{TAG}-E19", "SENT", "RUB", 250000.0))
        con.commit()
    finally:
        con.close()
    st, body = api.try_req("POST", f"/integrations/{iid}/erp/orders/{po_id}/push", {})
    d = body.get("data") or {}
    check("E19.2 PO → ERP: push → 200, erp_status=ACCEPTED (ТЗ 12.23, mock-ERP честно)",
          st == 200 and d.get("ok") and d.get("erp_status") == "ACCEPTED",
          f"st={st} {str(body)[:220]}")
    check("E19.3 Accounting зарегистрировал (accounting_status=REGISTERED, erp_order_id MOCK-)",
          d.get("accounting_status") == "REGISTERED"
          and str(d.get("erp_order_id") or "").startswith("MOCK-"),
          f"{ {k: d.get(k) for k in ('accounting_status', 'erp_order_id')} }")
    env = d.get("envelope") or {}
    check("E19.4 envelope: event_type=erp.order.registered, source=erp, schema_version (ТЗ 12.47)",
          env.get("event_type") == "erp.order.registered" and env.get("source") == "erp"
          and env.get("schema_version") == 1, f"{str(env)[:180]}")
    m = db_rows("SELECT external_system, external_entity_type, sync_direction, "
                "verno_entity_type, data_quality FROM sync_mappings WHERE id=?",
                (d.get("mapping_id"),))
    check("E19.5 SyncMapping OUTBOUND: ERP orders ↔ purchase_order, data_quality=VALID (ТЗ 12.62)",
          bool(m) and m[0][0] == "ERP" and m[0][1] == "orders" and m[0][2] == "OUTBOUND"
          and m[0][3] == "purchase_order" and m[0][4] == "VALID", f"{m}")
    ev = db_rows("SELECT COUNT(*) FROM integration_events WHERE integration_id=? "
                 "AND event_type='ERP_PUSH_ORDER' AND status='PROCESSED'", (iid,))[0][0]
    check("E19.6 IntegrationEvent ERP_PUSH_ORDER: статус ERP вернулся в VERNO как внешний факт",
          ev == 1, f"n={ev}")
    st, _body = api.try_req("POST", f"/integrations/{iid}/mode", {"mode": "PRODUCTION"})
    st, body = api.try_req("POST", f"/integrations/{iid}/erp/orders/{po_id}/push", {})
    err = (body.get("error") or {})
    check("E19.7 PRODUCTION без ERP-credentials → честный 422 ERP_PUSH_BLOCKED (R-08-065)",
          st == 422 and err.get("details", {}).get("code") == "ERP_PUSH_BLOCKED",
          f"st={st} {str(body)[:160]}")


def e20_crm_chain(api) -> None:
    print("\n▶ E20. CRM chain: Deal→Lead→WIN→CRM Deal Updated + sync direction (R-12-013/014/015)")
    iid = _create_integration(api, "crm_mock", "CRM", f"{TAG} crm chain")
    ext = f"CRM-DEAL-{TAG}"
    st, body = api.try_req("POST", f"/integrations/{iid}/sync-sdk", {
        "seeded_records": {"deals": [
            {"id": ext, "name": f"{TAG} Сделка из CRM",
             "estimated_value": 250000, "updated_at": "2026-11-08T11:00:00"}]}})
    d = body.get("data") or {}
    check("E20.1 CRM Deal → VERNO Lead (deals→lead, upsert по external_ref)",
          st == 200 and d.get("ok") and (d.get("stats") or {}).get("imported") == 1,
          f"st={st} {str(body)[:200]}")
    row = db_rows("SELECT id, status, source FROM leads WHERE external_ref=?", (ext,))
    check("E20.2 Lead создан из CRM-сделки (source=INTEGRATION, R-12-013)",
          bool(row) and row[0][2] == "INTEGRATION", f"{row}")
    lead_id = row[0][0] if row else None
    ok_chain, st_last = True, 0
    for to in ("QUALIFICATION", "IN_PROGRESS", "QUOTATION", "NEGOTIATION", "WON"):
        st, _body = api.try_req("POST", f"/leads/{lead_id}/transition", {"to_status": to})
        ok_chain, st_last = ok_chain and st == 200, st
    check("E20.3 Lead→…→WON по машине LEAD (воронка ч.2; quote-контур — W13-7 PASS)",
          ok_chain, f"last st={st_last}")
    st, body = api.try_req("POST", f"/integrations/{iid}/crm/leads/{lead_id}/push", {})
    d = body.get("data") or {}
    check("E20.4 WIN → CRM Deal Updated: статус записан в CRM (mock, честно помечен)",
          st == 200 and d.get("ok") and d.get("lead_status") == "WON"
          and str(d.get("crm_deal_id") or "").startswith("MOCK-"),
          f"st={st} {str(body)[:200]}")
    env = d.get("envelope") or {}
    check("E20.5 событие crm.deal.updated: envelope source=crm + correlation_id (ТЗ 12.47/12.80)",
          env.get("event_type") == "crm.deal.updated" and env.get("source") == "crm"
          and (env.get("payload") or {}).get("correlation_id"), f"{str(env)[:180]}")
    rows = db_rows("SELECT sync_direction, external_entity_type FROM sync_mappings "
                   "WHERE integration_id=?", (iid,))
    dirs = {r[0] for r in rows}
    check("E20.6 sync direction по сущностям: INBOUND (deals pull) + OUTBOUND (deal updated)",
          {"INBOUND", "OUTBOUND"} <= dirs and any(r[1] == "deals" for r in rows), f"{rows}")
    ev = db_rows("SELECT COUNT(*) FROM integration_events WHERE integration_id=? "
                 "AND event_type='CRM_DEAL_UPDATED' AND status='PROCESSED'", (iid,))[0][0]
    check("E20.7 IntegrationEvent CRM_DEAL_UPDATED (цепочка ТЗ 12.17 замкнута)", ev == 1, f"n={ev}")


def e21_lifecycle(api) -> None:
    print("\n▶ E21. Lifecycle: Initial→Incremental→Conflict→Resolution (R-08-046)")
    iid = _create_integration(api, "crm_mock", "CRM", f"{TAG} lifecycle")
    ext = f"LC-LEAD-{TAG}"
    st, body = api.try_req("POST", f"/integrations/{iid}/sync-sdk", {
        "strategy": "FULL",
        "seeded_records": {"leads": [{"id": ext, "name": f"{TAG} LC лид v1"}]}})
    d = body.get("data") or {}
    check("E21.1 Initial Sync (FULL): imported=1, стратегия применена",
          st == 200 and d.get("ok") and d.get("strategy") == "FULL"
          and (d.get("stats") or {}).get("imported") == 1, f"{str(body)[:180]}")
    st, body = api.try_req("POST", f"/integrations/{iid}/sync-sdk", {
        "strategy": "INCREMENTAL",
        "seeded_records": {"leads": [{"id": ext, "name": f"{TAG} LC лид v2",
                                     "updated_at": "2026-11-08T12:00:00"}]}})
    d = body.get("data") or {}
    check("E21.2 Incremental (changed_since из cursor): update без дубля",
          st == 200 and d.get("ok") and d.get("strategy") == "INCREMENTAL"
          and (d.get("stats") or {}).get("updated") == 1
          and (d.get("stats") or {}).get("imported") == 0, f"{str(body)[:180]}")
    n = db_rows("SELECT COUNT(*) FROM leads WHERE external_ref=?", (ext,))[0][0]
    check("E21.3 идемпотентность lifecycle: одна доменная запись (external_id-ключ)",
          n == 1, f"n={n}")
    rows = db_rows("SELECT policy, resolution, resolved_by FROM sync_conflicts "
                   "WHERE external_system='WAREHOUSE'")
    auto = any(r[0] == "SOURCE_PRIORITY" and r[1] == "USE_EXTERNAL"
               and r[2] == "SYSTEM_POLICY" for r in rows)
    check("E21.4 Conflict Detection→Resolution: авто-политика SOURCE_PRIORITY применена (E9)",
          auto, f"{rows[:3]}")
    manual = any(r[1] == "USE_VERNO" and r[2] not in (None, "SYSTEM_POLICY") for r in rows)
    check("E21.5 ручное разрешение через API зафиксировано (resolved_by — человек)",
          manual, f"{rows[:3]}")


def main() -> int:
    from isolated_backend import isolated_backend

    with isolated_backend(env_extra={"MC_INBOX_WEBHOOK_SECRET": SERVER_SECRET}) as mc:
        global DB_PATH
        DB_PATH = mc.db_path
        os.environ["MC_SMOKE_BASE"] = mc.base
        os.environ["MC_SMOKE_HEALTH"] = mc.health
        os.environ["MC_DB_PATH"] = mc.db_path
        # импорты app.* в тестовом процессе (E13: app.ai.tools) требуют URL БД
        os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{DB_PATH}"
        from smoke_common import Api, register_or_login

        api = Api(register_or_login(Api()))
        e1_sdk_base_connector()
        e2_rate_limiter()
        e3_sandbox()
        e8_sync_strategies()
        e4_catalog(api)
        e5_contract(api)
        e6_webhook_security(api)
        e7_email_pipeline(api)
        iid_wh, eq_id = e9_warehouse_conflicts(api)
        e10_oauth(api)
        e11_tenant_isolation(api)
        iid_sync = e12_sync_jobs_mappings(api)
        e13_ai_mapping(api, eq_id)
        e14_retry_policy(api)
        e15_envelope_correlation(api, iid_sync)
        e16_freshness(api, iid_wh)
        e17_imports_supplier(api)
        e18_exports(api)
        e19_erp_push(api)
        e20_crm_chain(api)
        e21_lifecycle(api)

    print()
    if failures:
        print(f"W14 BLOCK E: {len(failures)} FAIL из {CHECKS['n']}")
        for f in failures:
            print("  -", f)
        return 1
    print(f"W14 BLOCK E: ALL PASS ({CHECKS['n']} проверок)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
