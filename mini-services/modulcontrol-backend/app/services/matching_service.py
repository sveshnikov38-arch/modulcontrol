"""Matching Service: сопоставление требования с каталогом через БД (ТЗ 5.15, 13-15 ч.2, 6.14).

W14 Block D (R-07-013, ТЗ 7.13): полный пайплайн Technical Matching —
артикул → производитель → параметры → semantic → совместимость → история →
доступность. Стадии после параметров детерминированы и фиксируются как
stage_hits кандидата (evidence пайплайна); семантика — mock-embedding
(косинус, детерминированный), история — прошлые подтверждённые подборы того же
артикула, доступность — атрибут каталога. Стадии-подсказки НЕ меняют строгую
арифметику score (regression_truth_matching_strictness) — только tie-break
при равенстве и честная трассировка стадий в reasons/pipeline.
"""
from __future__ import annotations

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.matching import MatchCandidate, normalize_article, score_requirement_to_equipment
from app.models.equipment import Equipment, EquipmentAlternative, EquipmentParameter, Manufacturer
from app.models.commercial import Requirement, RequirementParameter


async def _semantic_similarity(req: dict, eq: dict) -> float:
    """Semantic-стадия (R-07-013): косинус детерминированного mock-embedding
    (hash-bag-of-words, MockProvider.embed). При подключении живого
    embedding-провайдера вызов заменяется на gateway.embed — контракт стадии
    (0..1, детерминизм тестов) сохраняется."""
    from app.ai.gateway import mock_provider

    def _text(d: dict) -> str:
        return " ".join([str(d.get("name") or "")] + [f"{k}:{v}" for k, v in (d.get("parameters") or {}).items()])

    a = await mock_provider.embed(_text(req))
    b = await mock_provider.embed(_text(eq))
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5 or 1.0
    nb = sum(y * y for y in b) ** 0.5 or 1.0
    return round(dot / (na * nb), 4)


async def _history_hits(session: AsyncSession, organization_id: str, article_norm: str) -> dict[str, int]:
    """История (R-07-013): подтверждённые подборы требований того же артикула
    (Requirement.matched_equipment_id) — сколько раз каждый кандидат уже был
    выбран человеком для этого артикула. Нормализация артикулов — в Python."""
    if not article_norm:
        return {}
    pairs = (await session.execute(select(Requirement.article, Requirement.matched_equipment_id).where(
        Requirement.organization_id == organization_id,
        Requirement.matched_equipment_id.isnot(None),
        Requirement.article.isnot(None)))).all()
    counts: dict[str, int] = {}
    for article, eq_id in pairs:
        if normalize_article(article) == article_norm and eq_id:
            counts[eq_id] = counts.get(eq_id, 0) + 1
    return counts


async def _equipment_dicts(session: AsyncSession, organization_id: str) -> list[dict]:
    rows = (await session.execute(
        select(Equipment, Manufacturer.name)
        .join(Manufacturer, Manufacturer.id == Equipment.manufacturer_id, isouter=True)
        .where(Equipment.organization_id == organization_id, Equipment.deleted_at.is_(None))
    )).all()
    result = []
    for eq, manufacturer_name in rows:
        params = (await session.execute(select(EquipmentParameter).where(EquipmentParameter.equipment_id == eq.id))).scalars().all()
        result.append({
            "id": eq.id, "name": eq.name, "model": eq.model, "part_number": eq.part_number,
            "normalized_part_number": eq.normalized_part_number,
            "manufacturer": manufacturer_name or eq.technical_attributes.get("manufacturer"),
            "default_price": float(eq.default_price or 0), "currency": eq.default_currency,
            "parameters": {p.parameter_name: (p.value_numeric if p.value_numeric is not None else p.value_text) for p in params},
        })
    return result


async def match_requirement(session: AsyncSession, organization_id: str, requirement: Requirement) -> list[MatchCandidate]:
    """Требование → кандидаты с оценкой и классификацией (ТЗ 7.13-7.14).

    W14 Block D (R-07-013): каждая стадия пайплайна фиксируется в
    candidate.stage_hits (артикул/производитель/параметры — из scorer;
    semantic/совместимость/история/доступность — здесь). Стадии не меняют
    score (кроме tie-break при равенстве) — строгая логика w13 не тронута.
    """
    params = (await session.execute(select(RequirementParameter).where(RequirementParameter.requirement_id == requirement.id))).scalars().all()
    req_dict = {
        "name": requirement.name, "manufacturer": requirement.manufacturer,
        "model": requirement.model, "article": requirement.article,
        "parameters": {p.parameter_name: (p.value_numeric if p.value_numeric is not None else p.value_text) for p in params},
    }
    catalog = await _equipment_dicts(session, organization_id)
    approved_ids = set((await session.execute(select(EquipmentAlternative.alternative_equipment_id).where(
        EquipmentAlternative.approved.is_(True)))).scalars().all())
    incompatible_ids = set((await session.execute(select(EquipmentAlternative.alternative_equipment_id).where(
        EquipmentAlternative.classification == "INCOMPATIBLE"))).scalars().all())

    article_norm = normalize_article(requirement.article or requirement.model)
    history = await _history_hits(session, organization_id, article_norm)
    # Доступность (ТЗ 12.31): SupplierOffer (где купить/цена/срок) — лучший статус
    # по офферам оборудования; без офферов — UNKNOWN (честно).
    from app.models.equipment import SupplierOffer

    offer_rows = (await session.execute(select(SupplierOffer.equipment_id, SupplierOffer.availability).where(
        SupplierOffer.organization_id == organization_id))).all()
    availability: dict[str, str] = {}
    for eq_id, avail in offer_rows:
        cur = availability.get(eq_id)
        rank = {"IN_STOCK": 3, "OUT_OF_STOCK": 2, "DISCONTINUED": 1}
        if cur is None or rank.get(avail, 0) > rank.get(cur, 0):
            availability[eq_id] = avail
    availability = {eq["id"]: availability.get(eq["id"], "UNKNOWN") for eq in catalog}

    candidates = [score_requirement_to_equipment(req_dict, eq, approved_ids, incompatible_ids) for eq in catalog]
    candidates = [c for c in candidates if c.score >= 0.4 or c.match_type == "INCOMPATIBLE"]

    # Стадии пайплайна (ТЗ 7.13): semantic → совместимость → история → доступность
    compat: dict[str, str] = {}
    for c in candidates:
        if c.match_type == "APPROVED_ALTERNATIVE":
            compat[c.equipment_id] = "APPROVED_ALTERNATIVE"
        elif c.match_type == "INCOMPATIBLE":
            compat[c.equipment_id] = "INCOMPATIBLE"
        else:
            compat[c.equipment_id] = "COMPATIBLE"
    for c in candidates:
        c.stage_hits = {
            "article": "article" in c.matched_parameters,
            "manufacturer": "manufacturer" in c.matched_parameters,
            "parameters": len(c.matched_parameters) > 2,
            "semantic": await _semantic_similarity(req_dict, next(
                (eq for eq in catalog if eq["id"] == c.equipment_id), {})),
            "compatibility": compat.get(c.equipment_id, "UNKNOWN"),
            "history": history.get(c.equipment_id, 0),
            "availability": availability.get(c.equipment_id, "UNKNOWN"),
        }
        if c.stage_hits["history"]:
            c.reasons.append(f"история: {c.stage_hits['history']} прошлых подборов этого артикула")
        if c.stage_hits["availability"] in ("OUT_OF_STOCK", "DISCONTINUED"):
            c.reasons.append(f"доступность: {c.stage_hits['availability']}")

    # ranking (ТЗ 7.13): score → semantic (tie-break) → история
    candidates.sort(key=lambda c: (c.score, c.stage_hits["semantic"], c.stage_hits["history"]),
                    reverse=True)
    return candidates[:8]


def candidate_to_dict(c: MatchCandidate) -> dict:
    return {
        "equipment_id": c.equipment_id, "name": c.name, "manufacturer": c.manufacturer,
        "part_number": c.part_number, "score": round(c.score, 3),
        "match_type": c.match_type, "result": c.result, "reasons": c.reasons,
        "matched_parameters": c.matched_parameters, "missing_parameters": c.missing_parameters,
        "conflicts": c.conflicts,
        "default_price": c.default_price, "currency": c.currency,
        "stage_hits": getattr(c, "stage_hits", None),  # R-07-013: трассировка стадий пайплайна
    }
