"""EDI-парсеры: UN/EDIFACT (минимальный) + ANSI X12 (минимальный) (R-12-004, ТЗ 12.7).

EDIFACT: сегменты разделяются апострофом `'`, элементы `+`, компоненты `:`,
release-символ `?`. Поддерживается UNA (сервисная строка с нестандартными
разделителями). Сообщения UNH..UNT; позиции прайса собираются из LIN-сегментов
(PIA/IMD/QTY/PRI/DTM/CUX — синтаксис 2/3: код+значение).

X12: сегменты `~`, элементы `*`, компоненты `>` (или `:` в ISA16);
транзакции ST..SE; позиции из LIN/PO1 (REF/QTY/DTM сегменты между ними).

Результат: {separators, segments: [{tag, elements}], messages: [...],
records: [плоские dict для supplier-импорта]}. Ошибки — ValueError с причиной
(честный разбор, никаких «успешных» пустот при мусорном входе).
"""
from __future__ import annotations

from dataclasses import dataclass, field

MAX_EDI_BYTES = 8 * 1024 * 1024

#: коды составов наличия EDIFACT QTY qualifier 21/22/83 → availability
_QTY_QUALIFIER_AVAILABILITY = {"21": "IN_STOCK", "22": "OUT_OF_STOCK", "83": "IN_STOCK"}
#: X12 QTY qualifiers (83=on hand, 33=line item qty)
_X12_QTY_QUALIFIERS = {"83", "33"}


@dataclass
class EdiSegment:
    tag: str
    elements: list[list[str]] = field(default_factory=list)  # composite-разбор

    def component(self, element_idx: int, component_idx: int = 0) -> str:
        try:
            return self.elements[element_idx][component_idx]
        except IndexError:
            return ""

    def value(self, element_idx: int) -> str:
        return self.component(element_idx, 0)


def _split_unescaped(text: str, sep: str, release: str = "?") -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == release and i + 1 < len(text):
            buf.append(text[i + 1])
            i += 2
            continue
        if ch == sep:
            parts.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    parts.append("".join(buf))
    return parts


def parse_edifact(raw: bytes | str) -> dict:
    """Минимальный UN/EDIFACT-парсер: сегменты/элементы → структуры (R-12-004)."""
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
    if len(text) > MAX_EDI_BYTES:
        raise ValueError(f"EDI больше {MAX_EDI_BYTES} байт — отклонён")
    text = text.strip().lstrip("\ufeff")
    if not text:
        raise ValueError("EDI-файл пуст")
    if not (text.startswith("UNA") or text.startswith("UNB") or text.startswith("UNH")):
        raise ValueError("Не похоже на UN/EDIFACT: ожидается UNA/UNB/UNH в начале")

    comp_sep, data_sep, dec, release, _rep, seg_term = ":", "+", ".", "?", " ", "'"
    if text.startswith("UNA") and len(text) >= 9:
        comp_sep, data_sep, dec, release, _rep, seg_term = text[3:9]
        text = text[9:].lstrip("\n\r ")
    body = text.rstrip("\n\r ")
    if not body.endswith(seg_term):
        raise ValueError(f"EDIFACT: последний сегмент не завершён «{seg_term}»")

    segments: list[EdiSegment] = []
    for chunk in _split_unescaped(body, seg_term, release):
        chunk = chunk.strip("\n\r")
        if not chunk.strip():
            continue
        elements = _split_unescaped(chunk, data_sep, release)
        seg = EdiSegment(tag=elements[0].strip().upper(),
                         elements=[_split_unescaped(el, comp_sep, release) for el in elements[1:]])
        segments.append(seg)

    if not any(s.tag == "UNH" for s in segments):
        raise ValueError("EDIFACT: не найдено ни одного сообщения UNH")
    if not any(s.tag == "LIN" for s in segments):
        # структурно валидный interchange без позиций — честный пустой records
        return {"format": "EDIFACT", "segments": segments, "messages": [], "records": []}

    records = _edifact_records(segments)
    messages = _edifact_messages(segments)
    return {"format": "EDIFACT", "segments": segments, "messages": messages, "records": records}


def _edifact_messages(segments: list[EdiSegment]) -> list[dict]:
    messages: list[dict] = []
    current: dict | None = None
    for seg in segments:
        if seg.tag == "UNH":
            current = {"message_reference": seg.value(0), "message_type": seg.component(1, 0),
                       "lines": 0}
        elif seg.tag == "UNT" and current is not None:
            current["lines"] = current["lines"]  # UNT содержит счётчик сегментов
            messages.append(current)
            current = None
    return messages


def _edifact_records(segments: list[EdiSegment]) -> list[dict]:
    records: list[dict] = []
    cur: dict = {}
    currency = "RUB"

    def flush():
        nonlocal cur
        if cur.get("part_number") or cur.get("name"):
            records.append(cur)
        cur = {}

    for seg in segments:
        if seg.tag == "LIN":
            flush()
            # LIN+<line>++C212:<item_number> — артикул в C212 (7140)
            article = seg.component(2, 1) or seg.component(2, 0)
            if article and article.strip().upper() not in ("EN", "UP", "SA", "IN"):
                cur["part_number"] = article
        elif seg.tag == "PIA":
            # PIA+5<code>:<article>
            kind, article = seg.component(0, 0), seg.component(0, 1)
            if article and not cur.get("part_number"):
                cur["part_number"] = article
            _ = kind
        elif seg.tag == "IMD":
            text = seg.component(2, 0)
            if text and not cur.get("name"):
                cur["name"] = text
        elif seg.tag == "CUX":
            # CUX+2:EUR:9
            cur_code = seg.component(0, 1)
            if cur_code:
                currency = cur_code.upper()
                cur.setdefault("currency", currency)
        elif seg.tag == "QTY":
            qualifier, value = seg.component(0, 0), seg.component(0, 1)
            try:
                cur["quantity"] = float(value.replace(",", "."))
            except (TypeError, ValueError):
                pass
            avail = _QTY_QUALIFIER_AVAILABILITY.get(qualifier or "")
            if avail:
                cur.setdefault("availability", avail)
        elif seg.tag == "PRI":
            # PRI+AAA:<price>
            price_code, price = seg.component(0, 0), seg.component(0, 1)
            if price and price_code in ("AAA", "AAB", "CAL", ""):
                cur.setdefault("price", price)
                cur.setdefault("currency", currency)
        elif seg.tag == "RFF":
            pass
        elif seg.tag == "DTM":
            # DTM+<qualifier>:<date>:102 — срок поставки 10=shipment date
            qualifier, value = seg.component(0, 0), seg.component(0, 1)
            if qualifier in ("10", "2") and value and not cur.get("lead_time_days"):
                cur["date_hint"] = value
        elif seg.tag == "UNS":
            flush()
    flush()
    return records


def parse_x12(raw: bytes | str) -> dict:
    """Минимальный ANSI X12 850/846-парсер: сегменты/элементы → структуры."""
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
    if len(text) > MAX_EDI_BYTES:
        raise ValueError(f"EDI больше {MAX_EDI_BYTES} байт — отклонён")
    text = text.strip().lstrip("\ufeff")
    if not text.startswith("ISA"):
        raise ValueError("Не похоже на ANSI X12: ожидается сегмент ISA в начале")
    # ISA фиксированной ширины: ISA16 (component separator) — текст[104],
    # сегментный терминатор — текст[105]; проверяем консистентность.
    if len(text) <= 105:
        raise ValueError("X12: усечённый ISA-сегмент")
    data_sep = text[3]
    comp_sep = text[104]
    seg_term = text[105]
    if data_sep == seg_term or comp_sep == seg_term:
        raise ValueError("X12: неконсистентные разделители ISA (seg_term совпадает)")

    segments: list[EdiSegment] = []
    for chunk in text.split(seg_term):
        chunk = chunk.strip("\n\r ")
        if not chunk:
            continue
        elements = chunk.split(data_sep)
        seg = EdiSegment(tag=elements[0].strip().upper(),
                         elements=[el.split(comp_sep) for el in elements[1:]])
        segments.append(seg)
    if not any(s.tag == "ST" for s in segments):
        raise ValueError("X12: не найдена транзакция ST")

    records: list[dict] = []
    cur: dict = {}
    currency = "USD"

    def flush():
        nonlocal cur
        if cur.get("part_number") or cur.get("name"):
            records.append(cur)
        cur = {}

    in_line_item = False
    for seg in segments:
        if seg.tag == "PO1":
            flush()
            in_line_item = True
            article = seg.value(6)
            if article:
                cur["part_number"] = article
            try:
                cur["quantity"] = float(seg.value(1))
            except (TypeError, ValueError):
                pass
            try:
                if seg.value(3):
                    cur.setdefault("price", seg.value(3))
            except (TypeError, ValueError):
                pass
        elif seg.tag == "LIN" and in_line_item:
            flush()
            article = seg.value(2)
            if article:
                cur["part_number"] = article
        elif seg.tag in ("PID", "N1") and in_line_item:
            text_val = seg.value(4) or seg.value(1)
            if text_val and not cur.get("name"):
                cur["name"] = text_val
        elif seg.tag == "CUR" and in_line_item:
            code = seg.value(1)
            if code:
                currency = code.upper()
                cur.setdefault("currency", currency)
        elif seg.tag == "QTY" and in_line_item:
            qualifier, value = seg.value(0), seg.value(1)
            try:
                cur["quantity"] = float(value)
            except (TypeError, ValueError):
                pass
            if qualifier in _X12_QTY_QUALIFIERS:
                cur.setdefault("availability", "IN_STOCK" if qualifier == "83" else "UNKNOWN")
        elif seg.tag in ("SE", "IEA"):
            in_line_item = False
            flush()
    flush()
    return {"format": "X12", "segments": segments, "messages": [], "records": records}


def parse_edi(raw: bytes | str, *, fmt: str | None = None) -> dict:
    """Автовыбор EDI-диалекта: EDIFACT (UNB/UNH) или X12 (ISA)."""
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
    head = text.lstrip("\ufeff \n\r")[:3].upper()
    if fmt and fmt.upper() == "X12":
        return parse_x12(raw)
    if fmt and fmt.upper() in ("EDIFACT", "UNEDIFACT"):
        return parse_edifact(raw)
    if head == "ISA":
        return parse_x12(raw)
    return parse_edifact(raw)
