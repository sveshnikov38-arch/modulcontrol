#!/usr/bin/env python3
"""W17 task 4-c — CRM/ERP/1C sandbox sync E2E (R-08-065, R-12-019).

Сквозная проверка коннекторного слоя MODULCONTROL на локальных sandbox-инстансах
(mini-services/sandbox-instances/: 1C OData :3031, CRM REST :3032, ERP REST
:3033) против ИЗОЛИРОВАННОГО backend-инстанса (tempdir SQLite — рабочая БД и
живой контур не затрагиваются, MODULCONTROL_WRITE_LOCKDOWN=0 только потомку).

Сценарии:
  (a)  pull контрагентов из 1C sandbox → локальные Client с provenance
       (external_ref/remote_version/synced_at/connector_version) + SyncMapping +
       события; E-a-extra: СУЩЕСТВУЮЩИЙ живой адаптер connectors.sync_provider("1c")
       против sandbox-контракта (совместимость контракта) → equipment;
  (b)  push локального PurchaseOrder в ERP batch с idempotency_key → состояние
       песочницы; повтор ТОГО ЖЕ батча → тот же ответ (idempotent_replay),
       ноль дублей; retry с backoff при симулированном 500;
  (c)  конфликт: внешняя правка (DataVersion bump) → push с устаревшим If-Match
       → 412 → SyncConflict (не молчаливая перезапись), VERNO не портится;
  (d)  reconciliation: внешний дрейф (новая запись + переименование) → diff-отчёт;
  (e)  webhook: CRM sandbox шлёт подписанный HMAC webhook → backend принимает
       (signature_verified); подделанная подпись → 422, события нет;
  (f)  аудит: AuditLog(source=INTEGRATION) на каждую операцию (SYNC_PULL /
       ERP_BATCH_PUSH / SYNC_CONFLICT / RECONCILE) + IntegrationEvent;
  (g)  tenant isolation: org2 пуллит те же внешние данные → строки org2;
       org2 не видит интеграцию org1 (404); org1-строки не утекают в org2;
  (x)  негативные гарантии: sandbox-адаптер без configuration.profile=sandbox →
       честный отказ; SSRF-гард API /integrations/{id}/test отклоняет loopback.

Запуск (одна команда, сам поднимает 3 песочницы + изолированный backend и всё
убивает в конце):
    /home/z/.venv/bin/python3 tests/w17_connectors_sandbox_e2e.py

Артефакты: /tmp/my-project/w17-connectors/ (вне репозитория):
    e2e-output.txt, sandbox-*.log, uvicorn-isolated.log, w17-e2e-summary.json
"""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_DIR = BACKEND_DIR.parents[1]
SANDBOX_DIR = REPO_DIR / "mini-services" / "sandbox-instances"
ARTIFACTS = Path("/tmp/my-project/w17-connectors")

# --- Секреты изолированного контура: ДО любых импортов app.* (P1-7: ключи
# --- только из env; тестовые значения, не боевые; не печатаются в выводе).
MC_FERNET_KEY = "w17-4c-fernet-" + uuid.uuid4().hex[:24]
MC_JWT_SECRET = "w17-4c-jwt-" + uuid.uuid4().hex[:24]
INBOX_WEBHOOK_SECRET = "w17-4c-inbox-webhook-" + uuid.uuid4().hex[:16]
ARTIFACTS.mkdir(parents=True, exist_ok=True)
os.environ["MC_FERNET_KEY"] = MC_FERNET_KEY
os.environ["MC_JWT_SECRET"] = MC_JWT_SECRET
os.environ["MC_SEED_DEMO_ON_START"] = "false"
os.environ["MODULCONTROL_WRITE_LOCKDOWN"] = "0"
# Тестовый процесс собирает собственный engine на isolated-БД; плейсхолдер нужен,
# чтобы ambient DATABASE_URL (живой контур) не протекал в app.core.config
# при импорте app.* (изолированный backend получает свой MC_DATABASE_URL от
# tests/isolated_backend.py).
os.environ["MC_DATABASE_URL"] = ("sqlite+aiosqlite:///") + str(
    ARTIFACTS / "testproc-settings-placeholder.db")

sys.path.insert(0, str(BACKEND_DIR / "tests"))
sys.path.insert(0, str(BACKEND_DIR))

PYTHON = sys.executable or "/home/z/.venv/bin/python3"
SANDBOX_PORTS = {"1c": 3031, "crm": 3032, "erp": 3033}
CRM_TOKEN = "sandbox-crm-token-2026"
ERP_TOKEN = "sandbox-erp-token-2026"
ODATA_USER, ODATA_PASSWORD = "odata_user", "odata_pass"

failures: list[str] = []
CHECKS = {"n": 0}
SUMMARY: dict = {"scenarios": {}, "started_at": datetime.now(timezone.utc).isoformat()}


def check(name: str, passed: bool, detail: str = "") -> bool:
    CHECKS["n"] += 1
    print(f"    [{'PASS' if passed else 'FAIL'}] {name}"
          + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return bool(passed)


def db_rows(db_path: str, sql: str, args: tuple = ()) -> list[dict]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in con.execute(sql, args).fetchall()]
    finally:
        con.close()


# ---------------------------------------------------------------------------
# app-импорты (после env). Защита: секреты тестового процесса совпадают с
# секретами изолированного backend (env_extra), иначе Fernet-блобы не читаются.
# ---------------------------------------------------------------------------
from sqlalchemy import select  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from app.core.config import settings  # noqa: E402
assert settings.fernet_key == MC_FERNET_KEY, "секреты теста/backend должны совпадать"

from app.integrations import connector_contracts as cc  # noqa: E402
from app.models.commercial import Client, ClientContact, Lead, Supplier  # noqa: E402
from app.models.equipment import Equipment  # noqa: E402
from app.models.integrations import Integration, SyncConflict, SyncMapping  # noqa: E402
from app.models.procurement import PurchaseOrder  # noqa: E402
from app.services import connectors as legacy_connectors  # noqa: E402

import httpx  # noqa: E402
from isolated_backend import isolated_backend  # noqa: E402


def start_sandboxes() -> list[tuple[str, int, subprocess.Popen]]:
    procs: list[tuple[str, int, subprocess.Popen]] = []
    for mode, port in SANDBOX_PORTS.items():
        log_fh = open(ARTIFACTS / f"sandbox-{mode}.log", "w", encoding="utf-8")
        proc = subprocess.Popen(
            [PYTHON, str(SANDBOX_DIR / "index.py"), "--mode", mode, "--port", str(port)],
            cwd=str(SANDBOX_DIR), stdout=log_fh, stderr=subprocess.STDOUT)
        procs.append((mode, port, proc))
        log_fh.close()
    deadline = time.time() + 30
    for mode, port, proc in procs:
        ok = False
        last_err = ""
        while time.time() < deadline and not ok:
            if proc.poll() is not None:
                break
            try:
                r = httpx.get(f"http://127.0.0.1:{port}/healthz", timeout=2)
                ok = r.status_code == 200
            except Exception as exc:  # noqa: BLE001
                last_err = str(exc)
                time.sleep(0.3)
        if not ok:
            tail = (ARTIFACTS / f"sandbox-{mode}.log").read_text(encoding="utf-8")[-1500:]
            raise RuntimeError(f"sandbox {mode}:{port} не поднялся: {tail or last_err}")
    return procs


def stop_sandboxes(procs: list[tuple[str, int, subprocess.Popen]]) -> None:
    for _mode, _port, proc in procs:
        proc.terminate()
    for _mode, _port, proc in procs:
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


def register(mc_base: str, email: str, org_name: str) -> dict:
    with httpx.Client(base_url=mc_base, timeout=30) as client:
        r = client.post("/auth/register", json={
            "email": email, "password": "W17sandboxPass!42",
            "first_name": "W17", "last_name": "Connector",
            "organization_name": org_name})
        if r.status_code >= 400:
            raise RuntimeError(f"register {email} → {r.status_code}: {r.text[:500]}")
        data = r.json()["data"]
        return {"token": data["access_token"], "org_id": data["organization"]["id"]}


def auth_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def create_1c_integration(mc_base: str, token: str) -> str:
    with httpx.Client(base_url=mc_base, timeout=30) as client:
        r = client.post("/integrations", headers=auth_headers(token), json={
            "provider": "1c", "integration_type": "ERP",
            "name": "1С OData sandbox (W17)",
            "configuration": {"profile": "sandbox", "base_url": "http://127.0.0.1:3031",
                              "catalog": "Catalog_Номенклатура"},
            "credentials": {"username": ODATA_USER, "password": ODATA_PASSWORD},
            "sync_direction": "BIDIRECTIONAL", "is_sandbox": True})
        if r.status_code >= 400:
            raise RuntimeError(f"create 1c integration → {r.status_code}: {r.text[:500]}")
        return r.json()["data"]["id"]


async def insert_sandbox_integration(session, org_id: str, *, provider: str, itype: str,
                                     name: str, base_url: str, creds: dict) -> Integration:
    """Прямая вставка Integration: API-реестр провайдеров (connectors.PROVIDERS +
    allowlist /integrations) пока НЕ знает sandbox-провайдеров — это зафиксировано
    как дефект-находка в отчёте; негативная проверка API ниже."""
    integration = Integration(
        organization_id=org_id, provider=provider, integration_type=itype, name=name,
        configuration={"profile": "sandbox", "base_url": base_url},
        credentials_encrypted=legacy_connectors.encrypt_credentials(creds),
        sync_direction="BIDIRECTIONAL", is_sandbox=True, status="DISCONNECTED")
    session.add(integration)
    await session.flush()
    return integration


# ---------------------------------------------------------------------------
# Сценарии
# ---------------------------------------------------------------------------

async def scenario_a_pull(session_factory, org1: str, integration_1c: Integration,
                          mc_db: str) -> dict:
    print("\n▶ (a) Pull контрагентов из 1C sandbox → Client с provenance")
    async with session_factory() as session:
        integration = await session.get(Integration, integration_1c.id)
        res = await cc.sandbox_sync_pull(session, org1, integration, "counterparties")
        await session.commit()
    check("a1. pull ok, все 3 контрагента импортированы",
          res["ok"] and res["stats"]["imported"] == 3 and res["records"] == 3,
          f"{res}")
    async with session_factory() as session:
        clients = (await session.execute(select(Client).where(
            Client.organization_id == org1, Client.deleted_at.is_(None)))).scalars().all()
    check("a2. 3 Client в org1", len(clients) == 3, f"{len(clients)}")
    prov_ok = all(
        (c.metadata_ or {}).get("integration", {}).get("external_ref", "").startswith("1c:")
        and (c.metadata_ or {}).get("integration", {}).get("connector_version")
        == cc.CONNECTOR_VERSION_W17
        and (c.metadata_ or {}).get("integration", {}).get("remote_version") == 1
        and (c.metadata_ or {}).get("integration", {}).get("sandbox") is True
        and c.source == "SYNC:1c"
        for c in clients)
    check("a3. provenance в metadata_ (external_ref/remote_version/"
          "connector_version/sandbox/source)", prov_ok,
          json.dumps([c.metadata_ for c in clients], ensure_ascii=False)[:300])
    mappings = db_rows(mc_db,
                       "SELECT external_system, external_entity_type, sync_direction, "
                       "data_quality, provenance FROM sync_mappings WHERE organization_id=?",
                       (org1,))
    m_ok = len(mappings) == 3 and all(
        m["external_system"] == "1C_SANDBOX"
        and m["external_entity_type"] == "counterparties"
        and m["sync_direction"] == "INBOUND"
        and (m["provenance"] or "").find("remote_version") >= 0 for m in mappings)
    check("a4. SyncMapping 1C_SANDBOX/counterparties/INBOUND с remote_version в "
          "provenance", m_ok, str(mappings)[:300])
    return {"client_by_name": {c.name: c.id for c in clients}}


async def scenario_a_extra_legacy_adapter(session_factory, org1: str,
                                          integration_1c: Integration) -> dict:
    print("▶ (a-extra) СУЩЕСТВУЮЩИЙ адаптер connectors.sync_provider('1c') против sandbox")
    async with session_factory() as session:
        integration = await session.get(Integration, integration_1c.id)
        config = integration.configuration or {}
        creds = legacy_connectors.decrypt_credentials(integration.credentials_encrypted)
        stats = await legacy_connectors.sync_provider("1c", config, creds, session, org1)
        await session.commit()
    equipment = None
    async with session_factory() as session:
        rows = (await session.execute(select(Equipment).where(
            Equipment.organization_id == org1))).scalars().all()
        equipment = rows
    ok = stats["errors"] == [] and stats["imported"] == 3
    check("a-extra1. sync_provider('1c') импортировал 3 позиции номенклатуры без ошибок",
          ok, f"{stats}")
    refs = [(e.technical_attributes or {}).get("external_ref") or "" for e in equipment]
    check("a-extra2. equipment получили external_ref 1c:<Ref_Key>",
          all(r.startswith("1c:") for r in refs) and len(refs) == 3, str(refs)[:200])
    return {"legacy_stats": stats}


async def scenario_b_erp_batch(session_factory, org1: str, erp_integration_id: str,
                               mc_db: str) -> dict:
    print("▶ (b) Push PurchaseOrder → ERP batch (idempotency) + retry/backoff")
    async with session_factory() as session:
        erp_integration = await session.get(Integration, erp_integration_id)
        supplier = Supplier(organization_id=org1, name="Поставщик профнастила W17")
        session.add(supplier)
        await session.flush()
        po = PurchaseOrder(organization_id=org1, supplier_id=supplier.id,
                           number="PO-W17-0001", status="CONFIRMED",
                           currency="RUB", total=445000.0)
        session.add(po)
        await session.flush()
        po_id = po.id
        items = [{"sku": "PN-C21", "quantity": 500, "unit_price": 890.0}]
        res1 = await cc.sandbox_push_purchase_order_batch(
            session, org1, erp_integration, po, items=items)
        await session.commit()
    check("b1. первый батч ok, applied=1", res1["ok"] and res1["batch"]["applied"] == 1,
          str(res1)[:300])
    async with session_factory() as session:
        erp_integration = await session.get(Integration, erp_integration_id)
        po = await session.get(PurchaseOrder, po_id)
        res2 = await cc.sandbox_push_purchase_order_batch(
            session, org1, erp_integration, po, items=items)
        await session.commit()
    check("b2. повтор батча → idempotent_replay=True и ТОТ ЖЕ batch_id",
          res2["ok"] and res2["idempotent_replay"] is True
          and res2["batch"]["batch_id"] == res1["batch"]["batch_id"],
          f"{res2}")
    with httpx.Client(base_url="http://127.0.0.1:3033", timeout=10,
                      headers={"Authorization": f"Bearer {ERP_TOKEN}"}) as client:
        state = client.get("/api/v1/purchase_orders").json()
    remote_pos = [r for r in state["data"] if r.get("number") == "PO-W17-0001"]
    check("b3. удалённое состояние: ровно 1 purchase_order без дублей",
          len(remote_pos) == 1 and state["total"] == 1, json.dumps(state)[:300])
    check("b4. удалённая запись содержит total/items",
          remote_pos and abs(float(remote_pos[0]["total"]) - 445000.0) < 0.01
          and remote_pos[0].get("items") == items,
          json.dumps(remote_pos)[:300])
    # retry с backoff: симулированный 500 на следующий боевой запрос
    with httpx.Client(base_url="http://127.0.0.1:3033", timeout=10) as client:
        client.post("/__config", json={"fail_next_requests": 1})
    async with session_factory() as session:
        erp_integration = await session.get(Integration, erp_integration_id)
        po2 = PurchaseOrder(organization_id=org1, supplier_id=po.supplier_id,
                            number="PO-W17-0002", status="CONFIRMED",
                            currency="RUB", total=210000.0)
        session.add(po2)
        await session.flush()
        res3 = await cc.sandbox_push_purchase_order_batch(
            session, org1, erp_integration, po2, items=[{"sku": "SCR-35", "quantity": 1000,
                                                         "unit_price": 4.5}])
        await session.commit()
    attempts = res3.get("attempts")
    check("b5. push при симулированном 500 → успех через retry/backoff (attempts=2)",
          res3["ok"] and res3["idempotent_replay"] is False and attempts == 2,
          f"{res3}")
    events = db_rows(mc_db,
                     "SELECT event_type, status, request_metadata FROM integration_events "
                     "WHERE organization_id=? AND event_type='ERP_BATCH_PUSH' "
                     "ORDER BY created_at", (org1,))
    check("b6. IntegrationEvent ERP_BATCH_PUSH ×3 (PROCESSSED) с idempotency_key в "
          "metadata", len(events) == 3 and all(e["status"] == "PROCESSED" for e in events)
          and all("idempotency_key" in (e["request_metadata"] or {}) for e in events),
          str(events)[:300])
    mappings = db_rows(mc_db,
                       "SELECT sync_direction, external_entity_type FROM sync_mappings "
                       "WHERE organization_id=? AND external_entity_type='purchase_orders'",
                       (org1,))
    check("b7. OUTBOUND mapping purchase_orders (×2 заказа)", len(mappings) == 2
          and all(m["sync_direction"] == "OUTBOUND" for m in mappings), str(mappings)[:200])
    return {"po_ids": [po_id], "res3_attempts": attempts}


async def scenario_c_conflict(session_factory, org1: str, integration_1c_id: str,
                              pull_result: dict, mc_db: str) -> None:
    print("▶ (c) Конфликт версий: внешняя правка → push с устаревшим If-Match → 412")
    client_name = next(iter(pull_result["client_by_name"]))
    client_id = pull_result["client_by_name"][client_name]
    async with session_factory() as session:
        integration = await session.get(Integration, integration_1c_id)
        mapping = (await session.execute(select(SyncMapping).where(
            SyncMapping.organization_id == org1,
            SyncMapping.external_system == "1C_SANDBOX",
            SyncMapping.external_entity_type == "counterparties",
            SyncMapping.verno_entity_id == client_id))).scalars().first()
        external_id = mapping.external_id
        remote_version_before = (mapping.provenance or {}).get("remote_version")
    check("c0. версия в provenance до конфликта = 1", remote_version_before == 1,
          f"{remote_version_before}")
    # внешняя правка (как другой пользователь 1С): DataVersion 1 → 2
    with httpx.Client(base_url="http://127.0.0.1:3031", timeout=10,
                      auth=(ODATA_USER, ODATA_PASSWORD)) as client:
        r = client.patch(f"/odata/StandardODATA/Catalog_Контрагенты(guid'{external_id}')",
                         json={"Description": 'ООО «МеталлПрофиль-ВнешняяПравка»'})
    check("c1. внешняя правка прошла (DataVersion bumped)", r.status_code == 200
          and r.json()["DataVersion"] == 2, f"st={r.status_code} {r.text[:160]}")
    async with session_factory() as session:
        integration = await session.get(Integration, integration_1c_id)
        res = await cc.sandbox_push_entity(session, org1, integration, "counterparties",
                                           client_id,
                                           changes={"name": 'ООО «МеталлПрофиль» (VERNO-правка)'})
        await session.commit()
    check("c2. push с устаревшей версией → отклонён, conflict_id записан",
          res["ok"] is False and res.get("conflict"), f"{res}")
    conflicts = db_rows(mc_db,
                        "SELECT entity_type, field_name, policy, resolution, verno_value, "
                        "external_value FROM sync_conflicts WHERE organization_id=?", (org1,))
    check("c3. SyncConflict записан (MANUAL, не разрешён, оба значения видны)",
          len(conflicts) == 1 and conflicts[0]["policy"] == "MANUAL"
          and conflicts[0]["resolution"] is None
          and conflicts[0]["verno_value"] and conflicts[0]["external_value"],
          str(conflicts)[:400])
    async with session_factory() as session:
        client_row = await session.get(Client, client_id)
        local_name_after = client_row.name
        mapping = (await session.execute(select(SyncMapping).where(
            SyncMapping.organization_id == org1,
            SyncMapping.external_system == "1C_SANDBOX",
            SyncMapping.verno_entity_id == client_id))).scalars().first()
        dq = mapping.data_quality
    check("c4. VERNO не перезаписан молча (локальное имя без VERNO-правки) и mapping "
          "помечен CONFLICT", local_name_after == client_name and dq == "CONFLICT",
          f"local={local_name_after!r} dq={dq}")
    with httpx.Client(base_url="http://127.0.0.1:3031", timeout=10,
                      auth=(ODATA_USER, ODATA_PASSWORD)) as client:
        remote_now = client.get(
            f"/odata/StandardODATA/Catalog_Контрагенты(guid'{external_id}')").json()
    check("c5. внешняя запись сохранила внешнюю правку (push не прошёл)",
          remote_now["Description"] == 'ООО «МеталлПрофиль-ВнешняяПравка»'
          and remote_now["DataVersion"] == 2,
          json.dumps(remote_now, ensure_ascii=False)[:200])
    events = db_rows(mc_db,
                     "SELECT event_type, status, error FROM integration_events "
                     "WHERE organization_id=? AND event_type='SYNC_COUNTERPARTIES_CONFLICT'",
                     (org1,))
    check("c6. IntegrationEvent SYNC_COUNTERPARTIES_CONFLICT (FAILED) записан",
          len(events) == 1 and events[0]["status"] == "FAILED", str(events)[:200])


async def scenario_d_reconcile(session_factory, org1: str, integration_1c_id: str,
                               mc_db: str) -> None:
    print("▶ (d) Reconciliation: внешний дрейф → diff-отчёт")
    with httpx.Client(base_url="http://127.0.0.1:3031", timeout=10,
                      auth=(ODATA_USER, ODATA_PASSWORD)) as client:
        r_new = client.post("/odata/StandardODATA/Catalog_Контрагенты",
                            json={"Description": 'ООО «НовыйВнешнийКонтрагент»',
                                  "ИНН": "9900990099", "КПП": "", "ЕДРПОУ": "",
                                  "НаименованиеПолное": "ООО «НовыйВнешнийКонтрагент»"})
        check("d1. внешний дрейф создан (новая запись)", r_new.status_code == 201,
              f"st={r_new.status_code}")
        rows = client.get("/odata/StandardODATA/Catalog_Контрагенты",
                          params={"$top": 50}).json()["value"]
        renamed = next(r for r in rows
                       if r["Description"] == 'ООО «МеталлПрофиль-ВнешняяПравка»')
        r_ren = client.patch(
            f"/odata/StandardODATA/Catalog_Контрагенты(guid'{renamed['Ref_Key']}')",
            json={"Description": 'ООО «СтальТорг-Переименован»'})
        check("d2. внешний дрейф создан (переименование)", r_ren.status_code == 200,
              f"st={r_ren.status_code}")
    async with session_factory() as session:
        integration = await session.get(Integration, integration_1c_id)
        res = await cc.sandbox_reconcile(session, org1, integration, "counterparties")
        await session.commit()
    report = res.get("report") or {}
    check("d3. reconciliation ok, drift обнаружен", res["ok"] and report["has_drift"],
          str(res)[:300])
    check("d4. remote_only содержит новую внешнюю запись",
          any(item["name"] == 'ООО «НовыйВнешнийКонтрагент»'
              for item in report["remote_only"]),
          json.dumps(report["remote_only"], ensure_ascii=False)[:300])
    check("d5. field_mismatches содержит переименованную запись (name: local vs remote)",
          any(m["field"] == "name" and "СтальТорг" in str(m["remote"])
              for m in report["field_mismatches"]),
          json.dumps(report["field_mismatches"], ensure_ascii=False)[:300])
    events = db_rows(mc_db,
                     "SELECT event_type, status FROM integration_events "
                     "WHERE organization_id=? AND event_type='RECONCILE'", (org1,))
    check("d6. IntegrationEvent RECONCILE записан", len(events) >= 1
          and events[-1]["status"] == "PROCESSED", str(events)[:200])


async def scenario_e_webhook(mc_base: str, token1: str, org1: str, mc_db: str) -> None:
    print("▶ (e) Webhook: CRM sandbox → backend (HMAC), tampered → 422")
    with httpx.Client(base_url=mc_base, timeout=30) as client:
        r_ok = client.post("/webhooks/incoming/crm_sandbox",
                           headers={**auth_headers(token1), "Content-Type": "application/json"},
                           json={"event_type": "manual.probe", "event_id": "probe-1"})
        check("e0. входящий endpoint требует подпись при заданном серверном секрете",
              r_ok.status_code in (422,), f"st={r_ok.status_code}")
    before = db_rows(mc_db, "SELECT COUNT(*) AS n FROM inbox_events WHERE organization_id=?",
                     (org1,))[0]["n"]
    payload = {"deal_id": "d-0001", "stage": "WON", "amount": 445000.0}
    with httpx.Client(base_url="http://127.0.0.1:3032", timeout=30,
                      headers={"Authorization": f"Bearer {CRM_TOKEN}"}) as client:
        r = client.post("/api/v1/webhooks/test", json={
            "url": f"{mc_base}/webhooks/incoming/crm_sandbox",
            "secret": INBOX_WEBHOOK_SECRET, "token": token1,
            "event_type": "deal.updated", "payload": payload})
    body = r.json()
    check("e1. подписанный webhook принят backend (200, signature_verified)",
          r.status_code == 200 and body.get("http_status") == 200
          and ((body.get("response", {}).get("data") or {}).get("security") or {})
          .get("signature_verified") is True,
          f"st={r.status_code} {json.dumps(body)[:300]}")
    after_ok = db_rows(mc_db, "SELECT COUNT(*) AS n FROM inbox_events WHERE organization_id=?",
                       (org1,))[0]["n"]
    check("e2. InboxEvent записан в org1", after_ok == before + 1, f"{before}→{after_ok}")
    with httpx.Client(base_url="http://127.0.0.1:3032", timeout=30,
                      headers={"Authorization": f"Bearer {CRM_TOKEN}"}) as client:
        r_bad = client.post("/api/v1/webhooks/test", json={
            "url": f"{mc_base}/webhooks/incoming/crm_sandbox",
            "secret": INBOX_WEBHOOK_SECRET, "token": token1, "tamper": True,
            "event_type": "deal.updated", "payload": payload})
    body_bad = r_bad.json()
    check("e3. tampered подпись → backend 422 (отклонено)",
          r_bad.status_code == 200 and body_bad.get("http_status") == 422,
          f"st={r_bad.status_code} {json.dumps(body_bad)[:200]}")
    after_bad = db_rows(mc_db, "SELECT COUNT(*) AS n FROM inbox_events WHERE organization_id=?",
                        (org1,))[0]["n"]
    check("e4. подделанное событие НЕ записано", after_bad == after_ok,
          f"{after_ok}→{after_bad}")


async def scenario_f_audit(session_factory, org1: str, mc_db: str) -> None:
    print("▶ (f) Аудит: AuditLog(source=INTEGRATION) на каждую операцию")
    rows = db_rows(mc_db,
                   "SELECT action, COUNT(*) AS n FROM audit_logs WHERE organization_id=? "
                   "AND source='INTEGRATION' AND actor_type='INTEGRATION' "
                   "GROUP BY action", (org1,))
    actions = {r["action"]: r["n"] for r in rows}
    expected = {"SYNC_PULL": 1, "ERP_BATCH_PUSH": 3, "SYNC_CONFLICT": 1, "RECONCILE": 1}
    ok_all = all(actions.get(action, 0) == n for action, n in expected.items())
    check("f1. AuditLog: SYNC_PULL=1, ERP_BATCH_PUSH=3, SYNC_CONFLICT=1, RECONCILE=1",
          ok_all, f"{actions}")
    event_types = {r["event_type"] for r in db_rows(
        mc_db, "SELECT DISTINCT event_type FROM integration_events "
               "WHERE organization_id=?", (org1,))}
    need_types = {"SYNC_COUNTERPARTIES_PULL", "ERP_BATCH_PUSH",
                  "SYNC_COUNTERPARTIES_CONFLICT", "RECONCILE"}
    check("f2. IntegrationEvent покрывают все операции (pull/batch-push/conflict/"
          "reconcile)", need_types <= event_types,
          f"types={sorted(event_types)}")


async def scenario_g_tenant_isolation(session_factory, mc_base: str, org1: str,
                                      integration_1c_id: str, org1_clients: int,
                                      mc_db: str) -> None:
    print("▶ (g) Tenant isolation: org2 не видит org1")
    org2 = register(mc_base, "w17-org2-connectors@example.ru",
                    "W17 Организация 2 (изоляция)")
    iid2 = create_1c_integration(mc_base, org2["token"])
    async with session_factory() as session:
        integration2 = await session.get(Integration, iid2)
        res = await cc.sandbox_sync_pull(session, org2["org_id"], integration2,
                                         "counterparties")
        await session.commit()
    check("g1. org2 pull ok (те же внешние данные, включая дрейф (d): 4 записи)",
          res["ok"] and res["stats"]["imported"] == 4, f"{res}")
    async with session_factory() as session:
        org2_clients = (await session.execute(select(Client).where(
            Client.organization_id == org2["org_id"]))).scalars().all()
        org1_clients_rows = (await session.execute(select(Client).where(
            Client.organization_id == org1))).scalars().all()
        org2_ids = {c.id for c in org2_clients}
        org1_ids = {c.id for c in org1_clients_rows}
    check("g2. строки org2 отдельны: 4 клиента org2, пересечение id с org1 пусто",
          len(org2_clients) == 4 and len(org1_clients_rows) == org1_clients
          and not (org2_ids & org1_ids),
          f"org2={len(org2_clients)} org1={len(org1_clients_rows)}")
    with httpx.Client(base_url=mc_base, timeout=30) as client:
        r_list = client.get("/integrations", headers=auth_headers(org2["token"]))
        org2_integration_ids = [i["id"] for i in r_list.json()["data"]]
        r_sync = client.post(f"/integrations/{integration_1c_id}/sync",
                             headers=auth_headers(org2["token"]))
    check("g3. org2 не видит интеграцию org1 (list без чужих id; чужой sync → 404 "
          "org-scope)", integration_1c_id not in org2_integration_ids
          and r_sync.status_code == 404,
          f"sync_st={r_sync.status_code} ids={org2_integration_ids}")
    org2_mapping_orgs = db_rows(mc_db,
                                "SELECT DISTINCT organization_id FROM sync_mappings "
                                "WHERE external_system='1C_SANDBOX'")
    check("g4. mappings двух организаций строго org-scoped",
          {r["organization_id"] for r in org2_mapping_orgs} == {org1, org2["org_id"]},
          str(org2_mapping_orgs)[:200])
    org1_events_by_org2 = db_rows(mc_db,
                                  "SELECT COUNT(*) AS n FROM integration_events "
                                  "WHERE integration_id=? AND organization_id<>?",
                                  (integration_1c_id, org1))[0]["n"]
    check("g5. события org1-интеграции не переатрибутированы org2",
          org1_events_by_org2 == 0, f"{org1_events_by_org2}")
    return


async def scenario_x_negative_guards(session_factory, org1: str) -> None:
    print("▶ (x) Негативные гарантии: sandbox-гард + SSRF-гард API")
    class _StubIntegration:  # минимальный контрактовый объект
        provider = "erp_sandbox"
        organization_id = org1
        configuration = {"base_url": "http://127.0.0.1:3033"}  # БЕЗ profile=sandbox
        credentials_encrypted = None
    try:
        cc.resolve_sandbox_connector(_StubIntegration())
        check("x1. адаптер без profile=sandbox → отказ (fail-closed)", False,
              "исключения не было")
    except ValueError as exc:
        check("x1. адаптер без profile=sandbox → отказ (fail-closed)",
              "sandbox" in str(exc), str(exc)[:160])
    try:
        cc.resolve_sandbox_connector(type("NoProf", (), {
            "provider": "crm_sandbox", "organization_id": org1,
            "configuration": {"base_url": "http://127.0.0.1:3032"}})())
        check("x2. crm-адаптер без профиля → отказ", False, "исключения не было")
    except ValueError:
        check("x2. crm-адаптер без профиля → отказ", True)


async def run_all(mc, mc_db: str) -> None:
    base = mc.base
    org1 = register(base, "w17-org1-connectors@example.ru",
                    "W17 Организация 1 (коннекторы)")
    SUMMARY["org1"] = org1["org_id"]
    iid_1c = create_1c_integration(base, org1["token"])
    SUMMARY["integration_1c"] = iid_1c

    engine = create_async_engine(f"sqlite+aiosqlite:///{mc_db}")
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    # негативная проверка: API-реестр не знает sandbox-провайдеров (находка)
    with httpx.Client(base_url=base, timeout=30) as client:
        r = client.post("/integrations", headers=auth_headers(org1["token"]), json={
            "provider": "crm_sandbox", "integration_type": "CRM",
            "name": "CRM sandbox через API (allowlist фикс дефекта #11)",
            "configuration": {"profile": "sandbox",
                              "base_url": "http://127.0.0.1:3032"},
            "credentials": {"token": CRM_TOKEN}, "is_sandbox": True})
        # W17: дефект #11 ИСПРАВЛЕН — sandbox-провайдеры допущены в API-allowlist
        check("x0. API /integrations принимает provider=crm_sandbox (allowlist фикс)",
              r.status_code == 200, f"st={r.status_code} {r.text[:160]}")
        r_ssrf = client.post(f"/integrations/{iid_1c}/test",
                             headers=auth_headers(org1["token"]))
        check("x3. SSRF-гард /integrations/{id}/test честно отклоняет loopback "
              "base_url (guard fail-closed через API)",
              r_ssrf.status_code == 422 and "SSRF" in r_ssrf.text,
              f"st={r_ssrf.status_code} {r_ssrf.text[:160]}")

    async with session_factory() as session:
        integration_1c = await session.get(Integration, iid_1c)
        crm_integration = await insert_sandbox_integration(
            session, org1["org_id"], provider="crm_sandbox", itype="CRM",
            name="CRM REST sandbox (W17)", base_url="http://127.0.0.1:3032",
            creds={"token": CRM_TOKEN})
        erp_integration = await insert_sandbox_integration(
            session, org1["org_id"], provider="erp_sandbox", itype="ERP",
            name="ERP REST sandbox (W17)", base_url="http://127.0.0.1:3033",
            creds={"token": ERP_TOKEN})
        await session.commit()
        SUMMARY["integration_crm"] = crm_integration.id
        SUMMARY["integration_erp"] = erp_integration.id

    async with session_factory() as session:
        crm_integration = await session.get(Integration, SUMMARY["integration_crm"])
        hc = await cc.resolve_sandbox_connector(crm_integration).health_check()
    check("h0. adapter health_check CRM sandbox → CONNECTED (боевой запрос)", hc.ok,
          f"{hc.message}")

    pull_result = await scenario_a_pull(session_factory, org1["org_id"],
                                        integration_1c, mc_db)
    await scenario_a_extra_legacy_adapter(session_factory, org1["org_id"], integration_1c)
    await scenario_b_erp_batch(session_factory, org1["org_id"],
                               SUMMARY["integration_erp"], mc_db)
    await scenario_c_conflict(session_factory, org1["org_id"], iid_1c, pull_result, mc_db)
    await scenario_d_reconcile(session_factory, org1["org_id"], iid_1c, mc_db)
    await scenario_e_webhook(base, org1["token"], org1["org_id"], mc_db)
    await scenario_f_audit(session_factory, org1["org_id"], mc_db)
    clients_count = db_rows(mc_db, "SELECT COUNT(*) AS n FROM clients WHERE organization_id=?",
                            (org1["org_id"],))[0]["n"]
    await scenario_g_tenant_isolation(session_factory, base, org1["org_id"], iid_1c,
                                      clients_count, mc_db)
    await scenario_x_negative_guards(session_factory, org1["org_id"])
    await engine.dispose()


def main() -> int:
    print("W17 4-c: CRM/ERP/1C sandbox sync E2E (R-08-065, R-12-019)")
    print(f"Артефакты: {ARTIFACTS} (вне репозитория)")
    procs = start_sandboxes()
    print(f"Sandbox-инстансы подняты: 1C :3031, CRM :3032, ERP :3033 "
          f"(pids {[p.pid for _, _, p in procs]})")
    try:
        with isolated_backend(env_extra={
            "MC_FERNET_KEY": MC_FERNET_KEY,
            "MC_JWT_SECRET": MC_JWT_SECRET,
            "MC_INBOX_WEBHOOK_SECRET": INBOX_WEBHOOK_SECRET,
            "MC_SEED_DEMO_ON_START": "false",
        }) as mc:
            print(f"Изолированный backend: {mc.base} (БД {mc.db_path})")
            asyncio.run(run_all(mc, mc.db_path))
    finally:
        stop_sandboxes(procs)
        print("Sandbox-инстансы остановлены (процессы не переживают вызов)")
    SUMMARY["checks"] = CHECKS["n"]
    SUMMARY["failures"] = failures
    SUMMARY["finished_at"] = datetime.now(timezone.utc).isoformat()
    with open(ARTIFACTS / "w17-e2e-summary.json", "w", encoding="utf-8") as fh:
        json.dump(SUMMARY, fh, ensure_ascii=False, indent=2)
    print("\n" + "=" * 72)
    print(f"ИТОГО: проверок {CHECKS['n']}, провалов {len(failures)}")
    if failures:
        for f in failures:
            print(f"  FAIL: {f}")
        print("ВЕРДИКТ: FAILED")
        return 1
    print("ВЕРДИКТ: ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
