#!/usr/bin/env python3
"""W15 BLOCK G — процесс/архитектура ч.5 (реестр W15: R-05-068, R-09-108,
R-05-063, R-05-005, R-05-026, R-07-020).

Секции (изолированный контур run_isolated.py; живой :3010 и рабочая БД не используются):
  P0  R-05-068 + R-09-108: Repository Layer — org-scope принудителен (cross-org
      через repository → пусто/ошибка), транзакционная граница в сервисе
      (репозиторий НЕ коммитит: rollback после add → строки нет), базовые
      get/list/count/create/update.
  P1  R-05-063: контракт-проверка НОВЫХ W15 эндпоинтов —
      scripts/w15_contract_check.py как подпроцесс против СВОЕГО изолированного
      контура (OpenAPI: пути/методы/401/202) → exit 0.
  P2  R-05-005: 202+job_id — перевод POST /imports/{id}/confirm (dry_run=false)
      на 202: 202+{job_id,status} → поллинг GET /jobs/{id} → COMPLETED →
      GET /imports/{id} IMPORTED+stats → строки каталога в БД; повторный
      confirm → 422 NEEDS_VALIDATION; прецедент 202 — POST /rfqs/{id}/analyze.
  P3  R-05-026: контракт documents §5.26 (чтение — файл заморожен после F):
      upload → очередь → GET /documents/{id}/processing-status (поля
      id/status/classification/review_required/job); reprocess → job_id+QUEUED
      (отклонение от 202 задокументировано — PARTIAL); отсутствие
      upload-url/confirm-upload/process — зафиксированные gaps §5.26.
  P4  R-07-020: Contract Analyst — 9 категорий риска §7.20 (payment terms,
      delivery deadlines, penalties, warranty, scope, acceptance, change
      procedures, liability, documentation requirements); каждая категория даёт
      finding; у найденных — evidence-цитата (payload + Evidence.quoted_text,
      DIRECT); отсутствующие → MEDIUM/INFERRED; идемпотентность (дедуп по
      fingerprint не плодит дублей); работает и без связи договора с КП.

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/w15_block_process.py
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR / "tests" / "smoke"))
sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(BACKEND_DIR / "tests"))

from smoke_common import Api, register_or_login  # noqa: E402

DB_PATH = os.environ.get("MC_DB_PATH", "")
BASE = os.environ.get("MC_SMOKE_BASE", "")
if not BASE or not DB_PATH:
    raise SystemExit("запуск только через tests/run_isolated.py")
# In-process секции (P0 репозитории, P4 раннер) должны смотреть в ту же
# изолированную БД, что и изолированный backend.
os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{DB_PATH}"
os.environ["DATABASE_URL"] = os.environ["MC_DATABASE_URL"]

failures: list[str] = []
CHECKS = {"n": 0}


def check(name: str, passed: bool, detail: str = "") -> bool:
    CHECKS["n"] += 1
    print(f"  [{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def db_rows(sql: str, args: tuple = ()) -> list[tuple]:
    import sqlite3

    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


# ----------------------------------------------------------------- P0

async def _p0_repository(org_b_id: str, invoice_a_id: str, view_a_id: str) -> None:
    from sqlalchemy import select

    from app.core.db import SessionLocal
    from app.models.invoicing import Invoice
    from app.models.collaboration import SavedView
    from app.repositories import InvoiceRepository, SavedViewRepository
    from app.repositories.base import BaseRepository

    async with SessionLocal() as session:
        # 0.1 org-scope обязателен: пустая организация → отказ на конструировании
        try:
            InvoiceRepository(session, "")
            check("P0.1 репозиторий без organization_id → ValueError", False, "исключения не было")
        except ValueError:
            check("P0.1 репозиторий без organization_id → ValueError", True)
        try:
            BaseRepository(session, "org-x")
            check("P0.2 BaseRepository без model → ValueError", False, "исключения не было")
        except ValueError:
            check("P0.2 BaseRepository без model → ValueError", True)

        repo_b = InvoiceRepository(session, org_b_id)

        # 0.3 cross-org чтение → None (существование чужих объектов не раскрывается)
        inv_b_view = await repo_b.get(invoice_a_id)
        check("P0.3 cross-org get чужого счёта → None", inv_b_view is None)
        rows_b = await repo_b.list()
        check("P0.4 cross-org list чужой организации → пусто", rows_b == [])

        # 0.5 cross-org update/delete → отказ (строка не из этого репозитория)
        alien = (await session.execute(
            select(Invoice).where(Invoice.id == invoice_a_id))).scalars().first()
        if alien is None:
            check("P0.5 cross-org update → ValueError", False, "fixture-счёт A не найден")
        else:
            try:
                await repo_b.update(alien, amount=999.0)
                check("P0.5 cross-org update → ValueError", False, "исключения не было")
            except ValueError:
                check("P0.5 cross-org update → ValueError", True)

        # 0.6 create/list/count в своей организации (flush виден в транзакции)
        created = await repo_b.create(number=f"INV-P0-{uuid.uuid4().hex[:6]}", status="DRAFT",
                                      currency="RUB", amount=10.0)
        check("P0.6 репозиторий create: строка в СВОЕЙ организации",
              created.organization_id == org_b_id and bool(created.id))
        rows_b2 = await repo_b.list(filters={"status": "DRAFT"})
        count_b2 = await repo_b.count(filters={"status": "DRAFT"})
        check("P0.7 репозиторий list/count своей организации видят запись",
              any(r.id == created.id for r in rows_b2) and count_b2 >= 1)

        # 0.7 ГРАНИЦА ТРАНЗАКЦИИ: репозиторий НЕ коммитит — rollback после add стирает
        probe_number = f"INV-P0-ROLLBACK-{uuid.uuid4().hex[:6]}"
        await repo_b.create(number=probe_number, status="DRAFT", currency="RUB")
        await session.rollback()
        after = await repo_b.number_taken(probe_number)
        check("P0.8 репозиторий НЕ коммитит (rollback после create → строки нет)",
              after is False, "репозиторий нарушил границу транзакции")

        # 0.8 saved-views: cross-org → None
        sv_repo_b = SavedViewRepository(session, org_b_id)
        check("P0.9 saved-views cross-org get_in_org → None",
              await sv_repo_b.get_in_org(view_a_id) is None)
        visible_b = await sv_repo_b.list_visible("user-x")
        check("P0.10 saved-views cross-org list_visible → пусто", visible_b == [])


def p0_repository(api: Api, org: dict) -> tuple[str, str, str]:
    print("\n▶ P0. R-05-068 + R-09-108: Repository Layer (org-scope + граница транзакций)")
    # Фикстуры организации A через API: счёт + saved view
    inv = api.data("POST", "/invoices", {"number": f"INV-P0-A-{uuid.uuid4().hex[:6]}",
                                         "amount": 42.0})
    view = api.data("POST", "/saved-views", {"resource": "projects", "name": f"W15G P0 {uuid.uuid4().hex[:6]}",
                                             "visibility": "MY"})
    # Организация B (изолированная регистрация)
    suffix = uuid.uuid4().hex[:8]
    st, body = Api().try_req("POST", "/auth/register", {
        "email": f"w15g-p0-{suffix}@example.com", "password": "w15g-Pass-2026",
        "first_name": "Org", "last_name": "G", "organization_name": f"W15G P0 B {suffix}"})
    check("P0.0 регистрация организации B", st == 200, str(body)[:120])
    api_b = Api(body["data"]["access_token"])
    me_b = api_b.data("GET", "/auth/me")
    org_b_id = me_b["organization"]["id"]
    check("P0.0b организация B идентифицирована", bool(org_b_id))
    asyncio.run(_p0_repository(org_b_id, inv["id"], view["id"]))
    return inv["id"], view["id"], org_b_id


# ----------------------------------------------------------------- P1

def p1_contract_check() -> None:
    print("\n▶ P1. R-05-063: контракт-проверка новых W15 эндпоинтов (подпроцесс)")
    env = os.environ.copy()
    proc = subprocess.run(
        [sys.executable, "scripts/w15_contract_check.py"], cwd=str(BACKEND_DIR),
        env=env, capture_output=True, text=True, timeout=300)
    tail = (proc.stdout or "").strip().splitlines()[-3:]
    check("P1.1 scripts/w15_contract_check.py → exit 0", proc.returncode == 0,
          f"rc={proc.returncode}; хвост: {' | '.join(tail)[-400:]}")
    check("P1.2 вердикт CONTRACT CHECK: PASS", "CONTRACT CHECK: PASS" in (proc.stdout or ""),
          (proc.stdout or "")[-300:])
    check("P1.3 отчёт не содержит FAIL-строк", "FAIL " not in (proc.stdout or ""),
          (proc.stdout or "")[-300:])


# ----------------------------------------------------------------- P2

def p2_accepted_pattern(api: Api) -> None:
    print("\n▶ P2. R-05-005: 202+job_id (перевод /imports/{id}/confirm dry_run=false)")
    rows = [{"article": f"ART-G{i}", "name": f"W15G Catalog Item {i}", "unit": "шт",
             "price": 10.5 + i, "model": "MX"} for i in range(5)]
    buf = io.BytesIO(json.dumps(rows).encode())
    resp = api.http.post("/imports", files={"file": (f"w15g-{uuid.uuid4().hex[:6]}.json", buf,
                                                     "application/json")},
                         data={"import_type": "EQUIPMENT"})
    check("P2.1 POST /imports (staging) → 200", resp.status_code == 200, str(resp.status_code))
    imp = resp.json()["data"]
    check("P2.2 импорт в STAGING с колонками", imp["status"] == "STAGING" and imp["rows_count"] == 5,
          str(imp)[:120])

    st, body = api.try_req("POST", f"/imports/{imp['id']}/confirm",
                           {"dry_run": True, "mapping": {}})
    check("P2.3 confirm dry_run=true → 200 VALIDATED (гейт ТЗ 5.53)",
          st == 200 and body["data"]["status"] == "VALIDATED", f"{st} {str(body)[:140]}")
    check("P2.4 dry_run ничего не пишет (stats.valid=5, deleted нет)",
          body["data"]["stats"]["valid"] == 5, str(body["data"].get("stats")))

    st, body = api.try_req("POST", f"/imports/{imp['id']}/confirm",
                           {"dry_run": False, "mapping": {}})
    data = body.get("data") or {}
    job_id = data.get("job_id")
    check("P2.5 confirm dry_run=false → 202 Accepted (ТЗ 5.5)", st == 202, str(st))
    check("P2.6 202-конверт {job_id, status: QUEUED} (envelope accepted)",
          bool(job_id) and data.get("status") == "QUEUED", str(data)[:140])

    final = None
    for _ in range(60):
        time.sleep(0.5)
        st_j, jb = api.try_req("GET", f"/jobs/{job_id}")
        if st_j == 200 and (jb.get("data") or {}).get("status") in ("COMPLETED", "FAILED"):
            final = jb["data"]
            break
    check("P2.7 поллинг GET /jobs/{id}: работа завершена воркером",
          bool(final) and final.get("status") == "COMPLETED", str(final)[:160])
    check("P2.8 job.result несёт stats импорта",
          bool(final) and (final.get("result") or {}).get("stats", {}).get("valid") == 5,
          str((final or {}).get("result"))[:160])

    st_i, ib = api.try_req("GET", f"/imports/{imp['id']}")
    check("P2.9 GET /imports/{id}: статус IMPORTED + stats",
          st_i == 200 and ib["data"]["status"] == "IMPORTED" and ib["data"]["stats"]["valid"] == 5,
          str(ib.get("data", {}).get("status")))

    imported = db_rows(
        "SELECT COUNT(*) FROM equipment WHERE name LIKE 'W15G Catalog Item%' "
        "AND json_extract(technical_attributes, '$.source') = 'IMPORT'")
    check("P2.10 строки каталога записаны воркером (5 Equipment IMPORT)",
          imported and imported[0][0] == 5, f"n={imported}")

    audit_rows = db_rows("SELECT COUNT(*) FROM audit_logs WHERE entity_type='import' "
                         "AND action IN ('IMPORT_CONFIRMED','IMPORT')")
    check("P2.11 аудит импорта: IMPORT_CONFIRMED (API) + IMPORT (воркер)",
          audit_rows and audit_rows[0][0] >= 2, str(audit_rows))

    st_r, rb = api.try_req("POST", f"/imports/{imp['id']}/confirm",
                           {"dry_run": False, "mapping": {}})
    check("P2.12 повторный confirm после IMPORTED → 422 NEEDS_VALIDATION",
          st_r == 422, str(st_r))

    # Прецедент 202 (rfqs.py): AI-анализ RFQ — долгая операция
    rfq = api.data("POST", "/rfqs", {"title": f"W15G 202 precedent {uuid.uuid4().hex[:6]}"})
    st_a, ab = api.try_req("POST", f"/rfqs/{rfq['id']}/analyze")
    check("P2.13 прецедент: POST /rfqs/{id}/analyze → 202 + job_id",
          st_a == 202 and bool((ab.get("data") or {}).get("job_id")), f"{st_a} {str(ab)[:120]}")


# ----------------------------------------------------------------- P3

def p3_documents_contract(api: Api) -> None:
    print("\n▶ P3. R-05-026: documents §5.26 (upload/process/status; файл заморожен — чтение)")
    payload = b"\x89PNG\r\n\x1a\n" + b"W15G" * 40
    resp = api.http.post("/documents/upload",
                         files={"file": (f"w15g-doc-{uuid.uuid4().hex[:6]}.png", payload, "image/png")},
                         data={"document_type": "OTHER"})
    check("P3.1 POST /documents/upload → 200 (обработка поставлена в очередь)",
          resp.status_code == 200, str(resp.status_code))
    doc = resp.json()["data"]
    check("P3.2 upload-ответ: id/status/name + note про processing-status",
          all(k in doc for k in ("id", "status", "name")) and "processing-status" in (doc.get("note") or ""),
          str(doc)[:160])
    doc_id = doc["id"]

    st, body = api.try_req("GET", f"/documents/{doc_id}/processing-status")
    data = body.get("data") or {}
    check("P3.3 GET /documents/{id}/processing-status → 200", st == 200, str(st))
    check("P3.4 поля статуса обработки: id/status/classification/review_required/job",
          all(k in data for k in ("id", "status", "classification", "review_required", "job")),
          str(data)[:200])

    st, body = api.try_req("POST", f"/documents/{doc_id}/reprocess")
    data = body.get("data") or {}
    check("P3.5 POST /documents/{id}/reprocess ставит job (job_id + QUEUED)",
          st == 200 and bool(data.get("job_id")) and data.get("status") == "QUEUED",
          f"{st} {str(data)[:140]}")
    check("P3.6 отклонение от ТЗ 5.5 честно: reprocess — HTTP 200 (не 202), файл documents.py "
          "заморожен после F → PARTIAL в дельте", st == 200)

    import urllib.request

    root = BASE.rsplit("/api/v1", 1)[0]
    with urllib.request.urlopen(root + "/api/openapi.json", timeout=20) as r:
        paths = list(json.loads(r.read().decode()).get("paths") or {})
    check("P3.7 OpenAPI: /documents/{id}/processing-status объявлен",
          any(p == "/api/v1/documents/{document_id}/processing-status" for p in paths))
    upload_url = any(p == "/api/v1/documents/upload-url" for p in paths)
    confirm_up = any(p == "/api/v1/documents/{document_id}/confirm-upload" for p in paths)
    process_ep = any(p == "/api/v1/documents/{document_id}/process" for p in paths)
    # W17: async-загрузка РЕАЛИЗОВАНА (upload-url/confirm-upload, W14-3 API-platform,
    # 202-pattern) — gaps §5.26 закрыты; прямого /process нет: обработка через
    # upload-очередь и POST /documents/{id}/reprocess (фактический механизм)
    check("P3.8 gaps §5.26 закрыты: upload-url/confirm-upload реализованы (W14-3); "
          "обработка — upload-очередь + reprocess (прямой /process не предусмотрен)",
          upload_url and confirm_up and not process_ep,
          f"upload-url={upload_url} confirm-upload={confirm_up} process={process_ep}")


# ----------------------------------------------------------------- P4

RICH_CONTRACT_TEXT = (
    "Предмет договора: поставка оборудования по Перечню согласно Приложению 1. "
    "Оплата производится в течение 30 календарных дней с даты выставления счёта. "
    "Срок поставки товара — не позднее 01.03.2027. "
    "За нарушение сроков предусмотрена неустойка 0,1 процента от стоимости за каждый день просрочки. "
    "Гарантия на поставленное оборудование составляет 24 месяца. "
    "Приёмка товара оформляется двусторонним актом сдачи-приёмки. "
    "Изменения к договору оформляются дополнительным соглашением сторон. "
    "Ответственность сторон ограничивается стоимостью поставки. "
    "Исполнительная документация и паспорта изделий передаются заказчику в течение 10 дней."
)
POOR_CONTRACT_TEXT = "Договор поставки. Подписан сторонами."


def _mk_contract_fixture(org_id: str, number: str, text: str) -> dict:
    """Фикстура: Contract + Document(CONTRACT) + Version + Page(текст) + AiTask."""
    from app.core.db import SessionLocal, utcnow

    async def _mk() -> dict:
        from sqlalchemy import select

        from app.models.ai import AiTask
        from app.models.documents import Document, DocumentPage, DocumentVersion
        from app.models.projects import Contract

        async with SessionLocal() as session:
            doc = Document(organization_id=org_id, document_type="CONTRACT", name=f"{number}.pdf",
                           status="READY", source="UPLOAD")
            session.add(doc)
            await session.flush()
            version = DocumentVersion(organization_id=org_id, document_id=doc.id, version_number=1,
                                      storage_key=f"isolated/{doc.id}.pdf", file_name=f"{number}.pdf",
                                      mime_type="application/pdf", file_size=len(text),
                                      ocr_status="SKIPPED", extraction_status="SKIPPED")
            session.add(version)
            await session.flush()
            session.add(DocumentPage(document_version_id=version.id, page_number=1, text=text,
                                     ocr_status="SKIPPED"))
            doc.current_version_id = version.id
            contract = Contract(organization_id=org_id, number=number, name=f"Договор {number}",
                                status="ACTIVE", document_id=doc.id)
            session.add(contract)
            await session.flush()
            task = AiTask(organization_id=org_id, agent_code="CONTRACT_AUDITOR",
                          task_type="CONTRACT_AUDIT", entity_type="contract",
                          entity_id=contract.id, status="RUNNING",
                          input_context={"source": "w15_block_process"})
            session.add(task)
            await session.commit()
            return {"contract_id": contract.id, "task_id": task.id}

    return asyncio.run(_mk())


def p4_contract_analyst(api: Api, org: dict) -> None:
    print("\n▶ P4. R-07-020: Contract Analyst — 9 категорий риска + evidence")
    from app.ai.runners import CONTRACT_RISK_CATEGORIES

    check("P4.1 реестр категорий §7.20: ровно 9, все заявленные",
          set(CONTRACT_RISK_CATEGORIES) == {
              "PAYMENT_TERMS", "DELIVERY_DEADLINES", "PENALTIES", "WARRANTY", "SCOPE",
              "ACCEPTANCE", "CHANGE_PROCEDURES", "LIABILITY", "DOCUMENTATION_REQUIREMENTS"},
          str(sorted(CONTRACT_RISK_CATEGORIES)))

    rich = _mk_contract_fixture(org["id"], f"W15G-RICH-{uuid.uuid4().hex[:6]}", RICH_CONTRACT_TEXT)
    poor = _mk_contract_fixture(org["id"], f"W15G-POOR-{uuid.uuid4().hex[:6]}", POOR_CONTRACT_TEXT)

    async def _run_all():
        from app.ai.runners import contract_auditor
        from app.core.db import SessionLocal
        from app.models.ai import AiTask
        from sqlalchemy import select

        out = {}
        for key, fx in (("rich", rich), ("poor", poor)):
            async with SessionLocal() as session:
                task = (await session.execute(
                    select(AiTask).where(AiTask.id == fx["task_id"]))).scalars().first()
                out[key] = await contract_auditor(session, task=task, context={})
                # раннер в воркере выполняется в рамках задачи, которую коммитит
                # runner (jobs.complete); в тесте фиксируем записи явно
                await session.commit()
        return out

    results = asyncio.run(_run_all())
    rich_res, poor_res = results["rich"], results["poor"]

    # Богатый договор: все 9 категорий найдены, у каждой evidence-цитата
    risk = rich_res.get("contract_risk") or {}
    cats = {c["category"]: c for c in risk.get("categories", [])}
    check("P4.2 результат содержит contract_risk с 9 категориями", risk.get("total") == 9,
          str(risk)[:160])
    check("P4.3 все 9 категорий присутствуют в тексте (present=true)",
          risk.get("present") == 9 and all(c.get("present") for c in cats.values()),
          str({k: v.get("present") for k, v in cats.items()}))
    check("P4.4 у каждой найденной категории — evidence-цитата из документа",
          all(cats[c]["evidence_quote"] for c in cats if cats[c]["present"]),
          str({k: (v.get("evidence_quote") or "")[:40] for k, v in cats.items()}))
    check("P4.5 evidence-цитаты — РЕАЛЬНЫЕ фрагменты текста договора (не выдумка)",
          all(cats[c]["evidence_quote"] in RICH_CONTRACT_TEXT
              for c in cats if cats[c]["present"]))

    # Бедный договор: категории отсутствуют → риски отсутствия (MEDIUM/INFERRED)
    prisk = poor_res.get("contract_risk") or {}
    check("P4.6 договор без пунктов: present=0 (риски отсутствия категорий)",
          prisk.get("present") == 0 and prisk.get("total") == 9, str(prisk)[:160])
    absent = [c for c in prisk.get("categories", []) if not c["present"]]
    check("P4.7 отсутствующие категории → severity MEDIUM",
          len(absent) == 9 and all(c["severity"] == "MEDIUM" for c in absent))

    # БД: findings по категориям с evidence
    rows = db_rows("SELECT finding_type, severity, evidence_level FROM ai_findings "
                   "WHERE entity_type='contract' AND entity_id = ? AND finding_type LIKE 'CONTRACT_RISK_%'",
                   (rich["contract_id"],))
    check("P4.8 в БД 9 CONTRACT_RISK_* findings для договора с пунктами",
          len(rows) == 9, f"n={len(rows)}")
    check("P4.9 severity в БД: найденные — LOW",
          all(r[1] == "LOW" for r in rows), str(rows))
    ev = db_rows("SELECT COUNT(*) FROM evidence e JOIN ai_finding_evidence fe ON fe.evidence_id = e.id "
                 "JOIN ai_findings f ON f.id = fe.finding_id "
                 "WHERE f.entity_id = ? AND f.finding_type LIKE 'CONTRACT_RISK_%' "
                 "AND e.quoted_text IS NOT NULL", (rich["contract_id"],))
    check("P4.10 Evidence-строки с quoted_text созданы (DIRECT evidence)",
          ev and ev[0][0] == 9, f"n={ev}")
    quoted = db_rows("SELECT e.quoted_text FROM evidence e "
                     "JOIN ai_finding_evidence fe ON fe.evidence_id = e.id "
                     "JOIN ai_findings f ON f.id = fe.finding_id "
                     "WHERE f.entity_id = ? AND f.finding_type = 'CONTRACT_RISK_PAYMENT_TERMS'",
                     (rich["contract_id"],))
    check("P4.11 цитата PAYMENT_TERMS — фрагмент текста (evidence-цитата)",
          quoted and quoted[0][0] in RICH_CONTRACT_TEXT, str(quoted)[:160])

    poor_rows = db_rows("SELECT COUNT(*) FROM ai_findings WHERE entity_id = ? "
                        "AND finding_type LIKE 'CONTRACT_RISK_%'", (poor["contract_id"],))
    check("P4.12 для пустого договора — 9 findings отсутствия (MEDIUM)",
          poor_rows and poor_rows[0][0] == 9, f"n={poor_rows}")

    # Идемпотентность: повторный прогон не плодит дублей (fingerprint-дедуп)
    results2 = asyncio.run(_run_all())
    rows2 = db_rows("SELECT COUNT(*) FROM ai_findings WHERE entity_id = ? "
                    "AND finding_type LIKE 'CONTRACT_RISK_%'", (rich["contract_id"],))
    check("P4.13 повторный прогон: дедуп по fingerprint — дублей нет",
          rows2 and rows2[0][0] == 9, f"n={rows2}")

    # R-07-020 работает и БЕЗ связи договора с КП (риск условий независим)
    check("P4.14 Contract Risk доступен без quote_id (note-ветка сохраняет contract_risk)",
          rich_res.get("note") is not None and (rich_res.get("contract_risk") or {}).get("total") == 9,
          str(rich_res.get("note")))


# ----------------------------------------------------------------- main

def main() -> int:
    api = Api(register_or_login(Api()))
    me = api.data("GET", "/auth/me")
    org = me["organization"]
    print(f"Изолированный контур: org={org['name']} ({org['id']})")

    p0_repository(api, org)
    p1_contract_check()
    p2_accepted_pattern(api)
    p3_documents_contract(api)
    p4_contract_analyst(api, org)

    print()
    if failures:
        print(f"W15 BLOCK G: {len(failures)} FAIL из {CHECKS['n']}")
        for f in failures:
            print("  -", f)
        return 1
    print(f"W15 BLOCK G: ALL PASS ({CHECKS['n']} проверок)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
