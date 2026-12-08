"""Импорт RFQ из Excel и email (ТЗ 8 ч.2 модуль 8: «создать из email», «импортировать из Excel»).

Гибкое распознавание колонок Excel (наименование/кол-во/ед./артикул/...) и строк письма
(«Насос Grundfos 5 шт», «Кабель 100 м» и т.п.). Пустые строки пропускаются.
"""
from __future__ import annotations

import io
import re
from typing import Any

from app.models.commercial import Requirement, Rfq

# Алиасы колонок Excel: нормализованный заголовок → поле требования
COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "name": ("наименование", "название", "позиция", "товар", "оборудование", "описание",
             "наименование товара", "name", "item", "description", "product"),
    "quantity": ("кол-во", "количество", "кол", "quantity", "qty", "count"),
    "unit": ("ед", "ед изм", "единица", "единицы", "ед измерения", "unit"),
    "article": ("артикул", "арт", "код", "article", "sku", "code", "номер"),
    "model": ("модель", "тип", "model", "type"),
    "price": ("цена", "стоимость", "price", "cost"),
    "note": ("комментарий", "примечание", "note", "comment", " remarks"),
}

# Единицы измерения в письмах: «5 шт», «100 м²», «3 компл.» (ТЗ: \d+\s*(шт|pcs|ед|м|м²|компл))
QTY_UNIT_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(шт\.?|pcs|ед\.?|м²|м2|м3|м|комплект(?:а|ов|у|ах|ом)?|компл\.?|set)(?![а-яa-z])",
    re.IGNORECASE,
)
_LEAD_BULLET_RE = re.compile(r"^[\s\-–—*•·>]+")
_LEAD_NUMBER_RE = re.compile(r"^\d+[\.\)]\s*")
_UNIT_CANONICAL = {"pcs": "шт", "set": "компл", "м2": "м²"}


def _norm_header(value: Any) -> str:
    """«Ед. изм.» → «ед изм»; «Кол-во» → «кол-во» — для сопоставления с алиасами."""
    if value is None:
        return ""
    s = str(value).strip().lower().replace("ё", "е")
    s = re.sub(r"[\.\u00a0]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _match_column(header: str) -> str | None:
    for field, aliases in COLUMN_ALIASES.items():
        if header in aliases:
            return field
    # частичное совпадение: «наименование оборудования» → name
    for field, aliases in COLUMN_ALIASES.items():
        if header and any(header.startswith(a) or a.startswith(header) for a in aliases if len(a) > 3):
            return field
    return None


def _cell_str(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    return s or None


def _cell_number(value: Any) -> float | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip().replace(" ", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def parse_rfq_excel(content: bytes) -> list[dict]:
    """Excel → список позиций. Ищем заголовочную строку (первая строка с колонкой
    «Наименование»/«Название»/«name»/«Позиция»), дальше — строки данных.

    Возвращает [{row, name, quantity, unit, article, model, price, note}];
    полностью пустые строки пропускаются; строка с количеством, но без наименования
    возвращается с name=None — вызывающий код решает (skip + reason).
    """
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(content), data_only=True, read_only=True)
    try:
        ws = wb.active
        matrix: list[list[Any]] = []
        for row in ws.iter_rows(values_only=True):
            cells = list(row or [])
            if len(cells) > 32:  # защита от мусорных широких листов
                cells = cells[:32]
            matrix.append(cells)
    finally:
        wb.close()

    header_idx = col_map = None
    col_map: dict[str, int] = {}
    for idx, cells in enumerate(matrix[:50]):  # заголовок ищем в первых 50 строках
        mapping: dict[str, int] = {}
        for col, value in enumerate(cells):
            field = _match_column(_norm_header(value))
            if field and field not in mapping:
                mapping[field] = col
        if "name" in mapping:
            header_idx, col_map = idx, mapping
            break
    if header_idx is None:
        return []

    rows: list[dict] = []
    for idx, cells in enumerate(matrix[header_idx + 1:], start=header_idx + 2):
        if not any(_cell_str(v) for v in cells):
            continue  # пустая строка
        name = _cell_str(cells[col_map["name"]]) if "name" in col_map else None
        quantity = _cell_number(cells[col_map["quantity"]]) if "quantity" in col_map else None
        if name is None and quantity is None:
            continue  # ни наименования, ни количества — не позиция
        unit = _cell_str(cells[col_map["unit"]]) if "unit" in col_map else None
        article = _cell_str(cells[col_map["article"]]) if "article" in col_map else None
        model = _cell_str(cells[col_map["model"]]) if "model" in col_map else None
        price = _cell_number(cells[col_map["price"]]) if "price" in col_map else None
        note = _cell_str(cells[col_map["note"]]) if "note" in col_map else None
        rows.append({
            "row": idx, "name": name, "quantity": quantity, "unit": unit,
            "article": article, "model": model, "price": price, "note": note,
        })
    return rows


def parse_rfq_email_text(text: str) -> list[dict]:
    """Текст письма → позиции: строки, где есть количество (регулярка
    «\\d+\\s*(шт|pcs|ед|м|м²|компл)»); наименование — текст до количества."""
    rows: list[dict] = []
    for line_no, raw in enumerate((text or "").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith(("Subject:", "Тема:", "From:", "От:")):
            continue
        m = QTY_UNIT_RE.search(line)
        if not m:
            continue
        quantity = float(m.group(1).replace(",", "."))
        unit_raw = m.group(2).lower().rstrip(".")
        unit = _UNIT_CANONICAL.get(unit_raw, unit_raw)
        name = line[:m.start()]
        name = _LEAD_NUMBER_RE.sub("", _LEAD_BULLET_RE.sub("", name)).strip(" \t:;.,-–—")
        if not name or len(name) < 2:
            continue  # наименование — текст до количества; его нет → не позиция
        rows.append({"row": line_no, "name": name[:255], "quantity": quantity, "unit": unit})
    return rows


async def create_rfq_from_rows(
    session,
    auth,
    rows: list[dict],
    *,
    title: str,
    source_channel: str,
    description: str | None = None,
    client_id: str | None = None,
) -> tuple[Rfq, list[Requirement]]:
    """Создаёт RFQ (NEW) + Requirement на каждую строку; номер — по генератору crud
    (count+1 → RFQ-00001, с защитой от коллизии UNIQUE). Лимит тарифа — как в POST /rfqs."""
    from sqlalchemy import func, select
    from sqlalchemy.exc import IntegrityError

    from app.core import audit as audit_service
    from app.core.billing import enforce_limit_by_org_id

    await enforce_limit_by_org_id(session, auth.organization_id, "rfqs", model=Rfq)

    count = (await session.execute(
        select(func.count()).select_from(Rfq).where(Rfq.organization_id == auth.organization_id))).scalar() or 0

    def _make_rfq(number: str) -> Rfq:
        return Rfq(
            organization_id=auth.organization_id,
            number=number,
            title=title[:255],
            client_id=client_id,
            description=description,
            status="NEW",
            source_channel=source_channel,
            owner_user_id=auth.user_id,
            received_at=None,
        )

    # коллизия номера (софт-удалённые записи занимают номер в UNIQUE-индексе) —
    # та же защита, что в crud.create_item: до 3 попыток с суффиксом
    rfq: Rfq | None = None
    number = f"RFQ-{count + 1:05d}"
    for attempt in range(3):
        rfq = _make_rfq(number)
        session.add(rfq)
        try:
            await session.flush()
            break
        except IntegrityError as exc:
            await session.rollback()
            if "UNIQUE constraint" not in str(exc.orig) or attempt == 2:
                raise
            import time as _t

            number = f"RFQ-{count + 1:05d}-{_t.monotonic_ns() % 100000:05d}"

    requirements: list[Requirement] = []
    for line_no, r in enumerate(rows, start=1):
        req = Requirement(
            organization_id=auth.organization_id,
            rfq_id=rfq.id,
            line_number=line_no,
            name=r["name"],
            quantity=r.get("quantity"),
            unit=r.get("unit"),
            article=r.get("article"),
            model=r.get("model"),
            description=r.get("note"),
            status="UNKNOWN",  # до AI-обработки/подтверждения (ТЗ 4.12)
            source_fragment=r.get("source_fragment"),
        )
        session.add(req)
        requirements.append(req)
    await session.flush()
    # W15-A2 (R-10-088, ТЗ 10.88): пиннинг версии RFQ-workflow на момент создания
    # (идемпотентно; fail-open — версия это метаданные политики, не контур)
    try:
        from app.services import workflow_versioning_service

        await workflow_versioning_service.pin_instance(
            session, auth.organization_id, "RFQ", rfq.id)
    except Exception:  # noqa: BLE001
        import logging

        logging.getLogger("modulcontrol.workflow_versioning").exception(
            "rfq_workflow_pin_failed", extra={"props": {"rfq_id": rfq.id}})
    await audit_service.audit(
        session, entity_type="rfq", entity_id=rfq.id, action="CREATE",
        new_value={"number": rfq.number, "title": rfq.title, "source_channel": source_channel,
                   "imported_count": len(requirements)},
        organization_id=auth.organization_id)
    return rfq, requirements
