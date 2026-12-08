#!/usr/bin/env python3
"""W15 BLOCK E — Интеграции внутренние (реестр W15: R-12-004, R-08-029, R-12-037,
R-08-036, R-08-052, R-08-019).

Честные проверки (никаких фейковых успехов; внешние системы — локальные stub-
HTTP-серверы на 127.0.0.1:случайный_порт и фикстур-файлы):

  W1. R-12-004 Матрица транспортов ТЗ 12.7: XML/EDIFACT/X12/FTP/SFTP добавлены
      к REST/Webhooks/SMTP/IMAP/CSV/XLSX/JSON; единый реестр connectors
      (PROVIDERS += supplier_xml/edi/ftp) + GET /integrations/transports.
  W2. R-12-004 XML-парсер: фикстура → структура; XXE (DOCTYPE/ENTITY) — честный
      отказ; namespace-вариант разбирается.
  W3. R-12-004 EDI-парсер: EDIFACT (UNA/UNB/UNH/LIN/PRI/QTY) → сегменты+записи;
      ANSI X12 (ISA/ST/PO1) → записи; мусор — ValueError.
  W4. R-12-004 Файловые адаптеры: контракт RemoteFileAdapter; SFTP — честный
      NOT_INSTALLED (paramiko не в requirements); FTP — stdlib, честная сетевая
      ошибка; неизвестная схема — ошибка.
  W5. R-08-029 Supplier импорт XML/EDI → SupplierProduct/SupplierOffer/
      Availability/LeadTime/Price (Equipment/SupplierOffer/SupplierPriceHistory):
      created/updated/skipped с причинами, дедуп supplier+part_number, история цен.
  W6. R-12-037 Messaging: Telegram Bot API / Slack Incoming Webhook / Teams
      Connector Card против локальных stub-серверов — 3 канала × (успех / ошибка
      формата 4xx / недоступен) = 9 честных кейсов + регистрация каналов.
  W7. R-08-036 DLQ: недоступный endpoint → retry → DEAD; GET /integrations/dlq
      счётчики; resend после поднятия stub → DELIVERED; повторный resend → 422;
      messaging-доставка resend → новая попытка в единой очереди jobs.
  W8. R-08-052 Rate limiting: категории AI/Search/Exports/Imports/Webhooks,
      override приоритетнее (integration > категория > global), окно сбрасывается,
      429 честный с Retry-After и limit_per_minute.
  W9. R-08-019 Email pipeline: .eml → Message Normalizer (from/subject/body/
      headers) + Attachment Extractor (вложения → document_service через
      inbox_attachments) + дедуп Message-ID (повторная доставка → DUPLICATE).

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/w15_block_integrations.py
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import sqlite3
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR / "tests" / "smoke"))
sys.path.insert(0, str(BACKEND_DIR / "tests"))
sys.path.insert(0, str(BACKEND_DIR))

TAG = "W15E"
failures: list[str] = []
CHECKS = {"n": 0}
DB_PATH = ""

# Тестовый процесс: adapters дергают stub-серверы напрямую → SSRF-обход и
# Telegram Bot API base строго в пределах этого процесса (живой контур не трогаем).
os.environ["MC_ALLOW_LOCAL_OUTBOUND"] = "1"
TELEGRAM_STUB = {"base": ""}  # заполняется в w6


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


def db_exec(sql: str, args: tuple = ()) -> None:
    con = sqlite3.connect(DB_PATH)
    try:
        con.execute(sql, args)
        con.commit()
    finally:
        con.close()


def wait_for(fn, timeout: float = 75.0, interval: float = 1.0):
    deadline = time.monotonic() + timeout
    last = fn()
    while not last and time.monotonic() < deadline:
        time.sleep(interval)
        last = fn()
    return last


def closed_port() -> int:
    """Порт, удерживаемый БЕЗ listen(): соединения честно отклоняются (ECONNREFUSED),
    при этом порт не может быть занят посторонним процессом до начала resend."""
    import socket

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    return port, sock  # держим сокет открытым (bound, не listening)


class StubHandler(BaseHTTPRequestHandler):
    """Stub внешней системы: записывает запросы, отвечает по режиму STUB["mode"]."""

    def _respond(self) -> None:
        mode = STUB["mode"]
        if mode == "ok":
            body = STUB.get("body", b'{"ok": true}')
            self.send_response(200)
        elif mode == "format_error":
            body = json.dumps(STUB.get("error_body", {"error": "invalid_payload"})).encode()
            self.send_response(STUB.get("error_status", 400))
        else:
            body = b'{"ok": true}'
            self.send_response(200)
        self.send_header("Content-Type", STUB.get("content_type", "application/json"))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        STUB["requests"].append({
            "path": self.path,
            "headers": {k.lower(): v for k, v in self.headers.items()},
            "body": self.rfile.read(length) if length else b"",
        })
        self._respond()

    def log_message(self, *args) -> None:  # тишина в артефактах
        return


STUB = {"mode": "ok", "requests": [], "server": None, "port": 0, "body": b'{"ok": true}'}


def start_stub() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), StubHandler)
    STUB["server"] = server
    STUB["port"] = int(server.server_address[1])
    threading.Thread(target=server.serve_forever, daemon=True).start()


def stop_stub() -> None:
    if STUB["server"]:
        STUB["server"].shutdown()
        STUB["server"].server_close()
        STUB["server"] = None


def stub_base() -> str:
    return f"http://127.0.0.1:{STUB['port']}"


def reset_stub(mode: str = "ok", **kw) -> None:
    STUB["mode"] = mode
    STUB["requests"] = []
    STUB.update(kw)


# --------------------------------------------------------------------- W1/W2/W3/W4
def w1_transport_matrix(api) -> None:
    print("\n▶ W1. R-12-004: матрица транспортов ТЗ 12.7 + единый реестр connectors")
    from app.services.connectors import PROVIDERS, transports_matrix

    tm = {t["transport"]: t for t in transports_matrix()}
    existing = {"REST", "Webhooks", "SMTP", "IMAP", "CSV", "XLSX", "JSON"}
    added = {"XML", "EDIFACT", "X12", "FTP", "SFTP"}
    check("W1.1 матрица содержит прежние типы (REST/Webhooks/SMTP/IMAP/CSV/XLSX/JSON)",
          existing <= set(tm), f"{sorted(set(tm))}")
    check("W1.2 добавлены недостающие: XML/EDIFACT/X12/FTP ACTIVE + SFTP NOT_INSTALLED (честно)",
          added <= set(tm) and tm["XML"]["status"] == "ACTIVE"
          and tm["EDIFACT"]["status"] == "ACTIVE" and tm["X12"]["status"] == "ACTIVE"
          and tm["FTP"]["status"] == "ACTIVE" and tm["SFTP"]["status"] == "NOT_INSTALLED",
          f"{ {k: tm[k]['status'] for k in added if k in tm} }")
    check("W1.3 единый реестр connectors: PROVIDERS += supplier_xml/supplier_edi/supplier_ftp",
          {"supplier_xml", "supplier_edi", "supplier_ftp"} <= set(PROVIDERS),
          f"{sorted(PROVIDERS)}")
    st, body = api.try_req("GET", "/integrations/transports")
    data = body.get("data") or {}
    transports = {t.get("transport") for t in (data.get("transports") or [])}
    formats = {f.get("format") for f in (data.get("formats") or [])}
    check("W1.4 GET /integrations/transports → матрица + реестр форматов (XML/EDIFACT/X12 в API)",
          st == 200 and added <= transports and {"XML", "EDIFACT", "X12", "MIME"} <= formats,
          f"st={st} transports={sorted(transports)[:12]} formats={sorted(formats)}")


def w2_xml_parser() -> None:
    print("\n▶ W2. R-12-004: XML-парсер (фикстура → структура; XXE — отказ)")
    from app.services.import_parsers import parse_xml_records

    fixture = ('<?xml version="1.0" encoding="utf-8"?>'
               '<PriceList date="2026-11-12"><Items>'
               '<Item SKU="VOD-100"><Name>Насос Водолей</Name>'
               '<Price currency="RUB">1250.50</Price><Qty>15</Qty><LeadTime>7</LeadTime></Item>'
               '<Item SKU="SEN-200"><Name>Датчик давления</Name>'
               '<Price currency="EUR">99.90</Price><Qty>0</Qty></Item>'
               '</Items></PriceList>').encode("utf-8")
    records = parse_xml_records(fixture)
    check("W2.1 XML-фикстура → 2 записи: атрибуты+дочерние элементы собраны в структуру",
          len(records) == 2 and records[0].get("part_number") == "VOD-100"
          and records[0].get("price") == "1250.50" and records[0].get("currency") == "RUB"
          and records[0].get("lead_time_days") == "7",
          f"{records}")
    xxe = (b'<?xml version="1.0"?><!DOCTYPE price [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
           b'<price><item><name>&xxe;</name></item></price>')
    try:
        parse_xml_records(xxe)
        check("W2.2 XXE (DOCTYPE+ENTITY, external entities) отклонён", False, "разобран без отказа")
    except ValueError as exc:
        check("W2.2 XXE (DOCTYPE+ENTITY, external entities) отклонён с человекочитаемой причиной",
              "DOCTYPE" in str(exc) or "ENTITY" in str(exc), f"{exc}")
    ns_fixture = ('<ns:priceList xmlns:ns="urn:verno:price:1">'
                  '<ns:item><ns:article>NS-1</ns:article><ns:price>10</ns:price></ns:item>'
                  '</ns:priceList>').encode()
    records_ns = parse_xml_records(ns_fixture)
    check("W2.3 namespace-вариант разбирается (локальные имена тегов)",
          len(records_ns) == 1 and records_ns[0].get("part_number") == "NS-1", f"{records_ns}")


def w3_edi_parser() -> None:
    print("\n▶ W3. R-12-004: EDI-парсеры EDIFACT + ANSI X12 (сегменты → структуры)")
    from app.services.import_parsers import parse_edifact, parse_x12

    edifact = ("UNA:+.? 'UNB+UNOC:1+SUPPLIER+VERNO+261112:1030++PRICAT'"
               "UNH+1+PRICAT:D:01A:UN'"
               "LIN+1++ART-EDI-1'"
               "IMD+F++:::Насос из EDI'"
               "QTY+21:150'"
               "PRI+AAA:1250.50'"
               "CUX+2:EUR:9'"
               "LIN+2++ART-EDI-2'"
               "QTY+22:0'"
               "PRI+AAA:49.99'"
               "UNT+9+1'"
               "UNZ+1+1'")
    parsed = parse_edifact(edifact)
    records = parsed["records"]
    check("W3.1 EDIFACT: сегменты/элементы → структуры, 2 позиции LIN с ценой/остатком",
          len(parsed["segments"]) >= 12 and len(records) == 2
          and records[0].get("part_number") == "ART-EDI-1" and records[0].get("price") == "1250.50"
          and records[0].get("availability") == "IN_STOCK"
          and records[1].get("availability") == "OUT_OF_STOCK",
          f"{ {k: (len(parsed['segments']), records) for k in ['x']} }")
    x12 = ("ISA*00*          *00*          *ZZ*SUPPLIER       *ZZ*VERNO           "
           "*261112*1030*U*00401*000000001*0*P>~"
           "ST*850*0001~"
           "PO1*1*10*EA*12.50**BP*ART-X12-1~"
           "PID*F****Насос из X12~"
           "QTY*83*10~"
           "SE*5*0001~"
           "IEA*1*000000001~")
    parsed_x12 = parse_x12(x12)
    check("W3.2 ANSI X12: ISA/PO1/LIN → записи (артикул/цена/остаток)",
          parsed_x12["records"] and parsed_x12["records"][0].get("part_number") == "ART-X12-1"
          and parsed_x12["records"][0].get("price") == "12.50"
          and parsed_x12["records"][0].get("quantity") == 10.0,
          f"{parsed_x12['records']}")
    for label, fn, payload in (("EDIFACT", parse_edifact, "GARBAGE+NOT+EDI"),
                               ("X12", parse_x12, "NOT-AN-ISA*SEGMENT")):
        try:
            fn(payload)
            check(f"W3.3 {label}: мусор отклонён", False, "разобран без ошибки")
        except ValueError as exc:
            check(f"W3.3 {label}: мусор отклонён с причиной", bool(str(exc)), f"{exc}")


def w4_remote_adapters() -> None:
    print("\n▶ W4. R-12-004: файловые адаптеры SFTP/FTP (контракт, честные ошибки)")
    from app.services.import_parsers.remote_adapters import (
        AdapterError, AdapterNotInstalled, RemoteFileAdapter, build_file_adapter,
        configuration_from_url)

    check("W4.1 контракт RemoteFileAdapter: list_dir/read_file/test_connection",
          all(callable(getattr(RemoteFileAdapter, m, None))
              for m in ("list_dir", "read_file", "test_connection")))
    try:
        build_file_adapter("sftp", {"host": "sftp.supplier.ru"})
        check("W4.2 SFTP без paramiko → честный AdapterNotInstalled", False, "адаптер создался")
    except AdapterNotInstalled as exc:
        check("W4.2 SFTP без paramiko → честный AdapterNotInstalled (подключение не имитируется)",
              "paramiko" in str(exc) and "NOT_INSTALLED" in str(exc), f"{exc}")
    try:
        build_file_adapter("gopher", {"host": "x"})
        check("W4.3 неизвестная схема → AdapterError", False, "создался")
    except AdapterError as exc:
        check("W3.3b неизвестная схема файла-транспорта → AdapterError со списком доступных",
              "ftp" in str(exc) and "sftp" in str(exc), f"{exc}")
    port, _hold = closed_port()
    cfg = configuration_from_url(f"ftp://user:pw@127.0.0.1:{port}/pub")
    adapter = build_file_adapter("ftp", {**cfg, "timeout_seconds": 2.0})
    try:
        adapter.test_connection()
        check("W4.4 FTP: недоступный хост → честная сетевая ошибка", False, "соединился?")
    except AdapterError as exc:
        check("W4.4 FTP (stdlib): недоступный хост → AdapterError с причиной (не имитация)",
              "127.0.0.1" in str(exc) and ("Connection" in str(exc) or "refused" in str(exc)),
              f"{exc}")


# --------------------------------------------------------------------- W5
def w5_supplier_import(api) -> None:
    print("\n▶ W5. R-08-029: supplier импорт XML/EDI → SupplierProduct/Offer/Availability/"
          "Price/LeadTime")
    st, body = api.try_req("POST", "/suppliers", {"name": f"{TAG} Поставщик XML"})
    supplier_id = (body.get("data") or {}).get("id")
    check("W5.1 поставщик создан (FK офферов)", st == 200 and bool(supplier_id), f"st={st}")

    xml_rows = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<PriceList><Items>'
        '<Item SKU="VOD-W15E-100"><Name>Насос Водолей W15E</Name>'
        '<Price currency="RUB">1250.50</Price><Qty>15</Qty><LeadTime>7</LeadTime>'
        '<MinOrder>5</MinOrder></Item>'
        '<Item SKU="SEN-W15E-200"><Name>Датчик давления W15E</Name>'
        '<Price currency="EUR">99.90</Price><Qty>0</Qty></Item>'
        '<Item SKU="BAD-W15E-1"><Name>Плохая валюта</Name>'
        '<Price currency="XYZ">10.00</Price></Item>'
        '<Item SKU="BAD-W15E-2"><Name>Отрицательная цена</Name>'
        '<Price currency="RUB">-5.00</Price></Item>'
        '</Items></PriceList>').encode("utf-8")
    resp = api.http.post("/integrations/supplier/import",
                         files={"file": (f"{TAG}.xml", xml_rows, "application/xml")},
                         data={"supplier_id": supplier_id})
    payload = resp.json().get("data") or {}
    check("W5.2 XML-прайс импортирован: received=4, created=2, skipped=2 (валидация честная)",
          resp.status_code == 200 and payload.get("format") == "XML"
          and payload.get("received") == 4 and payload.get("created") == 2
          and payload.get("skipped") == 2,
          f"st={resp.status_code} {str(payload)[:240]}")
    reasons = " | ".join(r.get("reason", "") for r in payload.get("skipped_rows") or [])
    check("W5.3 причины skipped: валюта XYZ не поддержана + отрицательная цена (по строкам)",
          "валют" in reasons and "отрицательн" in reasons
          and len(payload.get("skipped_rows") or []) == 2, f"{reasons}")

    resp2 = api.http.post("/integrations/supplier/import",
                          files={"file": (f"{TAG}.xml", xml_rows, "application/xml")},
                          data={"supplier_id": supplier_id})
    payload2 = resp2.json().get("data") or {}
    check("W5.4 повторный импорт: дедуп supplier+part_number → updated=2, created=0",
          resp2.status_code == 200 and payload2.get("created") == 0
          and payload2.get("updated") == 2, f"{str(payload2)[:200]}")

    offers = db_rows(
        "SELECT o.price, o.currency, o.availability, o.lead_time_days, o.minimum_quantity, "
        "e.part_number FROM supplier_offers o JOIN equipment e ON e.id=o.equipment_id "
        "WHERE o.supplier_id=?", (supplier_id,))
    by_part = {row[5]: row for row in offers}
    vod, sen = by_part.get("VOD-W15E-100"), by_part.get("SEN-W15E-200")
    check("W5.5 SupplierOffer нормализован: Availability (15→IN_STOCK, 0→OUT_OF_STOCK), "
          "LeadTime=7, MinOrder=5",
          len(offers) == 2 and vod and sen
          and vod[2] == "IN_STOCK" and vod[3] == 7 and vod[4] == 5
          and sen[2] == "OUT_OF_STOCK",
          f"{offers}")
    hist = db_rows(
        "SELECT h.price FROM supplier_price_history h JOIN equipment e ON e.id=h.equipment_id "
        "WHERE e.part_number='VOD-W15E-100' ORDER BY h.recorded_at")
    check("W5.6 SupplierPrice: история цен append-only создана (первая фиксация 1250.50)",
          [float(h[0]) for h in hist] == [1250.50], f"{hist}")

    edifact = ("UNA:+.? 'UNB+UNOC:1+SUPPLIER+VERNO+261112:1200++PRICAT'"
               "UNH+1+PRICAT:D:01A:UN'"
               "LIN+1++VOD-W15E-100'"
               "IMD+F++:::Насос Водолей W15E (EDI)'"
               "QTY+21:20'"
               "PRI+AAA:1299.00'"
               "UNT+6+1'"
               "UNZ+1+1'").encode("utf-8")
    resp3 = api.http.post("/integrations/supplier/import",
                          files={"file": (f"{TAG}.edi", edifact, "application/octet-stream")},
                          data={"supplier_id": supplier_id})
    payload3 = resp3.json().get("data") or {}
    hist2 = db_rows(
        "SELECT h.price FROM supplier_price_history h JOIN equipment e ON e.id=h.equipment_id "
        "WHERE e.part_number='VOD-W15E-100' ORDER BY h.recorded_at")
    offer_price = db_rows(
        "SELECT o.price FROM supplier_offers o JOIN equipment e ON e.id=o.equipment_id "
        "WHERE e.part_number='VOD-W15E-100' AND o.supplier_id=?", (supplier_id,))
    check("W5.7 EDI-импорт: цена 1250.50→1299.00 → offer обновлён + история append "
          "(старая цена сохранена, ТЗ 12.30)",
          resp3.status_code == 200 and payload3.get("format") == "EDIFACT"
          and payload3.get("updated") == 1 and payload3.get("history_appended") == 1
          and [float(h[0]) for h in hist2] == [1250.50, 1299.00]
          and offer_price and float(offer_price[0][0]) == 1299.0,
          f"{str(payload3)[:200]} hist={hist2} offer={offer_price}")


# --------------------------------------------------------------------- W6
def _run(coro):
    return asyncio.run(coro)


def w6_messaging(api) -> None:
    print("\n▶ W6. R-12-037: messaging Telegram/Slack/Teams против локальных stub-серверов")
    from app.services.notification_channels import send_slack, send_teams, send_telegram

    start_stub()
    TELEGRAM_STUB["base"] = stub_base()
    os.environ["MC_TELEGRAM_API_BASE"] = stub_base()

    # --- TELEGRAM (stub Bot API) ---
    reset_stub("ok", body=b'{"ok": true, "result": {"message_id": 1}}')
    status, error = _run(send_telegram({"bot_token": "TOKEN123", "chat_id": "CHAT1"},
                                       "Проблема по проекту", "Компрессор: срыв срока"))
    tg = STUB["requests"][0] if STUB["requests"] else {}
    check("W6.1 Telegram успех → SENT; stub получил POST /botTOKEN123/sendMessage c chat_id",
          status == "SENT" and tg.get("path") == "/botTOKEN123/sendMessage"
          and b"CHAT1" in tg.get("body", b"") and "Проблема".encode() in tg.get("body", b""),
          f"status={status} err={error} tg={ {k: str(v)[:80] for k, v in tg.items()} }")
    reset_stub("format_error", error_status=400,
               error_body={"ok": False, "description": "chat not found"})
    status, error = _run(send_telegram({"bot_token": "TOKEN123", "chat_id": "CHAT1"}, "x"))
    check("W6.2 Telegram ошибка формата (400 chat not found) → FAILED с описанием, не SENT",
          status == "FAILED" and "chat not found" in (error or ""), f"{status}::{error}")
    port, hold = closed_port()
    os.environ["MC_TELEGRAM_API_BASE"] = f"http://127.0.0.1:{port}"
    status, error = _run(send_telegram({"bot_token": "T", "chat_id": "C"}, "x"))
    check("W6.3 Telegram недоступен (connection refused, retry исчерпан) → честный FAILED",
          status == "FAILED" and "недоступен" in (error or ""), f"{status}::{error}")
    hold.close()

    # --- SLACK (Incoming Webhook) ---
    reset_stub("ok", body=b"ok", content_type="text/plain")
    status, error = _run(send_slack({"url": f"{stub_base()}/services/T000/B000/XYZ"},
                                    "SLA под угрозой", "RFQ 1045: дедлайн завтра"))
    sl = STUB["requests"][0] if STUB["requests"] else {}
    check("W6.4 Slack успех → SENT; POST на url канала c телом {'text': ...}",
          status == "SENT" and sl.get("path") == "/services/T000/B000/XYZ"
          and "SLA".encode() in sl.get("body", b""),
          f"status={status} err={error} body={str(sl.get('body'))[:100]}")
    reset_stub("format_error", error_status=400, error_body={"error": "invalid_payload"})
    status, error = _run(send_slack({"url": f"{stub_base()}/services/T000/B000/XYZ"}, "x"))
    check("W6.5 Slack ошибка формата (400 invalid_payload) → FAILED, 4xx не ретраится",
          status == "FAILED" and "invalid_payload" in (error or ""), f"{status}::{error}")
    status, error = _run(send_slack({"url": f"http://127.0.0.1:{port}/services/T/B/X"}, "x"))
    check("W6.6 Slack недоступен → FAILED (честный статус доставки)",
          status == "FAILED" and "недоступен" in (error or ""), f"{status}::{error}")

    # --- TEAMS (Office 365 Connector Card) ---
    reset_stub("ok", body=b"1")
    status, error = _run(send_teams({"url": f"{stub_base()}/webhookb2/teams-hook"},
                                    "Критичная проблема", "Проект П-1: превышение бюджета"))
    tm = STUB["requests"][0] if STUB["requests"] else {}
    body = tm.get("body", b"")
    check("W6.7 Teams успех → SENT; Connector Card (@type MessageCard) в теле POST",
          status == "SENT" and b"MessageCard" in body and b"schema.org/extensions" in body
          and "Критичная".encode() in body, f"status={status} err={error} body={str(body)[:120]}")
    reset_stub("format_error", error_status=403, error_body={"error": "webhook blocked"})
    status, error = _run(send_teams({"url": f"{stub_base()}/webhookb2/teams-hook"}, "x"))
    check("W6.8 Teams ошибка формата (403) → FAILED", status == "FAILED" and "403" in (error or ""),
          f"{status}::{error}")
    status, error = _run(send_teams({"url": f"http://127.0.0.1:{port}/webhookb2/x"}, "x"))
    check("W6.9 Teams недоступен → FAILED", status == "FAILED" and "недоступен" in (error or ""),
          f"{status}::{error}")
    stop_stub()
    os.environ["MC_TELEGRAM_API_BASE"] = TELEGRAM_STUB["base"]

    # --- регистрация каналов в существующей структуре notification_channels ---
    st, body = api.try_req("POST", "/notification-channels",
                           {"type": "SLACK", "configuration": {"url": f"{stub_base()}/services/X"}})
    check("W6.10 SLACK-канал регистрируется в notification_channels (валидация url)",
          st == 200 and (body.get("data") or {}).get("type") == "SLACK", f"st={st} {str(body)[:120]}")
    st, body = api.try_req("POST", "/notification-channels",
                           {"type": "TEAMS", "configuration": {}})
    check("W6.11 TEAMS-канал без url → честная 422 валидация",
          st == 422, f"st={st} {str(body)[:120]}")


# --------------------------------------------------------------------- W7
def w7_dlq(api) -> None:
    print("\n▶ W7. R-08-036: универсальная DLQ + admin re-send (webhook → DEAD → resend)")
    port, hold = closed_port()  # порт занят без listen → соединения честно отклоняются
    st, body = api.try_req("POST", "/webhooks",
                           {"url": f"http://127.0.0.1:{port}/hook", "events": ["*"],
                            "description": f"{TAG} dlq"})
    endpoint = (body.get("data") or {})
    endpoint_id, secret = endpoint.get("id"), endpoint.get("secret")
    check("W7.1 webhook endpoint создан (SSRF-обход только в изолированном контуре)",
          st == 200 and bool(endpoint_id), f"st={st} {str(body)[:140]}")
    st, body = api.try_req("POST", f"/webhooks/{endpoint_id}/test", {})
    delivery_id = (body.get("data") or {}).get("delivery_id")
    check("W7.2 тестовая доставка поставлена в очередь", st == 200 and bool(delivery_id),
          f"st={st} {str(body)[:140]}")
    state = wait_for(lambda: (db_rows(
        "SELECT status, attempts FROM webhook_deliveries WHERE id=?", (delivery_id,)) or [(None, 0)])[0][0]
        in ("RETRYING", "DEAD"))
    row = db_rows("SELECT status, attempts, error FROM webhook_deliveries WHERE id=?",
                  (delivery_id,))
    check("W7.3 недоступный endpoint → первая попытка FAILED → RETRYING (retry-расписание ТЗ 8.40)",
          state and row and row[0][0] == "RETRYING" and row[0][1] >= 1,
          f"{row}")
    # честная эмуляция исчерпания расписания: попытки уже были, время ретрая наступило
    db_exec("UPDATE webhook_deliveries SET attempts=5, status='RETRYING', next_retry_at="
            "datetime('now','-5 seconds') WHERE id=?", (delivery_id,))
    dead = wait_for(lambda: (db_rows(
        "SELECT status FROM webhook_deliveries WHERE id=?", (delivery_id,)) or [(None)])[0][0] == "DEAD")
    row = db_rows("SELECT status, attempts, error FROM webhook_deliveries WHERE id=?",
                  (delivery_id,))
    check("W7.4 исчерпание попыток → DEAD (DLQ) с причиной ошибки", dead and row[0][1] >= 6
          and bool(row[0][2]), f"{row}")

    st, body = api.try_req("GET", "/integrations/dlq")
    data = body.get("data") or {}
    counters = data.get("counters") or {}
    entry_ids = [e.get("id") for e in data.get("webhook") or []]
    check("W7.5 GET /integrations/dlq: единый список + счётчики (webhook_dead>=1)",
          st == 200 and counters.get("webhook_dead", 0) >= 1 and delivery_id in entry_ids,
          f"{counters} ids={entry_ids[:5]}")

    # поднимаем stub на ТОМ ЖЕ порте: сначала освобождаем hold-сокет
    hold.close()
    time.sleep(0.2)
    server = ThreadingHTTPServer(("127.0.0.1", port), StubHandler)
    STUB["server"] = server
    STUB["mode"] = "ok"
    STUB["requests"] = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        st, body = api.try_req("POST", f"/integrations/dlq/{delivery_id}/resend", {})
        d = body.get("data") or {}
        check("W7.6 POST /integrations/dlq/{id}/resend → QUEUED в единой очереди (channel=webhook)",
              st == 200 and d.get("channel") == "webhook" and d.get("status") == "QUEUED",
              f"st={st} {str(body)[:160]}")
        delivered = wait_for(lambda: (db_rows(
            "SELECT status FROM webhook_deliveries WHERE id=?", (delivery_id,)) or [(None)])[0][0] == "DELIVERED")
        received = wait_for(lambda: len(STUB["requests"]) >= 1)
        req = STUB["requests"][0] if STUB["requests"] else {}
        check("W7.7 resend после поднятия stub → DELIVERED; stub получил подписанный POST",
              delivered and received
              and req.get("headers", {}).get("x-mc-signature", "").startswith("sha256=")
              and req.get("headers", {}).get("x-mc-event") == "webhook.test",
              f"delivered={delivered} req={ {k: str(v)[:60] for k, v in req.items()} }")
        st, body = api.try_req("POST", f"/integrations/dlq/{delivery_id}/resend", {})
        check("W7.8 повторный resend доставленной → 422 (честное ограничение)",
              st == 422, f"st={st} {str(body)[:140]}")
    finally:
        server.shutdown()
        server.server_close()
        STUB["server"] = None

    # --- messaging/email-канал в той же DLQ (универсальность) ---
    ch_id, nd_id = str(uuid.uuid4()), str(uuid.uuid4())
    db_exec("INSERT INTO notification_channels (id, organization_id, user_id, type, "
            "configuration, status, categories, created_at, updated_at) VALUES "
            "(?,?,NULL,'WEBHOOK',?, 'ACTIVE','[]','2026-11-12 10:00:00','2026-11-12 10:00:00')",
            (ch_id, api.org_id, json.dumps({"url": f"http://127.0.0.1:{port}/gone"})))
    db_exec("INSERT INTO notification_deliveries (id, organization_id, channel_id, "
            "notification_type, severity, title, status, error, created_at, updated_at) "
            "VALUES (?,?,?,'CRITICAL_ISSUE','CRITICAL','W15E messaging failure','FAILED',"
            "'connection refused','2026-11-12 10:00:00','2026-11-12 10:00:00')",
            (nd_id, api.org_id, ch_id))
    st, body = api.try_req("POST", f"/integrations/dlq/{nd_id}/resend", {})
    d = body.get("data") or {}
    check("W7.9 resend FAILED messaging-доставки → повтор поставлен в очередь jobs",
          st == 200 and d.get("channel") == "messaging" and d.get("status") == "QUEUED",
          f"st={st} {str(body)[:160]}")
    jobs_row = wait_for(lambda: db_rows(
        "SELECT status FROM jobs WHERE job_type='notification.deliver' "
        "AND payload LIKE ?", (f"%{nd_id}%",)))
    retried = wait_for(lambda: (lambda rows: len(rows) >= 2)(db_rows(
        "SELECT id, status FROM notification_deliveries WHERE channel_id=?", (ch_id,))))
    rows = db_rows("SELECT status, error FROM notification_deliveries WHERE channel_id=?", (ch_id,))
    check("W7.10 повтор доставки выполнен воркером → новая запись (снова FAILED — endpoint "
          "всё ещё недоступен, честный статус)",
          len(rows) >= 2 and rows[0][0] == "FAILED" and any(r[0] == "FAILED" for r in rows[1:]),
          f"{rows[:3]}")


# --------------------------------------------------------------------- W8
def w8_rate_limiting(api) -> None:
    print("\n▶ W8. R-08-052: per-integration rate limiting (категории, override, окно)")
    from collections import deque

    from app.core.ratelimit import (LIMIT_RESOLVER, SlidingWindowLimiter,
                                    apply_connector_rate_limits, category_for_path)
    import time as _t

    check("W8.1 категории ТЗ 8.57: AI/Search/Exports/Imports/Webhooks распознаются по пути",
          category_for_path("/api/v1/ai/analyze") == "ai"
          and category_for_path("/api/v1/search") == "search"
          and category_for_path("/api/v1/exports") == "exports"
          and category_for_path("/api/v1/imports") == "imports"
          and category_for_path("/api/v1/webhooks") == "webhooks"
          and category_for_path("/api/v1/clients") is None)
    # приоритет: integration > org > категория > global (unit)
    LIMIT_RESOLVER.clear()
    apply_connector_rate_limits("INT-OVR", {"requests_per_minute": 2})
    LIMIT_RESOLVER.set_org_override("ORG-OVR", {"requests_per_minute": 5})
    seq = [
        LIMIT_RESOLVER.resolve(category="ai"),                                   # категория
        LIMIT_RESOLVER.resolve(category="ai", org_id="ORG-OVR"),                 # org > cat
        LIMIT_RESOLVER.resolve(category="ai", integration_id="INT-OVR"),         # integ > cat
        LIMIT_RESOLVER.resolve(category="ai", integration_id="INT-OVR", org_id="ORG-OVR"),
        LIMIT_RESOLVER.resolve(integration_id="INT-OVR", org_id="ORG-OVR"),      # default
    ]
    LIMIT_RESOLVER.clear()
    check("W8.2 приоритет integration_id > org > категория > глобальный (60/5/2/2/2)",
          seq == [60, 5, 2, 2, 2], f"{seq}")
    limiter = SlidingWindowLimiter()
    for _ in range(3):
        limiter.check("rk", 3)
    limited, retry_after = limiter.check("rk", 3)
    limiter._windows["rk"] = deque([_t.monotonic() - 61.5] * 3)  # всё окно устарело
    after, _ra = limiter.check("rk", 3)
    check("W8.3 лимит срабатывает (4й → отказ с Retry-After), окно сбрасывается после 60с",
          not limited and retry_after >= 1 and after is True, f"{limited}/{retry_after}/{after}")

    # --- HTTP: категорийный лимит AI (env MC_RATE_LIMIT_AI_PER_MINUTE=3) ---
    import httpx

    probe = httpx.Client(base_url=os.environ["MC_SMOKE_BASE"], timeout=20.0,
                         headers={"Authorization": api.http.headers.get("Authorization", "")})
    try:
        fresh_id = str(uuid.uuid4())
        codes = []
        for _ in range(4):
            resp = probe.get("/ai/agents", headers={"X-Integration-ID": fresh_id})
            codes.append(resp.status_code)
        body429 = probe.get("/ai/agents", headers={"X-Integration-ID": fresh_id}).json()
        err = body429.get("error") or {}
        check("W8.4 категорийный лимит AI=3 (env) срабатывает: 4й запрос интеграции → 429 "
              "RATE_LIMITED c limit_per_minute=3",
              codes[:3] == [200, 200, 200] and codes[3] == 429
              and err.get("code") == "RATE_LIMITED"
              and (err.get("details") or {}).get("limit_per_minute") == 3,
              f"codes={codes} {str(body429)[:160]}")
        non_ai = probe.get("/clients?page=1&page_size=1")
        check("W8.5 лимит категории не задевает другие пути (клиенты — обычный 200)",
              non_ai.status_code == 200, f"st={non_ai.status_code}")

        # override приоритетнее категорийного: новая интеграция, лимит 2
        st, body = api.try_req("POST", "/integrations",
                               {"provider": "crm_mock", "integration_type": "CRM",
                                "name": f"{TAG} rate-limited"})
        iid = (body.get("data") or {}).get("id")
        st, body = api.try_req("POST", f"/integrations/{iid}/rate-limit",
                               {"requests_per_minute": 2})
        d = body.get("data") or {}
        check("W8.6 POST /integrations/{id}/rate-limit → override сохранён (ConnectorState)"
              " и применён in-process",
              st == 200 and d.get("rate_limits", {}).get("requests_per_minute") == 2
              and d.get("effective_requests_per_minute") == 2, f"st={st} {str(body)[:160]}")
        state_row = db_rows("SELECT rate_limits FROM connector_state WHERE integration_id=?",
                            (iid,))
        codes2 = [probe.get("/ai/agents", headers={"X-Integration-ID": iid}).status_code
                  for _ in range(3)]
        check("W8.7 override интеграции (2) приоритетнее категорийного (3): 3й запрос → 429",
              codes2[:2] == [200, 200] and codes2[2] == 429 and state_row
              and json.loads(state_row[0][0] or "{}").get("requests_per_minute") == 2,
              f"codes={codes2} state={state_row}")
    finally:
        probe.close()


# --------------------------------------------------------------------- W9
def _build_eml() -> bytes:
    csv_b64 = base64.b64encode("article;price\nVOD-W15E-100;1250.50\n".encode()).decode()
    # RFC2047-кодируем тему программно (никаких ручных base64 «на глазок»)
    subject_b64 = base64.b64encode("Копия КП от поставщика W15E".encode()).decode()
    return (
        "From: =?utf-8?B?0JzQtdC90YU=?= <sales@supplier.ru>\r\n"
        "To: kp@verno.ru\r\n"
        "Cc: archive@verno.ru\r\n"
        f"Subject: =?utf-8?B?{subject_b64}?=\r\n"
        "Message-ID: <w15e-dedup-check@supplier.ru>\r\n"
        "Date: Thu, 12 Nov 2026 10:30:00 +0300\r\n"
        "In-Reply-To: <parent-1045@verno.ru>\r\n"
        "MIME-Version: 1.0\r\n"
        "Content-Type: multipart/mixed; boundary=W15BOUND\r\n"
        "\r\n"
        "--W15BOUND\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n"
        "\r\n"
        "Добрый день! Направляем КП по запросу RFQ 1045.\r\n"
        "--W15BOUND\r\n"
        "Content-Type: text/html; charset=utf-8\r\n"
        "\r\n"
        "<p><b>КП</b> по запросу RFQ 1045</p>\r\n"
        "--W15BOUND\r\n"
        "Content-Type: text/csv; name=price-w15e.csv\r\n"
        "Content-Disposition: attachment; filename=\"price-w15e.csv\"\r\n"
        "Content-Transfer-Encoding: base64\r\n"
        "\r\n"
        f"{csv_b64}\r\n"
        "--W15BOUND--\r\n").encode("utf-8")


def w9_email_mime(api) -> None:
    print("\n▶ W9. R-08-019: email normalizer (.eml) + вложения + дедуп Message-ID")
    eml = _build_eml()
    resp = api.http.post("/integrations/email/mime-inbound", content=eml,
                         headers={"Content-Type": "message/rfc822"})
    data = resp.json().get("data") or {}
    norm = data.get("normalized") or {}
    check("W9.1 .eml → InboundMessage: sender/subject/message_id/headers нормализованы",
          resp.status_code == 200 and data.get("status") == "RECEIVED"
          and norm.get("sender") == "sales@supplier.ru"
          and "КП" in (norm.get("subject") or "")
          and norm.get("message_id") == "<w15e-dedup-check@supplier.ru>"
          and norm.get("headers", {}).get("In-Reply-To") == "<parent-1045@verno.ru>",
          f"st={resp.status_code} {str(data)[:260]}")
    check("W9.2 тело: text/plain приоритет, text/html сохранён (body_text+body_html)",
          norm.get("body_text_chars", 0) > 10 and norm.get("body_html_chars", 0) > 5,
          f"{ {k: norm.get(k) for k in ('body_text_chars', 'body_html_chars')} }")
    atts = norm.get("attachments_meta") or []
    check("W9.3 Attachment Extractor: price-w15e.csv извлечён (filename/size честные)",
          norm.get("attachments_count") == 1 and atts
          and atts[0].get("filename") == "price-w15e.csv" and atts[0].get("size", 0) > 10,
          f"{atts}")
    docs = db_rows("SELECT COUNT(*) FROM documents WHERE entity_type='email_message' "
                   "AND entity_id=?", (data.get("id"),))
    check("W9.4 вложение сохранено в существующий storage как Document (document_service "
          "вызван через inbox_attachments, не редактировался)",
          docs and docs[0][0] == 1, f"{docs}")
    resp2 = api.http.post("/integrations/email/mime-inbound", content=eml,
                          headers={"Content-Type": "message/rfc822"})
    data2 = resp2.json().get("data") or {}
    docs2 = db_rows("SELECT COUNT(*) FROM documents WHERE entity_type='email_message' "
                    "AND entity_id=?", (data.get("id"),))
    check("W9.5 повторная доставка того же Message-ID → DUPLICATE (дедуп), вложения не дублируются",
          resp2.status_code == 200 and data2.get("status") == "DUPLICATE"
          and data2.get("dedup") == "message_id" and data2.get("id") == data.get("id")
          and docs2[0][0] == 1, f"st={resp2.status_code} {str(data2)[:160]} docs={docs2}")


def main() -> int:
    global DB_PATH
    from isolated_backend import isolated_backend

    with isolated_backend(env_extra={
        # изолированный контур: SSRF-обход для loopback stub-серверов + лимит AI
        "MC_ALLOW_LOCAL_OUTBOUND": "1",
        "MC_RATE_LIMIT_AI_PER_MINUTE": "3",
    }) as mc:
        DB_PATH = mc.db_path
        os.environ["MC_SMOKE_BASE"] = mc.base
        os.environ["MC_SMOKE_HEALTH"] = mc.health
        os.environ["MC_DB_PATH"] = mc.db_path
        os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{DB_PATH}"
        from smoke_common import Api, register_or_login

        api = Api(register_or_login(Api()))
        api.org_id = _org_ids()
        w1_transport_matrix(api)
        w2_xml_parser()
        w3_edi_parser()
        w4_remote_adapters()
        w5_supplier_import(api)
        w6_messaging(api)
        w7_dlq(api)
        w8_rate_limiting(api)
        w9_email_mime(api)

    print()
    if failures:
        print(f"W15 BLOCK E: {len(failures)} FAIL из {CHECKS['n']}")
        for f in failures:
            print("  -", f)
        return 1
    print(f"W15 BLOCK E: ALL PASS ({CHECKS['n']} проверок)")
    return 0


def _org_ids() -> str:
    rows = db_rows(
        "SELECT om.organization_id FROM organization_members om "
        "JOIN users u ON u.id = om.user_id WHERE u.email = 'smoke@modulcontrol.ru'")
    if not rows:
        raise SystemExit("SMOKE-организация не найдена")
    return rows[0][0]


if __name__ == "__main__":
    raise SystemExit(main())
