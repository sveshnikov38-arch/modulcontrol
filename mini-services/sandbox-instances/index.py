#!/usr/bin/env python3
"""Sandbox instance servers: 1C OData / CRM REST / ERP REST (W17, task 4-c).

Эмуляторы ЦЕЛЕВЫХ контрактов для проверки коннекторного слоя MODULCONTROL на
TEST-инстансах (R-08-065, R-12-019; стратегия владельца задачи: живых
CRM/ERP/1C в контуре нет — интеграции верифицируются на песочницах,
воспроизводящих целевые API-контракты). Продакшн-эндпоинты остаются честной
внешней зависимостью (нет live-credentials — см. отчёт W17 4-c).

Три сервиса в одном файле (запуск отдельными процессами или одним процессом
в потоках):

  PORT 3031  «1С:Предприятие OData-style»  (--mode 1c)
      GET  /odata/StandardODATA/Catalog_Контрагенты | Catalog_Номенклатура |
           Document_ПоступлениеТоваровУслуг — envelope {"odata.metadata",
           "odata.count", "value":[...]}, @odata.etag (DataVersion) на записях;
      $top/$skip/$filter=updated gt datetime'...'; Basic-auth (401 при ошибке);
      POST создаёт (новый Ref_Key, DataVersion=1); PATCH/DELETE по
      {collection}(guid'{Ref_Key}') с If-Match: чужая версия → 412;
      GET /standard.odata и /standard.odata/{catalog} — совместимость с живым
      адаптером app/services/connectors.py (_test_1c/_fetch_1c_catalog).

  PORT 3032  «CRM REST»  (--mode crm)
      /api/v1/contacts | deals | activities — JSON, cursor-пагинация
      (page_info.next_cursor/has_more), Bearer-auth (401 при неверном токене);
      POST /api/v1/webhooks/test — исходящий подписанный webhook:
      X-Signature = HMAC-SHA256(secret, body), X-Timestamp, X-Nonce,
      Authorization Bearer (пробрасывается для backend-auth);
      tamper:true → подпись заведомо неверным секретом (негативный тест).

  PORT 3033  «ERP REST»  (--mode erp)
      /api/v1/counterparties | nomenclature | purchase_orders — CRUD,
      version-поле; PATCH/PUT с expected_version ≠ текущей → 409;
      POST /api/v1/sync/batch — bulk upsert с idempotency_key: повтор батча
      с тем же ключом возвращает ТОТ ЖЕ результат без дублей.

Общее для всех трёх: in-memory state (dicts), детерминированное поведение,
GET /healthz, GET /__state (дамп), POST /__reset (сброс), ?latency_ms=NNN
(симуляция задержки, максимум 2000), POST /__config {"fail_next_requests": N}
— следующие N «боевых» запросов → 500 (проверка retry/backoff коннектора).

Sandbox-credentials (НЕ секреты, тестовые константы, документированы):
  1C:  Basic odata_user / odata_pass
  CRM: Bearer sandbox-crm-token-2026
  ERP: Bearer sandbox-erp-token-2026

Запуск:
    python index.py --mode 1c  --port 3031
    python index.py --mode crm --port 3032
    python index.py --mode erp --port 3033
    python index.py --mode all            # все три в одном процессе (потоки)
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import hmac as hmac_mod
import json
import re
import secrets
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

# ---------------------------------------------------------------------------
# Общие утилиты песочниц (детерминированное поведение, in-memory state)
# ---------------------------------------------------------------------------

MAX_LATENCY_MS = 2000
FAIL_UNAFFECTED_PATHS = ("/healthz", "/__state", "/__reset", "/__config")


class SandboxState:
    """In-memory состояние одной песочницы + счётчики отказов/задержек."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.lock = threading.RLock()
        self.entities: dict[str, dict[str, dict]] = {}
        self.idempotency: dict[str, dict] = {}
        self.fail_next_requests = 0
        self.total_failures_served = 0
        self.started_at = datetime.now(timezone.utc).isoformat()

    def reset(self) -> None:
        with self.lock:
            self.entities = {}
            self.idempotency = {}
            self.fail_next_requests = 0
            self.total_failures_served = 0
            self.started_at = datetime.now(timezone.utc).isoformat()

    def maybe_fail(self, path: str) -> bool:
        """500 на следующие N боевых запросов (health/state/reset/config не считаются)."""
        if any(path.startswith(p) for p in FAIL_UNAFFECTED_PATHS):
            return False
        with self.lock:
            if self.fail_next_requests > 0:
                self.fail_next_requests -= 1
                self.total_failures_served += 1
                return True
        return False


def latency_ms(request: Request) -> int:
    try:
        value = int(request.query_params.get("latency_ms") or 0)
    except (TypeError, ValueError):
        value = 0
    return max(0, min(value, MAX_LATENCY_MS))


def error_response(status: int, code: str, message: str, **extra: Any) -> JSONResponse:
    return JSONResponse(status_code=status,
                        content={"error": {"code": code, "message": message, **extra}})


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def make_app(name: str) -> tuple[FastAPI, SandboxState]:
    app = FastAPI(title=f"{name} sandbox", docs_url=None, redoc_url=None, openapi_url=None)
    state = SandboxState(name)

    @app.middleware("http")
    async def _sandbox_common(request: Request, call_next):
        delay = latency_ms(request)
        if delay:
            await asyncio.sleep(delay / 1000.0)
        if state.maybe_fail(request.url.path):
            return error_response(500, "SIMULATED_FAILURE",
                                  "sandbox: симуляция сбоя внешней системы (для retry-теста)",
                                  remaining_failures=state.fail_next_requests)
        return await call_next(request)

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok", "sandbox": state.name, "started_at": state.started_at}

    @app.get("/__state")
    async def dump_state():
        with state.lock:
            return {"sandbox": state.name,
                    "entities": {k: {rid: dict(rec) for rid, rec in rows.items()}
                                 for k, rows in state.entities.items()},
                    "idempotency_keys": sorted(state.idempotency.keys()),
                    "fail_next_requests": state.fail_next_requests,
                    "total_failures_served": state.total_failures_served}

    @app.post("/__reset")
    async def reset_state():
        state.reset()
        return {"status": "reset", "sandbox": state.name}

    @app.post("/__config")
    async def configure(request: Request):
        body = await request.json()
        with state.lock:
            if "fail_next_requests" in body:
                state.fail_next_requests = max(0, int(body["fail_next_requests"]))
            return {"status": "configured", "fail_next_requests": state.fail_next_requests}

    return app, state


# ---------------------------------------------------------------------------
# PORT 3031 — «1С:Предприятие» OData-style
# ---------------------------------------------------------------------------

ODATA_USER = "odata_user"
ODATA_PASSWORD = "odata_pass"
_VERSION_RE = re.compile(r"\d+")
_FILTER_RE = re.compile(r"updated\s+gt\s+datetime'([^']+)'", re.IGNORECASE)
ODATA_ENTITIES = ("Catalog_Контрагенты", "Catalog_Номенклатура",
                  "Document_ПоступлениеТоваровУслуг")


def _1c_app() -> tuple[FastAPI, SandboxState]:
    app, state = make_app("1c-odata")

    def check_basic(request: Request) -> JSONResponse | None:
        header = request.headers.get("Authorization", "")
        if not header.startswith("Basic "):
            return JSONResponse(status_code=401, content={"error": "authorization_required"},
                                headers={"WWW-Authenticate": 'Basic realm="1C OData"'})
        try:
            raw = base64.b64decode(header[6:].strip()).decode()
            user, _, password = raw.partition(":")
        except Exception:  # noqa: BLE001
            user, password = "", ""
        if user != ODATA_USER or password != ODATA_PASSWORD:
            return JSONResponse(status_code=401, content={"error": "bad_credentials"},
                                headers={"WWW-Authenticate": 'Basic realm="1C OData"'})
        return None

    def ensure_seed() -> None:
        """Детерминированный стартовый набор (как база 1С после внедрения)."""
        if state.entities:
            return
        base = datetime(2026, 11, 18, 9, 0, 0, tzinfo=timezone.utc)
        counterparties = [
            {"Description": 'ООО «МеталлПрофиль»', "ИНН": "7701234567", "КПП": "770101001",
             "ЕДРПОУ": "",
             "НаименованиеПолное": 'Общество с ограниченной ответственностью «МеталлПрофиль»'},
            {"Description": 'АО «СтальТорг»', "ИНН": "7802345678", "КПП": "780201001",
             "ЕДРПОУ": "", "НаименованиеПолное": 'Акционерное общество «СтальТорг»'},
            {"Description": 'ИП Коваленко А.В.', "ИНН": "440345678901", "КПП": "",
             "ЕДРПОУ": "",
             "НаименованиеПолное": 'Индивидуальный предприниматель Коваленко А.В.'},
        ]
        c_rows: dict[str, dict] = {}
        for i, rec in enumerate(counterparties, 1):
            key = f"00000000-0000-0000-0000-{i:012d}"
            c_rows[key] = {"Ref_Key": key, "DataVersion": 1, "is_folder": False,
                           "updated": (base + timedelta(minutes=i)).isoformat(), **rec}
        state.entities["Catalog_Контрагенты"] = c_rows

        nomenclature = [
            {"Description": "Профнастил С21-1000", "Артикул": "PN-C21", "ЕдиницаИзмерения": "м2",
             "Цена": 890.0, "ВидНоменклатуры": "Товар"},
            {"Description": "Саморез кровельный 4.8×35", "Артикул": "SCR-35",
             "ЕдиницаИзмерения": "шт", "Цена": 4.5, "ВидНоменклатуры": "Товар"},
            {"Description": "Монтаж ограждения (работа)", "Артикул": "SRV-FENCE",
             "ЕдиницаИзмерения": "м", "Цена": 1200.0, "ВидНоменклатуры": "Услуга"},
        ]
        n_rows: dict[str, dict] = {}
        for i, rec in enumerate(nomenclature, 1):
            key = f"10000000-0000-0000-0000-{i:012d}"
            n_rows[key] = {"Ref_Key": key, "DataVersion": 1,
                           "updated": (base + timedelta(minutes=i)).isoformat(), **rec}
        state.entities["Catalog_Номенклатура"] = n_rows

        doc_key = "20000000-0000-0000-0000-000000000001"
        state.entities["Document_ПоступлениеТоваровУслуг"] = {
            doc_key: {"Ref_Key": doc_key, "DataVersion": 1,
                      "updated": (base + timedelta(minutes=10)).isoformat(),
                      "Number": "ПТу-000001", "Date": "2026-11-18T09:30:00",
                      "Posted": True, "Организация_Key": "org-main",
                      "Контрагент_Key": "00000000-0000-0000-0000-000000000001",
                      "СуммаДокумента": 17800.0, "Валюта": "RUB",
                      "Товары": [{"Номенклатура_Key": "10000000-0000-0000-0000-000000000001",
                                  "Количество": 20.0, "Цена": 890.0, "Сумма": 17800.0}]},
        }

    def collection_or_404(name: str) -> JSONResponse | None:
        if name not in ODATA_ENTITIES:
            return error_response(404, "NOT_FOUND", f"Неизвестная сущность OData: {name}")
        if name not in state.entities:
            return error_response(404, "NOT_FOUND", f"Сущность {name} пуста/удалена")
        return None

    def parse_if_match(request: Request) -> int | None:
        raw = request.headers.get("If-Match") or ""
        if not raw:
            return None
        digits = _VERSION_RE.findall(raw)
        return int(digits[-1]) if digits else None

    def service_root() -> dict:
        return {"odata.metadata": "http://127.0.0.1:3031/odata/StandardODATA/$metadata",
                "value": [{"name": name, "kind": "EntitySet", "url": name}
                          for name in ODATA_ENTITIES]}

    def envelope(name: str, rows: list[dict], base_url: str) -> dict:
        return {"odata.metadata": f"{base_url}/$metadata#{name}",
                "odata.count": len(rows), "value": rows}

    async def odata_collection(request: Request, collection: str = ""):
        ensure_seed()
        deny = check_basic(request)
        if deny:
            return deny
        if collection in ("", "$metadata"):
            return service_root()
        with state.lock:
            missing = collection_or_404(collection)
            if missing:
                return missing
            rows = [dict(r) for r in state.entities[collection].values()]
        params = request.query_params
        try:
            top = min(int(params.get("$top") or 200), 1000)
            skip = max(0, int(params.get("$skip") or 0))
        except (TypeError, ValueError):
            top, skip = 200, 0
        match = _FILTER_RE.search(params.get("$filter") or "")
        if match:
            since = match.group(1)
            rows = [r for r in rows if str(r.get("updated", "")) > since]
        for record in rows:
            record["@odata.etag"] = f"W/\"DataVersion%00'{record['DataVersion']}'\""
        page = rows[skip:skip + top]
        return envelope(collection, page, f"http://127.0.0.1:3031/odata/StandardODATA/{collection}")

    async def odata_item(request: Request, collection: str, key: str):
        ensure_seed()
        deny = check_basic(request)
        if deny:
            return deny
        with state.lock:
            missing = collection_or_404(collection)
            if missing:
                return missing
            row = state.entities[collection].get(key)
            if row is None:
                return error_response(404, "NOT_FOUND", f"Запись {key} не найдена в {collection}")
            return dict(row)

    async def odata_create(request: Request, collection: str):
        ensure_seed()
        deny = check_basic(request)
        if deny:
            return deny
        body = await request.json()
        with state.lock:
            if collection not in ODATA_ENTITIES:
                return error_response(404, "NOT_FOUND", f"Неизвестная сущность OData: {collection}")
            key = str(uuid.uuid4())
            row = {"Ref_Key": key, "DataVersion": 1, "updated": now_iso(), **body}
            state.entities.setdefault(collection, {})[key] = row
            return JSONResponse(status_code=201, content=dict(row))

    async def odata_patch(request: Request, collection: str, key: str):
        ensure_seed()
        deny = check_basic(request)
        if deny:
            return deny
        body = await request.json()
        with state.lock:
            missing = collection_or_404(collection)
            if missing:
                return missing
            row = state.entities[collection].get(key)
            if row is None:
                return error_response(404, "NOT_FOUND", f"Запись {key} не найдена")
            expected = parse_if_match(request)
            if expected is not None and expected != row["DataVersion"]:
                # Конфликт конкурентного изменения — стандартное поведение 1C OData
                return error_response(
                    412, "PRECONDITION_FAILED",
                    "Данные были изменены другим пользователем (DataVersion "
                    f"{row['DataVersion']} ≠ If-Match {expected})",
                    current_DataVersion=row["DataVersion"])
            for field, value in body.items():
                if field not in ("Ref_Key", "DataVersion", "updated"):
                    row[field] = value
            row["DataVersion"] += 1
            row["updated"] = now_iso()
            return dict(row)

    async def odata_delete(request: Request, collection: str, key: str):
        ensure_seed()
        deny = check_basic(request)
        if deny:
            return deny
        with state.lock:
            missing = collection_or_404(collection)
            if missing:
                return missing
            row = state.entities[collection].get(key)
            if row is None:
                return error_response(404, "NOT_FOUND", f"Запись {key} не найдена")
            expected = parse_if_match(request)
            if expected is not None and expected != row["DataVersion"]:
                return error_response(412, "PRECONDITION_FAILED",
                                      "Удаление отклонено: устаревший If-Match",
                                      current_DataVersion=row["DataVersion"])
            del state.entities[collection][key]
            return {"status": "deleted", "Ref_Key": key}

    routes = [
        # item-маршруты РАНЬШЕ collection-маршрута: иначе GET /{collection}
        # поглощает URL вида Catalog_...(guid'...') (порядок регистрации = порядок
        # матчинга в FastAPI/Starlette)
        ("/odata/StandardODATA/{collection}(guid'{key}')", odata_item, ("GET",)),
        ("/odata/StandardODATA/{collection}(guid'{key}')", odata_patch, ("PATCH",)),
        ("/odata/StandardODATA/{collection}(guid'{key}')", odata_delete, ("DELETE",)),
        ("/odata/StandardODATA", odata_collection, ("GET",)),
        ("/odata/StandardODATA/{collection}", odata_collection, ("GET",)),
        ("/odata/StandardODATA/{collection}", odata_create, ("POST",)),
        # Совместимость с живым адаптером app/services/connectors.py
        # (_test_1c → {base}/standard.odata; _fetch_1c_catalog → {base}/standard.odata/{catalog})
        ("/standard.odata", odata_collection, ("GET",)),
        ("/standard.odata/{collection}", odata_collection, ("GET",)),
    ]
    for path, handler, methods in routes:
        app.add_api_route(path, handler, methods=list(methods), name=path)
    return app, state


# ---------------------------------------------------------------------------
# PORT 3032 — CRM REST (cursor pagination + signed webhooks)
# ---------------------------------------------------------------------------

CRM_TOKEN = "sandbox-crm-token-2026"
DEFAULT_WEBHOOK_SECRET = "sandbox-webhook-secret"
CRM_COLLECTIONS = ("contacts", "deals", "activities")


def _crm_app() -> tuple[FastAPI, SandboxState]:
    app, state = make_app("crm-rest")

    def check_bearer(request: Request) -> JSONResponse | None:
        header = request.headers.get("Authorization", "")
        if not header.startswith("Bearer ") or header[7:].strip() != CRM_TOKEN:
            return error_response(401, "UNAUTHORIZED", "CRM sandbox: неверный Bearer token")
        return None

    def ensure_seed() -> None:
        if state.entities:
            return
        base = datetime(2026, 11, 18, 8, 0, 0, tzinfo=timezone.utc)
        contacts = [
            {"name": "Ирина Соколова", "email": "sokolova@metallprofil.ru",
             "phone": "+7 495 111-22-33", "position": "Снабжение",
             "company": 'ООО «МеталлПрофиль»'},
            {"name": "Дмитрий Мороз", "email": "moroz@steeltorg.spb.ru",
             "phone": "+7 812 222-33-44", "position": "Закупки",
             "company": 'АО «СтальТорг»'},
        ]
        deals = [
            {"name": "Поставка профнастила, 500 м2", "amount": 445000.0, "currency": "RUB",
             "stage": "QUALIFIED", "contact_email": "sokolova@metallprofil.ru"},
            {"name": "Ограждение периметра склада", "amount": 210000.0, "currency": "RUB",
             "stage": "NEW", "contact_email": "moroz@steeltorg.spb.ru"},
        ]
        contacts_rows: dict[str, dict] = {}
        for i, rec in enumerate(contacts, 1):
            contacts_rows[f"c-{i:04d}"] = {
                "id": f"c-{i:04d}", "updated_at": (base + timedelta(minutes=i)).isoformat(), **rec}
        state.entities["contacts"] = contacts_rows
        deals_rows: dict[str, dict] = {}
        for i, rec in enumerate(deals, 1):
            deals_rows[f"d-{i:04d}"] = {
                "id": f"d-{i:04d}", "updated_at": (base + timedelta(minutes=i)).isoformat(), **rec}
        state.entities["deals"] = deals_rows
        state.entities["activities"] = {}

    def cursor_offset(cursor: str | None) -> int:
        if not cursor:
            return 0
        try:
            return max(0, int(base64.urlsafe_b64decode(cursor.encode()).decode()))
        except Exception:  # noqa: BLE001 — мусорный курсор → с начала (детерминированно)
            return 0

    def make_cursor(offset: int) -> str:
        return base64.urlsafe_b64encode(str(offset).encode()).decode()

    async def list_collection(request: Request, collection: str):
        ensure_seed()
        deny = check_bearer(request)
        if deny:
            return deny
        with state.lock:
            rows = state.entities.get(collection)
            if rows is None:
                return error_response(404, "NOT_FOUND", f"Неизвестная сущность CRM: {collection}")
            ordered = sorted(rows.values(), key=lambda r: r["id"])
        try:
            limit = int(request.query_params.get("limit") or 50)
        except (TypeError, ValueError):
            limit = 50
        limit = max(1, min(limit, 200))
        offset = cursor_offset(request.query_params.get("cursor"))
        page = ordered[offset:offset + limit]
        has_more = offset + limit < len(ordered)
        return {"data": page,
                "page_info": {"total": len(ordered), "has_more": has_more,
                              "next_cursor": make_cursor(offset + limit) if has_more else None}}

    async def create_record(request: Request, collection: str):
        ensure_seed()
        deny = check_bearer(request)
        if deny:
            return deny
        body = await request.json()
        with state.lock:
            if collection not in CRM_COLLECTIONS:
                return error_response(404, "NOT_FOUND", f"Неизвестная сущность CRM: {collection}")
            rid = f"{collection[0]}-{secrets.token_hex(4)}"
            row = {"id": rid, "updated_at": now_iso(), **body}
            state.entities[collection][rid] = row
            return JSONResponse(status_code=201, content=dict(row))

    async def get_record(request: Request, collection: str, rid: str):
        ensure_seed()
        deny = check_bearer(request)
        if deny:
            return deny
        with state.lock:
            row = (state.entities.get(collection) or {}).get(rid)
        if row is None:
            return error_response(404, "NOT_FOUND", f"{collection}/{rid} не найдено")
        return dict(row)

    async def patch_record(request: Request, collection: str, rid: str):
        ensure_seed()
        deny = check_bearer(request)
        if deny:
            return deny
        body = await request.json()
        with state.lock:
            rows = state.entities.get(collection) or {}
            row = rows.get(rid)
            if row is None:
                return error_response(404, "NOT_FOUND", f"{collection}/{rid} не найдено")
            for field, value in body.items():
                if field != "id":
                    row[field] = value
            row["updated_at"] = now_iso()
            return dict(row)

    async def webhook_test(request: Request):
        """POST /api/v1/webhooks/test — исходящий подписанный webhook.

        body: {"url", "secret", "token"?, "event_type", "payload"?, "tamper"?} →
        POST на url тела {"event_type", "event_id", "payload", "timestamp"} с
        X-Signature=HMAC-SHA256(secret, body), X-Timestamp, X-Nonce,
        Authorization: Bearer token (если передан). tamper=true → подпись
        вычисляется ЗАВЕДОМО НЕВЕРНЫМ секретом (негативный тест верификации).
        """
        ensure_seed()
        deny = check_bearer(request)
        if deny:
            return deny
        body = await request.json()
        url = str(body.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            return error_response(422, "BAD_URL", "url обязателен и должен быть http(s)")
        secret = str(body.get("secret") or DEFAULT_WEBHOOK_SECRET)
        if body.get("tamper"):
            secret = secret + "tampered"
        token = str(body.get("token") or "")
        payload_out = {
            "event_type": str(body.get("event_type") or "external"),
            "event_id": f"crm-{uuid.uuid4().hex[:12]}",
            "payload": body.get("payload") or {},
            "timestamp": now_iso(),
        }
        raw = json.dumps(payload_out, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":")).encode()
        headers = {
            "Content-Type": "application/json",
            "X-Signature": hmac_mod.new(secret.encode(), raw, hashlib.sha256).hexdigest(),
            "X-Timestamp": str(int(time.time())),
            "X-Nonce": uuid.uuid4().hex,
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, content=raw, headers=headers)
            try:
                resp_body = resp.json()
            except Exception:  # noqa: BLE001
                resp_body = {"raw": resp.text[:300]}
        return {"status": "sent", "http_status": resp.status_code, "response": resp_body,
                "event_id": payload_out["event_id"]}

    app.get("/api/v1/{collection}")(list_collection)
    app.post("/api/v1/{collection}")(create_record)
    app.get("/api/v1/{collection}/{rid}")(get_record)
    app.patch("/api/v1/{collection}/{rid}")(patch_record)
    app.post("/api/v1/webhooks/test")(webhook_test)
    return app, state


# ---------------------------------------------------------------------------
# PORT 3033 — ERP REST (version conflicts + idempotent batch)
# ---------------------------------------------------------------------------

ERP_TOKEN = "sandbox-erp-token-2026"
ERP_COLLECTIONS = ("counterparties", "nomenclature", "purchase_orders")


def _erp_app() -> tuple[FastAPI, SandboxState]:
    app, state = make_app("erp-rest")

    def check_bearer(request: Request) -> JSONResponse | None:
        header = request.headers.get("Authorization", "")
        if not header.startswith("Bearer ") or header[7:].strip() != ERP_TOKEN:
            return error_response(401, "UNAUTHORIZED", "ERP sandbox: неверный Bearer token")
        return None

    def ensure_seed() -> None:
        if state.entities:
            return
        base = datetime(2026, 11, 18, 7, 0, 0, tzinfo=timezone.utc)
        state.entities["counterparties"] = {
            "erp-c-1": {"id": "erp-c-1", "name": 'ООО «Завод ЖБИ-3»', "inn": "5001122334",
                        "version": 1, "updated_at": base.isoformat()},
        }
        state.entities["nomenclature"] = {
            "erp-n-1": {"id": "erp-n-1", "name": "Бетон B25", "sku": "B25-M350", "unit": "м3",
                        "price": 5100.0, "version": 1, "updated_at": base.isoformat()},
        }
        state.entities["purchase_orders"] = {}

    async def list_collection(request: Request, collection: str):
        ensure_seed()
        deny = check_bearer(request)
        if deny:
            return deny
        with state.lock:
            rows = state.entities.get(collection)
            if rows is None:
                return error_response(404, "NOT_FOUND", f"Неизвестная сущность ERP: {collection}")
            ordered = [dict(r) for r in sorted(rows.values(), key=lambda r: str(r.get("id")))]
        return {"data": ordered, "total": len(ordered)}

    async def get_record(request: Request, collection: str, rid: str):
        ensure_seed()
        deny = check_bearer(request)
        if deny:
            return deny
        with state.lock:
            row = (state.entities.get(collection) or {}).get(rid)
        if row is None:
            return error_response(404, "NOT_FOUND", f"{collection}/{rid} не найдено")
        return dict(row)

    async def create_record(request: Request, collection: str):
        ensure_seed()
        deny = check_bearer(request)
        if deny:
            return deny
        body = await request.json()
        with state.lock:
            if collection not in ERP_COLLECTIONS:
                return error_response(404, "NOT_FOUND", f"Неизвестная сущность ERP: {collection}")
            rid = str(body.get("id") or f"erp-{collection[0]}-{secrets.token_hex(4)}")
            if rid in state.entities[collection]:
                return error_response(409, "ALREADY_EXISTS", f"{collection}/{rid} уже существует")
            row = {"id": rid, "version": 1, "updated_at": now_iso(),
                   **{k: v for k, v in body.items() if k != "id"}}
            state.entities[collection][rid] = row
            return JSONResponse(status_code=201, content=dict(row))

    async def patch_record(request: Request, collection: str, rid: str):
        ensure_seed()
        deny = check_bearer(request)
        if deny:
            return deny
        body = await request.json()
        with state.lock:
            rows = state.entities.get(collection) or {}
            row = rows.get(rid)
            if row is None:
                return error_response(404, "NOT_FOUND", f"{collection}/{rid} не найдено")
            expected = body.get("expected_version")
            if expected is not None and int(expected) != int(row.get("version") or 1):
                return error_response(
                    409, "VERSION_CONFLICT",
                    f"Конфликт версий: текущая {row.get('version')}, заявлена {expected}",
                    current_version=row.get("version"))
            for field, value in body.items():
                if field not in ("expected_version", "id"):
                    row[field] = value
            row["version"] = int(row.get("version") or 1) + 1
            row["updated_at"] = now_iso()
            return dict(row)

    async def sync_batch(request: Request):
        """POST /api/v1/sync/batch — bulk upsert с idempotency_key.

        Повтор батча с тем же ключом возвращает СОХРАНЁННЫЙ результат
        (idempotent_replay: true) — дубликаты исключены по построению.
        """
        ensure_seed()
        deny = check_bearer(request)
        if deny:
            return deny
        body = await request.json()
        idem_key = str(body.get("idempotency_key") or "").strip()
        operations = body.get("operations") or []
        if not idem_key:
            return error_response(422, "IDEMPOTENCY_KEY_REQUIRED",
                                  "idempotency_key обязателен для batch-синхронизации")
        with state.lock:
            stored = state.idempotency.get(idem_key)
            if stored is not None:
                replay = dict(stored)
                replay["idempotent_replay"] = True
                return replay
            results = []
            applied = 0
            for op in operations:
                entity = str(op.get("entity") or "")
                record = dict(op.get("record") or {})
                match = dict(op.get("match") or {})
                rows = state.entities.get(entity)
                if rows is None:
                    results.append({"ok": False, "error": f"unknown entity {entity}"})
                    continue
                existing_id = None
                if record.get("id") and record["id"] in rows:
                    existing_id = record["id"]
                else:
                    for rid, row in rows.items():
                        if match and all(row.get(k) == v for k, v in match.items()):
                            existing_id = rid
                            break
                if existing_id:
                    row = rows[existing_id]
                    for field, value in record.items():
                        if field != "id":
                            row[field] = value
                    row["version"] = int(row.get("version") or 1) + 1
                    row["updated_at"] = now_iso()
                    results.append({"ok": True, "external_id": existing_id, "action": "updated"})
                else:
                    rid = str(record.get("id") or f"erp-{entity[0]}-{secrets.token_hex(4)}")
                    row = {"id": rid, "version": 1, "updated_at": now_iso(),
                           **{k: v for k, v in record.items() if k != "id"}}
                    rows[rid] = row
                    results.append({"ok": True, "external_id": rid, "action": "created"})
                applied += 1
            response = {"batch_id": f"batch-{uuid.uuid4().hex[:12]}",
                        "idempotency_key": idem_key, "applied": applied,
                        "received": len(operations), "results": results,
                        "status": "COMPLETED"}
            state.idempotency[idem_key] = dict(response)
            return response

    app.get("/api/v1/{collection}")(list_collection)
    app.post("/api/v1/{collection}")(create_record)
    app.get("/api/v1/{collection}/{rid}")(get_record)
    app.patch("/api/v1/{collection}/{rid}")(patch_record)
    app.put("/api/v1/{collection}/{rid}")(patch_record)
    app.post("/api/v1/sync/batch")(sync_batch)
    return app, state


# ---------------------------------------------------------------------------
# Запуск
# ---------------------------------------------------------------------------

BUILDERS = {"1c": (_1c_app, 3031), "crm": (_crm_app, 3032), "erp": (_erp_app, 3033)}


def run_server(mode: str, port: int) -> None:
    builder, default_port = BUILDERS[mode]
    app, _state = builder()
    uvicorn.run(app, host="127.0.0.1", port=port or default_port, log_level="warning")


def run_all_in_threads(ports: dict[str, int]) -> list[threading.Thread]:
    threads = []
    for mode, port in ports.items():
        builder, default_port = BUILDERS[mode]
        app, _state = builder()
        config = uvicorn.Config(app, host="127.0.0.1", port=port or default_port,
                                log_level="warning")
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, daemon=True, name=f"sandbox-{mode}")
        thread.start()
        threads.append(thread)
    return threads


def main() -> None:
    parser = argparse.ArgumentParser(description="MODULCONTROL sandbox instance servers")
    parser.add_argument("--mode", choices=[*BUILDERS.keys(), "all"], required=True)
    parser.add_argument("--port", type=int, default=0,
                        help="переопределение порта (по умолчанию 3031/3032/3033)")
    args = parser.parse_args()
    if args.mode == "all":
        run_all_in_threads({m: args.port for m in BUILDERS})
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
    else:
        run_server(args.mode, args.port)


if __name__ == "__main__":
    main()
