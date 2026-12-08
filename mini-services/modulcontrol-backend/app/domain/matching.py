"""Matching Engine — один из важнейших компонентов системы (ТЗ 10 ч.1, 13-15 ч.2, 7.13-7.15).

Понимает, что «ABC-200», «ABC 200», «ABC200», «Контроллер ABC-200» — одна модель,
но не считает их идентичными без проверки контекста. Результат: MATCHED /
POSSIBLE_MATCH / ALTERNATIVE / CONFLICT / UNKNOWN.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

# --- Нормализация артикулов (ТЗ 10 ч.1) ---

_TRANS_TABLE = str.maketrans({"А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H", "О": "O", "Р": "P", "С": "C", "Т": "T", "Х": "X"})


def normalize_article(raw: str | None) -> str:
    """ABC-200 / ABC 200 / ABC200 / abc200 → abc200. Кириллические омоглифы → латиница."""
    if not raw:
        return ""
    s = unicodedata.normalize("NFKC", str(raw)).upper().translate(_TRANS_TABLE)
    s = re.sub(r"[^A-Z0-9]+", "", s)
    return s.strip()


def extract_articles_from_text(text: str | None) -> list[str]:
    """Поиск похожих на артикул токенов в тексте (для извлечения из документов)."""
    if not text:
        return []
    candidates = re.findall(r"\b[A-Za-z]{2,5}[-\s]?\d{2,6}(?:[-\s]?[A-Za-z0-9]{1,6})*\b", text)
    return [normalize_article(c) for c in candidates if normalize_article(c)]


# --- Оценка совпадения ---

@dataclass
class MatchCandidate:
    equipment_id: str
    name: str
    manufacturer: str | None = None
    part_number: str | None = None
    default_price: float | None = None   # цена каталога — для UI подбора и КП из требований
    currency: str | None = None
    score: float = 0.0
    match_type: str = "UNKNOWN"  # EXACT | ORIGINAL | APPROVED_ALTERNATIVE | POTENTIAL_ALTERNATIVE | PARTIAL_MATCH | INCOMPATIBLE
    result: str = "UNKNOWN"  # для пользователя: MATCHED | POSSIBLE_MATCH | ALTERNATIVE | CONFLICT | UNKNOWN
    reasons: list[str] = field(default_factory=list)  # «почему предложено» (ТЗ 6.14)
    matched_parameters: list[str] = field(default_factory=list)
    missing_parameters: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    # W14 Block D (R-07-013): трассировка стадий Technical Matching pipeline
    # (article/manufacturer/parameters/semantic/compatibility/history/availability).
    stage_hits: dict | None = None


def score_requirement_to_equipment(
    req: dict,  # {name, manufacturer, model, article, quantity, unit, parameters: {...}}
    eq: dict,   # {name, manufacturer, model, part_number, normalized_part_number, parameters: {...}}
    approved_alternative_ids: set[str] | None = None,
    incompatible_ids: set[str] | None = None,
) -> MatchCandidate:
    """Детерминированное сопоставление по артикулу → производителю → названию → параметрам (ТЗ 7.13)."""
    approved_alternative_ids = approved_alternative_ids or set()
    incompatible_ids = incompatible_ids or set()
    cand = MatchCandidate(
        equipment_id=eq["id"], name=eq["name"],
        manufacturer=eq.get("manufacturer"), part_number=eq.get("part_number"),
        default_price=eq.get("default_price"), currency=eq.get("currency"),
    )

    if eq["id"] in incompatible_ids:
        cand.match_type, cand.result, cand.score = "INCOMPATIBLE", "CONFLICT", 0.0
        cand.conflicts.append("зафиксирована несовместимость")
        return cand

    req_article = normalize_article(req.get("article") or req.get("model"))
    eq_article = normalize_article(eq.get("part_number") or eq.get("model"))

    if req_article and eq_article and req_article == eq_article:
        cand.score = 0.99
        cand.match_type = "ORIGINAL"
        cand.result = "MATCHED"
        cand.reasons.append("точное совпадение артикула")
        cand.matched_parameters.append("article")
        if (req.get("manufacturer") or "").lower() == (eq.get("manufacturer") or "").lower():
            cand.reasons.append("совпадает производитель")
            cand.matched_parameters.append("manufacturer")
        return cand

    # частичное совпадение артикула (та же серия)
    if req_article and eq_article and (req_article in eq_article or eq_article in req_article):
        cand.score = 0.82
        cand.match_type = "POTENTIAL_ALTERNATIVE"
        cand.result = "POSSIBLE_MATCH"
        cand.reasons.append("артикул той же серии")
        cand._series_hit = True  # type: ignore[attr-defined]

    # производитель
    same_manufacturer = bool(req.get("manufacturer")) and (req.get("manufacturer", "").lower() == (eq.get("manufacturer") or "").lower())
    if same_manufacturer:
        cand.score = max(cand.score, 0.55)
        cand.reasons.append("совпадает производитель")
        cand.matched_parameters.append("manufacturer")

    # название (слова): containment — пересечение относительно более короткого
    # набора слов (каталожные названия короткие, требования из писем — длинные)
    req_words = {w for w in re.split(r"\W+", (req.get("name") or "").lower()) if len(w) > 2}
    eq_words = {w for w in re.split(r"\W+", (eq.get("name") or "").lower()) if len(w) > 2}
    if req_words and eq_words:
        overlap = len(req_words & eq_words) / min(len(req_words), len(eq_words))
        if overlap >= 0.5:
            cand.score = max(cand.score, 0.5 + 0.3 * overlap)
            cand.reasons.append(f"пересечение названия ({int(overlap * 100)}%)")

    # параметры (ТЗ 7.14): matched / missing / conflicts
    req_params = req.get("parameters") or {}
    eq_params = eq.get("parameters") or {}
    for key, rv in req_params.items():
        ev = eq_params.get(key)
        if ev is None:
            cand.missing_parameters.append(key)
            continue
        if str(rv).strip().lower() == str(ev).strip().lower():
            cand.matched_parameters.append(key)
            cand.score = min(0.98, max(cand.score, 0.6) + 0.05)
        else:
            cand.conflicts.append(f"{key}: требуется {rv}, у кандидата {ev}")

    if cand.conflicts:
        cand.result = "CONFLICT"
        cand.match_type = "PARTIAL_MATCH"
    elif eq["id"] in approved_alternative_ids and cand.score >= 0.4:
        # Утверждённый аналог усиливает ТОЛЬКО уже обоснованный кандидат (ТЗ 7.14):
        # сам по себе статус аналога не является основанием совпадения.
        cand.score = max(cand.score, 0.9)
        cand.match_type = "APPROVED_ALTERNATIVE"
        cand.result = "ALTERNATIVE"
        cand.reasons.append("утверждённый аналог")
    elif cand.score >= 0.9:
        cand.result = "MATCHED"
        if cand.match_type == "UNKNOWN":
            cand.match_type = "ORIGINAL"
    elif cand.score >= 0.6:
        cand.result = "POSSIBLE_MATCH" if cand.match_type != "APPROVED_ALTERNATIVE" else "ALTERNATIVE"
        if cand.match_type == "UNKNOWN":
            cand.match_type = "POTENTIAL_ALTERNATIVE"
    elif cand.score >= 0.4:
        cand.result = "POSSIBLE_MATCH"
        cand.match_type = "PARTIAL_MATCH"
    else:
        cand.result = "UNKNOWN"
    return cand


def confidence_level(confidence: float | None) -> str:
    """Уровни уверенности (ТЗ 11 ч.1): HIGH/MEDIUM/LOW/UNKNOWN вместо ложной точности (7.47)."""
    if confidence is None:
        return "UNKNOWN"
    if confidence >= 0.95:
        return "HIGH"
    if confidence >= 0.8:
        return "MEDIUM"
    if confidence >= 0.6:
        return "LOW"
    return "UNKNOWN"


def needs_human_review(confidence: float | None, criticality: str = "NORMAL") -> bool:
    """Confidence — не единственный критерий: учитываем критичность (ТЗ 11 ч.1)."""
    if criticality in ("HIGH", "CRITICAL"):
        return confidence is None or confidence < 0.9
    return confidence is None or confidence < 0.6
