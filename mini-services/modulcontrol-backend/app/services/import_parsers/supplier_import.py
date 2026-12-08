"""Supplier импорт XML/EDI → нормализация → валидация → upsert → отчёт
(R-08-029, ТЗ 8.34, 12.27-12.31).

ТЗ 8.34: Supplier XML / Supplier EDI → нормализовать всё в
SupplierProduct / SupplierOffer / SupplierAvailability / SupplierPrice /
SupplierLeadTime. В существующей схеме эти аспекты покрывают модели
app/models/equipment.py:72-106:
  - Equipment              ← SupplierProduct (каталог, part_number);
  - SupplierOffer          ← SupplierOffer + SupplierAvailability + SupplierLeadTime
                             (price/currency/availability/lead_time_days/
                             minimum_quantity);
  - SupplierPriceHistory   ← SupplierPrice (append-only, ТЗ 12.30).

Пайплайн: parse (XML/EDI) → validate (обязательные поля, единицы, валюта,
цена) → upsert (дедуп supplier+part_number) → отчёт
{received, created, updated, skipped, skipped_rows[{line, reason}],
history_appended}. Ошибки валидации НЕ тихо отбрасываются — попадают в
отчёт с причиной (честный импорт).
"""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.import_parsers import edi_parser, xml_parser

logger = logging.getLogger("modulcontrol.import_parsers.supplier_import")

#: допустимые статусы наличия (ТЗ 12.31 — те же, что в integration_sync)
AVAILABILITY_STATUSES = ("IN_STOCK", "LOW_STOCK", "OUT_OF_STOCK", "ON_ORDER",
                         "DISCONTINUED", "UNKNOWN")
#: допустимые валюты (ISO-4217, частые для закупок)
ALLOWED_CURRENCIES = ("RUB", "USD", "EUR", "CNY", "KZT", "BYN", "GBP", "JPY")

MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_ROWS = 5000


def detect_format(filename: str | None, raw: bytes) -> str:
    """Формат по расширению и содержимому: XML | EDIFACT | X12."""
    lower = (filename or "").lower()
    if lower.endswith((".x12", ".850", ".846")):
        return "X12"
    if lower.endswith((".edi", ".edifact", ".unedifact")):
        return "EDIFACT"
    if lower.endswith(".xml"):
        return "XML"
    head = raw.lstrip()[:5].lstrip(b"\xef\xbb\xbf")
    if head.startswith(b"ISA"):
        return "X12"
    if head.startswith(b"UNA") or head.startswith(b"UNB") or head.startswith(b"UNH"):
        return "EDIFACT"
    if b"<" in head or head.startswith(b"<?xml"):
        return "XML"
    raise ValueError("Не удалось определить формат файла (ожидается XML, EDIFACT или X12)")


def parse_supplier_file(filename: str | None, raw: bytes) -> tuple[str, list[dict]]:
    """parse: файл → (формат, плоские записи). Ошибка формата → ValueError."""
    if not raw or not raw.strip():
        raise ValueError("Файл пуст")
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError(f"Файл больше {MAX_FILE_BYTES} байт")
    fmt = detect_format(filename, raw)
    if fmt == "XML":
        return fmt, xml_parser.parse_xml_records(raw)
    parsed = edi_parser.parse_edi(raw, fmt=fmt)
    return parsed["format"], list(parsed["records"])


def _parse_float(value: Any) -> float | None:
    if value is None:
        return None
    text = str(value).replace("\u00a0", "").replace(" ", "").replace(",", ".")
    if not text:
        return None
    return float(text)


def _parse_int(value: Any) -> int | None:
    f = _parse_float(value)
    return int(f) if f is not None else None


def validate_row(row: dict, line: int) -> tuple[dict | None, str | None]:
    """validate: обязательные поля, единицы, валюта, цена. → (row|None, reason)."""
    part_number = str(row.get("part_number") or "").strip()
    name = str(row.get("name") or "").strip()
    if not part_number and not name:
        return None, "нет артикула (part_number) и наименования"
    if not part_number:
        return None, "нет артикула (part_number) — дедуп supplier+part_number невозможен"
    price_raw = row.get("price")
    price: float | None
    try:
        price = _parse_float(price_raw)
    except (TypeError, ValueError):
        return None, f"некорректная цена: {price_raw!r}"
    if price is not None and price < 0:
        return None, "отрицательная цена"
    currency = str(row.get("currency") or "RUB").strip().upper()
    if currency not in ALLOWED_CURRENCIES:
        return None, f"валюта не поддерживается: {currency!r} (разрешены {', '.join(ALLOWED_CURRENCIES)})"
    lead_time = None
    try:
        lead_time = _parse_int(row.get("lead_time_days"))
    except (TypeError, ValueError):
        return None, f"некорректный срок поставки: {row.get('lead_time_days')!r}"
    if lead_time is not None and lead_time < 0:
        return None, "отрицательный срок поставки"
    try:
        min_qty = _parse_float(row.get("min_order_quantity"))
    except (TypeError, ValueError):
        return None, f"некорректный минимальный заказ: {row.get('min_order_quantity')!r}"
    availability = str(row.get("availability") or "UNKNOWN").strip().upper()
    if availability not in AVAILABILITY_STATUSES:
        availability = "UNKNOWN"
    quantity = None
    try:
        quantity = _parse_float(row.get("quantity"))
    except (TypeError, ValueError):
        pass
    # количество ≠ наличие: остаток > 0 при неизвестном статусе → IN_STOCK
    if availability == "UNKNOWN" and quantity is not None:
        availability = "IN_STOCK" if quantity > 0 else "OUT_OF_STOCK"
    return {
        "line": line, "part_number": part_number, "name": name,
        "model": str(row.get("model") or "").strip() or None,
        "manufacturer": str(row.get("manufacturer") or "").strip() or None,
        "description": str(row.get("description") or "").strip() or None,
        "price": price, "currency": currency, "availability": availability,
        "lead_time_days": lead_time, "minimum_quantity": min_qty,
    }, None


async def import_supplier_file(session: AsyncSession, org_id: str, supplier_id: str,
                               filename: str | None, raw: bytes, *,
                               source: str = "IMPORT") -> dict:
    """Полный импорт файла поставщика → отчёт created/updated/skipped (R-08-029)."""
    from app.models.equipment import Equipment, SupplierOffer, SupplierPriceHistory
    from app.core.db import utcnow
    from app.services.connectors import _norm_article

    report: dict = {"format": None, "received": 0, "created": 0, "updated": 0,
                    "skipped": 0, "skipped_rows": [], "history_appended": 0,
                    "equipment_created": 0, "offers_upserted": 0}
    if not supplier_id:
        report["skipped_rows"].append({"line": 0, "reason": "supplier_id обязателен"})
        report["skipped"] += 1
        return report
    fmt, records = parse_supplier_file(filename, raw)
    report["format"] = fmt
    report["received"] = len(records)
    if len(records) > MAX_ROWS:
        records = records[:MAX_ROWS]

    for line, rec in enumerate(records, start=1):
        valid, reason = validate_row(rec, line)
        if valid is None:
            report["skipped"] += 1
            report["skipped_rows"].append({"line": line, "reason": reason})
            continue
        # --- SupplierProduct: Equipment по normalized part_number (дедуп) ---
        norm = _norm_article(valid["part_number"])
        equipment = (await session.execute(select(Equipment).where(
            Equipment.organization_id == org_id,
            Equipment.deleted_at.is_(None),
            Equipment.normalized_part_number == norm))).scalars().first()
        if equipment is None and valid["name"]:
            equipment = (await session.execute(select(Equipment).where(
                Equipment.organization_id == org_id,
                Equipment.deleted_at.is_(None),
                Equipment.name == valid["name"]))).scalars().first()
        if equipment is None:
            equipment = Equipment(
                organization_id=org_id, name=valid["name"] or valid["part_number"],
                part_number=valid["part_number"], normalized_part_number=norm,
                model=valid["model"],
                default_currency=valid["currency"], default_price=valid["price"],
                status="ACTIVE", technical_attributes={"source": "SUPPLIER_IMPORT"})
            session.add(equipment)
            await session.flush()
            report["created"] += 1
            report["equipment_created"] += 1
        else:
            # обновляем только пустые/изменившиеся поля каталога (upsert)
            if valid["price"] is not None and equipment.default_price != valid["price"]:
                equipment.default_price = valid["price"]
            equipment.default_currency = equipment.default_currency or valid["currency"]
            report["updated"] += 1

        # --- SupplierOffer (цена/наличие/срок/мин-заказ) — дедуп supplier+part ---
        offer = (await session.execute(select(SupplierOffer).where(
            SupplierOffer.organization_id == org_id,
            SupplierOffer.supplier_id == supplier_id,
            SupplierOffer.equipment_id == equipment.id))).scalars().first()
        old_price = offer.price if offer else None
        if offer:
            offer.price = valid["price"] if valid["price"] is not None else offer.price
            offer.currency = valid["currency"]
            offer.availability = valid["availability"]
            offer.lead_time_days = valid["lead_time_days"] if valid["lead_time_days"] is not None else offer.lead_time_days
            offer.minimum_quantity = valid["minimum_quantity"] if valid["minimum_quantity"] is not None else offer.minimum_quantity
            offer.external_article = valid["part_number"]
            offer.source = source
            offer.last_price_update = utcnow()
        else:
            offer = SupplierOffer(
                organization_id=org_id, supplier_id=supplier_id,
                equipment_id=equipment.id, external_article=valid["part_number"],
                price=valid["price"], currency=valid["currency"],
                availability=valid["availability"], lead_time_days=valid["lead_time_days"],
                minimum_quantity=valid["minimum_quantity"], source=source,
                last_price_update=utcnow())
            session.add(offer)
        report["offers_upserted"] += 1

        # --- SupplierPrice: история цен append-only при изменении (ТЗ 12.30) ---
        if valid["price"] is not None and valid["price"] != (
                float(old_price) if old_price is not None else None):
            session.add(SupplierPriceHistory(
                organization_id=org_id, supplier_id=supplier_id,
                equipment_id=equipment.id, price=valid["price"],
                currency=valid["currency"], recorded_at=utcnow(), source=source))
            report["history_appended"] += 1
    return report
