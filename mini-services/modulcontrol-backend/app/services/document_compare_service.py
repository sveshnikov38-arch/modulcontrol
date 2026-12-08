"""Document Compare View — типизированное сравнение извлечённых строк (ТЗ 55, roadmap §C-9).

Сравниваются извлечённые строки (document_extracted_rows) двух документов либо
двух версий одного документа. Требования roadmap §C-9:

- число, цена, количество, единица измерения, артикул сравниваются по
  типизированным значениям, а не как произвольные строки;
- отсутствующее значение — НЕ различие: MISSING_ON_LEFT / MISSING_ON_RIGHT
  (неопределённость показывается честно);
- источник каждой строки сохраняется (страница/лист) — переход к доказательству;
- исходные документы не изменяются (read-only операция; аудит COMPARE —
  согласованно с /specifications/compare);
- сопоставление строк: сначала нормализованный артикул (устойчивый
  идентификатор источника), затем точное наименование (basis=NAME_MATCH —
  помечается явно, для визуального сравнения, не для связывания данных).
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.matching import normalize_article
from app.models.documents import Document, DocumentExtractedRow, DocumentVersion

_EPS = 1e-9


@dataclass
class SidePayload:
    document: Document
    version: DocumentVersion | None
    rows: list[DocumentExtractedRow]


async def _load_side(session: AsyncSession, organization_id: str,
                     document_id: str, version_id: str | None) -> SidePayload:
    doc = (await session.execute(select(Document).where(
        Document.id == document_id, Document.organization_id == organization_id))).scalars().first()
    if not doc:
        from app.core.errors import NotFound

        raise NotFound("Документ не найден")
    version = None
    if version_id:
        version = (await session.execute(select(DocumentVersion).where(
            DocumentVersion.id == version_id, DocumentVersion.document_id == doc.id))).scalars().first()
        if not version:
            from app.core.errors import NotFound

            raise NotFound("Версия документа не найдена")
    else:
        version = (await session.execute(select(DocumentVersion).where(
            DocumentVersion.id == doc.current_version_id))).scalars().first()
    rows: list[DocumentExtractedRow] = []
    if version:
        rows = (await session.execute(select(DocumentExtractedRow).where(
            DocumentExtractedRow.document_version_id == version.id).order_by(
            DocumentExtractedRow.row_index))).scalars().all()
    return SidePayload(document=doc, version=version, rows=list(rows))


def _row_dict(row: DocumentExtractedRow) -> dict:
    return {
        "row_id": row.id, "row_index": row.row_index,
        "article": row.article, "name": row.name,
        "quantity": float(row.quantity) if row.quantity is not None else None,
        "unit": row.unit, "unit_price": float(row.unit_price) if row.unit_price is not None else None,
        "page_number": row.page_number, "sheet": row.sheet, "origin": row.origin,
    }


def _norm_unit(u: str | None) -> str | None:
    return (u or "").strip().lower() or None


def _field_comparison(field: str, left, right) -> dict:
    """Типизированное сравнение одного поля пары строк.

    EQUAL — значения совпадают; DIFFERENCE — различие при наличии обоих;
    MISSING_ON_LEFT/MISSING_ON_RIGHT — значение отсутствует на одной из сторон
    (неопределённость, не различие — roadmap §C-9); NOT_AVAILABLE — нет на обеих.
    """
    if left is None and right is None:
        status = "NOT_AVAILABLE"
    elif left is None:
        status = "MISSING_ON_LEFT"
    elif right is None:
        status = "MISSING_ON_RIGHT"
    else:
        if field in ("quantity", "unit_price"):
            equal = abs(float(left) - float(right)) < _EPS
        elif field == "unit":
            equal = _norm_unit(left) == _norm_unit(right)
        elif field == "article":
            # артикул — идентификатор: нормализованное равенство (устойчивый признак)
            equal = normalize_article(str(left)) == normalize_article(str(right))
        else:
            equal = str(left).strip() == str(right).strip()
        status = "EQUAL" if equal else "DIFFERENCE"
    return {"field": field, "left": left, "right": right, "status": status}


def build_document_comparison(left: SidePayload, right: SidePayload) -> dict:
    """Построчное типизированное сравнение двух сторон (ТЗ 55: A/B с DIFFERENCE)."""
    left_rows = list(left.rows)
    right_rows = list(right.rows)

    # сопоставление: артикул (нормализованный) → точное наименование → позиция строки
    # (ТЗ 55: построчное A/B сравнение «DOCUMENT A | DOCUMENT B»; позиционная
    # связь помечается явно basis=ROW_POSITION — визуальное сравнение, не связывание)
    right_by_article: dict[str, int] = {}
    for i, r in enumerate(right_rows):
        if r.article:
            right_by_article.setdefault(normalize_article(r.article), i)
    right_by_name: dict[str, int] = {}
    for i, r in enumerate(right_rows):
        if r.name:
            right_by_name.setdefault(r.name.strip().lower(), i)

    used_right: set[int] = set()
    pairs: list[dict] = []
    unmatched_left: list[DocumentExtractedRow] = []
    for l in left_rows:
        match_idx: int | None = None
        basis: str | None = None
        if l.article:
            match_idx = right_by_article.get(normalize_article(l.article))
            if match_idx is not None:
                basis = "ARTICLE_MATCH"
        if match_idx is None and l.name:
            cand = right_by_name.get(l.name.strip().lower())
            if cand is not None:
                match_idx, basis = cand, "NAME_MATCH"  # визуальное сравнение, не связывание
        if match_idx is None and l.row_index < len(right_rows) and right_rows[l.row_index].id not in used_right:
            match_idx, basis = l.row_index, "ROW_POSITION"  # ТЗ 55: построчное A/B
        if match_idx is None or match_idx in used_right:
            unmatched_left.append(l)
            continue
        used_right.add(match_idx)
        r = right_rows[match_idx]
        pairs.append({
            "match_basis": basis,
            "left_row": {**_row_dict(l), "document_id": left.document.id,
                         "version_id": left.version.id if left.version else None,
                         "document_name": left.document.name},
            "right_row": {**_row_dict(r), "document_id": right.document.id,
                          "version_id": right.version.id if right.version else None,
                          "document_name": right.document.name},
            "comparison": [_field_comparison(f, getattr(l, f), getattr(r, f))
                           for f in ("article", "name", "quantity", "unit", "unit_price")],
        })

    unmatched_right = [right_rows[i] for i in range(len(right_rows)) if i not in used_right]
    for l in unmatched_left:
        pairs.append({
            "match_basis": None,
            "left_row": {**_row_dict(l), "document_id": left.document.id,
                         "version_id": left.version.id if left.version else None,
                         "document_name": left.document.name},
            "right_row": None,
            "comparison": [_field_comparison(f, getattr(l, f), None)
                           for f in ("article", "name", "quantity", "unit", "unit_price")],
        })
    for r in unmatched_right:
        pairs.append({
            "match_basis": None,
            "left_row": None,
            "right_row": {**_row_dict(r), "document_id": right.document.id,
                          "version_id": right.version.id if right.version else None,
                          "document_name": right.document.name},
            "comparison": [_field_comparison(f, None, getattr(r, f))
                           for f in ("article", "name", "quantity", "unit", "unit_price")],
        })

    flat = [c for p in pairs for c in p["comparison"]]
    summary = {
        "pairs": len(pairs),
        "differences": sum(1 for c in flat if c["status"] == "DIFFERENCE"),
        "equal": sum(1 for c in flat if c["status"] == "EQUAL"),
        "missing_on_left": sum(1 for c in flat if c["status"] == "MISSING_ON_LEFT"),
        "missing_on_right": sum(1 for c in flat if c["status"] == "MISSING_ON_RIGHT"),
        "not_available": sum(1 for c in flat if c["status"] == "NOT_AVAILABLE"),
        "unmatched_left_rows": len(unmatched_left),
        "unmatched_right_rows": len(unmatched_right),
        "left_rows": len(left_rows),
        "right_rows": len(right_rows),
    }

    def _side(side: SidePayload) -> dict:
        v = side.version
        return {
            "document_id": side.document.id,
            "document_name": side.document.name,
            "document_type": side.document.document_type,
            "status": side.document.status,
            "entity_type": side.document.entity_type,
            "entity_id": side.document.entity_id,
            "classification": side.document.classification,
            "version": {"id": v.id, "version_number": v.version_number, "file_name": v.file_name,
                        "sha256": v.sha256, "page_count": v.page_count,
                        "ocr_status": v.ocr_status, "extraction_status": v.extraction_status} if v else None,
            "rows_count": len(side.rows),
        }

    def _limitation_message() -> str | None:
        if left_rows and right_rows:
            return None
        if not left_rows and not right_rows:
            return ("Извлечённые строки отсутствуют на обеих сторонах — документ(ы) "
                    "не содержат таблиц/позиций или обработаны до появления извлечения строк")
        return "Извлечённые строки отсутствуют на одной из сторон — сравнение неполное"

    return {
        "left": _side(left),
        "right": _side(right),
        "pairs": pairs,
        "summary": summary,
        # честное ограничение: сравнение возможно только по сохранённым извлечённым строкам
        "limitations": {
            "no_rows_left": len(left_rows) == 0,
            "no_rows_right": len(right_rows) == 0,
            "message": _limitation_message(),
        },
    }


async def compare_documents(session: AsyncSession, organization_id: str, *,
                            left_document_id: str, right_document_id: str,
                            left_version_id: str | None = None,
                            right_version_id: str | None = None) -> dict:
    """Сравнение двух документов (или версий) — read-only, без изменения исходников."""
    left = await _load_side(session, organization_id, left_document_id, left_version_id)
    right = await _load_side(session, organization_id, right_document_id, right_version_id)
    return build_document_comparison(left, right)
