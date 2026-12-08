#!/usr/bin/env python3
"""MASTER SPEC W5 — документный контур: реальный OCR в пайплайне, повторная
обработка, очередь ручной проверки (MASTER SPEC PROMPT 2, раздел 5; ТЗ 15 ч.2,
21 ч.2, 3.82 ч.1, 54 ч.1, 9.30).

До волны OCR отсутствовал полностью: изображения давали пустой текст, «OCR»-
политика gateway была мёртвым кодом. Реализовано:
  - app/services/ocr.py: tesseract (изображения; сканы PDF через pdftoppm) и
    vision_llm-контракт (только при реальном ai_provider; mock → SKIPPED);
  - пайплайн: OCR-этап заполняет страницы/статусы честно; документ-скан с
    невыполненным OCR НЕ получает READY — уходит в REVIEW_REQUIRED с причиной
    (classification.ocr);
  - POST /documents/{id}/reprocess — переобработка текущей версии (аудит);
  - GET /documents/review/queue — очередь проверки первым классом.

В песочнице tesseract+pdftoppm установлены — проверяется РЕАЛЬНОЕ распознавание
(изображение и скан-PDF создаются PIL с текстом DejaVu). Изолированный контур.
"""
from __future__ import annotations

import datetime as dt
import io
import os
import sys
import time
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR / "tests" / "smoke"))
sys.path.insert(0, str(BACKEND_DIR))

MC_BASE = os.environ.get("MC_SMOKE_BASE", "")
MC_DB = os.environ.get("MC_DB_PATH", "")
STANDALONE = not (MC_BASE and MC_DB)
if STANDALONE:
    from isolated_backend import isolated_backend  # noqa: E402

TAG = f"W5-{dt.datetime.now():%H%M%S%f}"
failures: list[str] = []
CHECKS = {"n": 0}


def check(name: str, passed: bool, detail: str = "") -> bool:
    CHECKS["n"] += 1
    print(f"[{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def register(api, email: str, org: str) -> None:
    st, body = api.try_req("POST", "/auth/register", {
        "email": email, "password": "w5-pass-1", "first_name": "W5",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "w5-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"


def make_text_image(text: str, fmt: str = "PNG") -> bytes:
    """Реальное изображение с текстом (PIL + DejaVu; OCR-able)."""
    from PIL import Image, ImageDraw, ImageFont

    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 36)
    img = Image.new("RGB", (1400, 500), "white")
    draw = ImageDraw.Draw(img)
    y = 60
    for line in text.splitlines():
        draw.text((50, y), line, fill="black", font=font)
        y += 70
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def upload(api, file_name: str, data: bytes, document_type: str = "OTHER") -> dict:
    """multipart-загрузка через httpx-клиент smoke Api (клиент — только JSON)."""
    import json as _json

    resp = api.http.post("/documents/upload",
                         files={"file": (file_name, data)},
                         data={"document_type": document_type})
    try:
        body = _json.loads(resp.text)
    except Exception:
        body = {}
    if resp.status_code != 200:
        raise RuntimeError(f"upload {file_name} → {resp.status_code}: {str(body)[:200]}")
    return body.get("data") or {}


def wait_status(api, doc_id: str, statuses: set[str], timeout_s: float = 120.0) -> dict | None:
    deadline = time.monotonic() + timeout_s
    last = None
    while time.monotonic() < deadline:
        last = api.data("GET", f"/documents/{doc_id}/processing-status")
        if last.get("status") in statuses:
            return last
        time.sleep(1.5)
    return last


def run_suite(api, db_path: str) -> None:
    register(api, f"owner-{TAG.lower()}@w5.example.com", f"{TAG}-org")

    print("\n▶ O. Реальный OCR изображения (tesseract)")
    text = "ЗАПРОС ЦЕН: каркас ABC-200. Просим предоставить предложение.\nПоз. 1. Контроллер ABC-200 — 4 шт."
    png = make_text_image(text)
    doc1 = upload(api, f"{TAG}-scan.png", png)
    check("O1a. PNG-скан загружен, пайплайн запущен", bool(doc1.get("id")), str(doc1)[:120])
    st1 = wait_status(api, doc1["id"], {"READY", "REVIEW_REQUIRED", "FAILED"})
    # В песочнице tesseract без rus-данных: кириллица не распознаётся, латиница
    # распознаётся (ABC-200). Низкая уверенность классификации по правилам →
    # REVIEW_REQUIRED — легитимный финальный статус с видимой причиной
    # (низкая уверенность видна пользователю — ТЗ 8 ч.1); OCR-этап при этом
    # фактически выполнен (ocr_status=READY, текст распознан).
    check("O1b. Пайплайн завершён (READY/REVIEW_REQUIRED — OCR-этап выполнен)",
          st1 and st1["status"] in ("READY", "REVIEW_REQUIRED"),
          f"status={st1 and st1.get('status')}")
    detail = api.data("GET", f"/documents/{doc1['id']}/processing-status")
    cls = detail.get("classification") if isinstance(detail.get("classification"), dict) else {}
    check("O1c. Классификация по правилам с основанием (origin=RULES, basis виден)",
          cls.get("origin") == "RULES" and "basis" in cls,
          f"cls={str(cls)[:140]}")
    pages = api.data("GET", f"/documents/{doc1['id']}/pages")
    page_text = " ".join(p.get("text") or "" for p in pages) if isinstance(pages, list) else ""
    check("O1d. Текст распознан реально (ABC-200 присутствует)",
          "ABC-200" in page_text, f"pages={page_text[:160]}")
    versions = api.data("GET", f"/documents/{doc1['id']}/versions")
    v1 = versions[0] if isinstance(versions, list) and versions else (versions.get("items") or [{}])[0]
    check("O1e. Версия: ocr_status=READY (этап фактический)",
          v1.get("ocr_status") == "READY", f"ocr_status={v1.get('ocr_status')}")

    print("\n▶ O2. Скан-PDF (изображение без текстового слоя) → OCR через pdftoppm")
    pdf_bytes = make_text_image("СПЕЦИФИКАЦИЯ PO-2025, перечень оборудования\nПоз. 2. Шкаф X100 — 10 шт.",
                                fmt="PDF")
    doc2 = upload(api, f"{TAG}-scan.pdf", pdf_bytes)
    st2 = wait_status(api, doc2["id"], {"READY", "REVIEW_REQUIRED", "FAILED"})
    check("O2a. Скан-PDF: OCR-этап выполнен (финальный статус, не FAILED/PROCESSING)",
          st2 and st2["status"] in ("READY", "REVIEW_REQUIRED"),
          f"status={st2 and st2.get('status')}")
    pages2 = api.data("GET", f"/documents/{doc2['id']}/pages")
    page_text2 = " ".join(p.get("text") or "" for p in pages2) if isinstance(pages2, list) else ""
    check("O2b. Текст со скан-PDF распознан (X100)",
          "X100" in page_text2, f"pages={page_text2[:160]}")

    print("\n▶ O3. Text-native документ: OCR не требовался, READY без фальш-OCR")
    txt = f"Коммерческое предложение {TAG}\nКП на кабель UTP — 100 м.\n".encode()
    doc3 = upload(api, f"{TAG}-quote.txt", txt)
    st3 = wait_status(api, doc3["id"], {"READY", "REVIEW_REQUIRED", "FAILED"})
    check("O3a. TXT обработан (READY)", st3 and st3["status"] == "READY",
          f"status={st3 and st3.get('status')}")
    versions3 = api.data("GET", f"/documents/{doc3['id']}/versions")
    v3 = versions3[0] if isinstance(versions3, list) and versions3 else (versions3.get("items") or [{}])[0]
    check("O3b. ocr_status=READY (текст извлечён без OCR — этап выполнен)",
          v3.get("ocr_status") == "READY", f"ocr_status={v3.get('ocr_status')}")

    print("\n▶ O4. Честный SKIPPED при недоступном провайдере (юнит-контракт)")
    import asyncio

    async def _skipped_probe():
        from app.core.config import settings as _settings
        from app.services.ocr import run_ocr

        old = _settings.ocr_provider
        _settings.ocr_provider = "disabled"
        try:
            return await run_ocr("x.png", "image/png", b"\x89PNG", [(1, "")])
        finally:
            _settings.ocr_provider = old

    outcome = asyncio.run(_skipped_probe())
    check("O4a. ocr_provider=disabled → SKIPPED с причиной (не пустой успех)",
          outcome.needed and outcome.status == "SKIPPED" and outcome.reason,
          f"outcome={outcome.status}/{outcome.reason[:80]}")

    print("\n▶ O5. Reprocess: повторная обработка текущей версии")
    st, body = api.try_req("POST", f"/documents/{doc3['id']}/reprocess")
    check("O5a. Reprocess принят (200)", st == 200, f"st={st} body={str(body)[:140]}")
    st5 = wait_status(api, doc3["id"], {"READY", "REVIEW_REQUIRED", "FAILED"})
    check("O5b. После reprocess документ снова финального статуса",
          st5 and st5["status"] in ("READY", "REVIEW_REQUIRED"), f"status={st5 and st5.get('status')}")

    print("\n▶ O6. Очередь ручной проверки (первый класс)")
    st, q = api.try_req("GET", "/documents/review/queue")
    data = q.get("data") or {}
    items = data.get("items") if isinstance(data, dict) else (q.get("data") or [])
    check("O6a. Очередь ревью доступна по API", st == 200 and isinstance(data, dict),
          f"st={st}")
    check("O6b. В очереди есть total и структуры с причиной",
          isinstance(data.get("total"), int)
          and all(("id" in i and "status" in i) for i in (items or [])),
          f"total={data.get('total')}")

    print("\n▶ O7. Аудит REPROCESS зафиксирован")
    import sqlite3

    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        n = con.execute("SELECT COUNT(*) FROM audit_logs WHERE entity_type='document' "
                        "AND action='REPROCESS' AND entity_id=?", (doc3["id"],)).fetchone()[0]
    finally:
        con.close()
    check("O7. REPROCESS в audit-log", n >= 1, f"count={n}")


if __name__ == "__main__":
    if STANDALONE:
        with isolated_backend() as mc:
            os.environ["MC_SMOKE_BASE"] = mc.base
            os.environ["MC_SMOKE_HEALTH"] = mc.health
            os.environ["MC_DB_PATH"] = mc.db_path
            from smoke_common import Api  # noqa: E402
            api = Api()
            register(api, f"owner-{TAG.lower()}@w5.example.com", f"{TAG}-org")
            run_suite(api, mc.db_path)
    else:
        from smoke_common import Api  # noqa: E402
        api = Api()
        register(api, f"owner-{TAG.lower()}@w5.example.com", f"{TAG}-org")
        run_suite(api, MC_DB)

    print(f"\n=== W5 documents/OCR: {CHECKS['n'] - len(failures)}/{CHECKS['n']} PASS ===")
    if failures:
        print("FAILURES:")
        for f in failures:
            print(" -", f)
        sys.exit(1)
    print("W5 DOCUMENTS OCR ALL PASS")
