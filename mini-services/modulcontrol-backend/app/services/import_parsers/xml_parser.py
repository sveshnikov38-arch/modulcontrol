"""XML-парсер прайс-листов (R-12-004, ТЗ 12.7: тип интеграции XML).

Безопасность (XXE): defusedxml в requirements.txt ОТСУТСТВУЕТ (проверено), поэтому
используется стандартный xml.etree.ElementTree С ЯВНЫМ запретом внешних сущностей:
  - разбор отклоняется, если в документе есть <!DOCTYPE или <!ENTITY (DTD/сущности);
  - xml.etree в Python ≥3.8 не резолвит внешние сущности (ParseError), но
    pre-check даёт человекочитаемую ошибку и фиксирует политику fail-closed.
Небольшой размер входа ограничен (MAX_XML_BYTES) — защита от xml-bomb по объёму.

Формат входа — произвольный прайс-лист: записи ищутся по типовым тегам
(item/product/position/row/record/good/offer), поля собираются из атрибутов
и дочерних элементов. Вложенность не важна: плоские dict-строки для
supplier-импорта (R-08-029).
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any

MAX_XML_BYTES = 8 * 1024 * 1024  # 8 МБ — защита от объёмных xml-bomb

#: теги, которые распознаются как запись прайс-листа (RU/EN-типовые схемы)
RECORD_TAGS = ("item", "product", "position", "row", "record", "good", "offer",
               "товар", "позиция", "запись")

#: синонимы полей → канонические ключи supplier-импорта (R-08-029)
FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "part_number": ("partnumber", "article", "sku", "code", "артикул", "код"),
    "name": ("name", "title", "наименование", "название", "товар"),
    "model": ("model", "модель"),
    "manufacturer": ("manufacturer", "vendor", "brand", "производитель", "бренд"),
    "price": ("price", "cost", "цена", "стоимость"),
    "currency": ("currency", "валюта"),
    "unit": ("unit", "единица", "едизм", "ед"),
    "quantity": ("quantity", "qty", "stock", "количество", "остаток", "доступно"),
    "availability": ("availability", "наличие", "склад"),
    "lead_time_days": ("leadtime", "leadtimedays", "срок", "срокпоставки", "доставка"),
    "min_order_quantity": ("minorder", "minquantity", "минзаказ", "минкол"),
    "description": ("description", "описание", "примечание"),
}

_DOCTYPE_RE = re.compile(rb"<!\s*(DOCTYPE|ENTITY)", re.IGNORECASE)


def guard_xxe(raw: bytes) -> None:
    """Fail-closed запрет DTD/внешних сущностей (XXE). ValueError с причиной."""
    if len(raw) > MAX_XML_BYTES:
        raise ValueError(f"XML больше {MAX_XML_BYTES} байт — отклонён (защита от xml-bomb)")
    if _DOCTYPE_RE.search(raw):
        raise ValueError(
            "XML содержит DTD/ENTITY-декларации (<!DOCTYPE/<!ENTITY) — отклонён "
            "(XXE-защита: внешние сущности запрещены, R-12-004)")


def _local(tag: str) -> str:
    """Локальное имя тега без namespace ({ns}tag → tag)."""
    return tag.rsplit("}", 1)[-1].lower()


def _canon_field(name: str) -> str | None:
    n = _local(name).replace("_", "").replace("-", "").replace(" ", "").lower()
    for canon, aliases in FIELD_ALIASES.items():
        for alias in aliases:
            if n == alias.lower():
                return canon
    return None


def _collect_fields(elem: ET.Element) -> dict[str, Any]:
    """Собрать поля записи: атрибуты + дочерние элементы (текст и их атрибуты,
    например <Price currency=\"RUB\">1250.5</Price> → price=1250.5, currency=RUB)."""
    fields: dict[str, Any] = {}
    for key, value in elem.attrib.items():
        canon = _canon_field(key)
        if canon and value not in (None, ""):
            fields[canon] = value.strip()
    for child in elem:
        canon = _canon_field(child.tag)
        text = (child.text or "").strip()
        if canon and text:
            fields.setdefault(canon, text)
        for key, value in child.attrib.items():
            child_canon = _canon_field(key)
            if child_canon and value not in (None, ""):
                fields.setdefault(child_canon, value.strip())
    return fields


def parse_xml_records(raw: bytes | str, *, record_tag: str | None = None) -> list[dict]:
    """Разобрать XML-прайс-лист → плоские записи (R-12-004).

    record_tag — явное имя тега записи; иначе автопоиск по RECORD_TAGS
    (самый частый подходящий тег). Пустой документ/без записей → [].
    """
    guard_xxe(raw.encode() if isinstance(raw, str) else raw)
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError(f"Некорректный XML: {exc}") from exc

    if record_tag:
        wanted = _local(record_tag)
        nodes = [el for el in root.iter() if _local(el.tag) == wanted]
    else:
        counts: dict[str, list[ET.Element]] = {}
        for el in root.iter():
            if _local(el.tag) in RECORD_TAGS:
                counts.setdefault(_local(el.tag), []).append(el)
        if not counts:
            return []
        wanted, nodes = max(counts.items(), key=lambda kv: len(kv[1]))
    records = [_collect_fields(el) for el in nodes]
    return [r for r in records if r]
