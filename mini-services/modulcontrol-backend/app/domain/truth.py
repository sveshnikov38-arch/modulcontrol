"""Project Truth — производная модель подтверждённого состояния проекта (ТЗ 71 ч.2, 4.52, 9.108-9.109).

Формируется ЗАПРОСОМ из связанных сущностей, а не «магической» таблицей.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class TruthLine:
    """Строка Truth по одной позиции оборудования (ТЗ 6.18.2)."""
    key: str  # part_number или name
    name: str
    equipment_id: str | None = None
    manufacturer: str | None = None
    agreed: float = 0       # договор/спецификация (APPROVED)
    planned: float = 0      # baseline
    ordered: float = 0
    # P0-5: покрытие потребности (цепочка требуется → заказано → подтверждено →
    # ожидается → получено(delivered) → смонтировано) — аддитивно, без смены прежних смыслов
    confirmed: float = 0    # заказано и подтверждено поставщиком (PO CONFIRMED..CLOSED)
    expected: float = 0     # ожидается к получению по активным заказам (остаток)
    delivered: float = 0
    installed: float = 0
    approved: float = 0     # подтверждено актами/as-built
    changed: int = 0        # количество изменений
    unknown: int = 0
    at_risk: float = 0
    lineage: list[dict] = field(default_factory=list)  # источники значений (ТЗ 9.110)
    # FINALIZATION §5 + ACTIVATION §3A: основа связки строки. Только устойчивые
    # идентификаторы: EQUIPMENT_ID (FK) | PART_NUMBER (артикул) | UNMATCHED (связь
    # не доказана). DESCRIPTION_FALLBACK удалён: связывание по совпадению
    # названия/описания/цены запрещено (не доказательство тождества позиции).
    # Показывается в UI честно.
    match_basis: str = "EQUIPMENT_ID"
    # FINALIZATION §5: исходная утверждённая версия позиции (v1 спеки) для
    # «исходные количество-цена» (текущие — в lineage/PURCHASE_ORDER и traceability).
    initial_quantity: float | None = None
    initial_unit_price: float | None = None
    current_unit_price: float | None = None

    @property
    def shortage(self) -> float:
        return max(self.agreed - self.delivered, 0)

    @property
    def supply_gap(self) -> float:
        """P0-5: непокрытая потребность = agreed − (received + ожидается) — та же
        серверная формула, что в Demand Engine (CONFIRMED в покрытие не входит)."""
        return max(self.agreed - self.delivered - self.expected, 0)

    @property
    def installation_gap(self) -> float:
        return max(self.delivered - self.installed, 0)

    @property
    def approval_gap(self) -> float:
        return max(self.installed - self.approved, 0)

    def deviations(self) -> list[dict]:
        out = []
        if self.shortage > 0:
            out.append({"type": "SHORTAGE", "value": self.shortage, "message": f"Недопоставка: {self.shortage:g}"})
        if self.installation_gap > 0:
            out.append({"type": "NOT_INSTALLED", "value": self.installation_gap, "message": f"Не установлено: {self.installation_gap:g}"})
        if self.approval_gap > 0:
            out.append({"type": "AWAITING_APPROVAL", "value": self.approval_gap, "message": f"Ожидают подтверждения: {self.approval_gap:g}"})
        if self.changed:
            out.append({"type": "CHANGED", "value": self.changed, "message": f"Изменений позиции: {self.changed}"})
        return out


@dataclass
class ProjectTruth:
    project_id: str
    lines: list[TruthLine] = field(default_factory=list)
    financial: dict = field(default_factory=dict)
    documents_missing: list[str] = field(default_factory=list)
    open_issues: int = 0
    open_risks: int = 0
    # P1-3: конфликты источников (CONTRACT vs SPECIFICATION и др.) — система не
    # выбирает значение молча: расхождение показывается с источниками, приоритетом,
    # статусом разрешения, влиянием и требуемым действием (AI не разрешает).
    conflicts: list[dict] = field(default_factory=list)
    # MASTER SPEC S1 (группа A, ТЗ 40 ч.2): сводка as-built — исполнительная
    # документация как измерение Truth (документы/статусы/позиции/расхождения).
    # Только факты из источников; ничего не вычисляется «по догадке».
    as_built: dict | None = None
    # FINALIZATION §5: мета последнего APPROVED baseline (id/version/ approved_at) —
    # для «baseline versus current» в UI. Только чтение; planned заполняется по
    # equipment_id (устойчивая связь), без эвристик по названию/цене.
    baseline_meta: dict | None = None

    @property
    def totals(self) -> dict:
        t = {k: sum(getattr(l, k) or 0 for l in self.lines) for k in ("agreed", "planned", "ordered", "confirmed", "expected", "delivered", "installed", "approved")}
        t["shortage"] = sum(l.shortage for l in self.lines)
        t["at_risk"] = sum(l.at_risk for l in self.lines)
        t["unknown"] = sum(l.unknown for l in self.lines)
        return t

    def summary(self) -> dict:
        """PROJECT TRUTH: AGREED..AT_RISK + конфликты источников (P1-3, ТЗ 4.52)."""
        return {"project_id": self.project_id, "totals": self.totals,
                "lines": [self.line_dict(l) for l in self.lines],
                "conflicts": self.conflicts, "conflicts_count": len(self.conflicts),
                "as_built": self.as_built, "baseline": self.baseline_meta}

    @staticmethod
    def line_dict(l: TruthLine) -> dict:
        return {
            "key": l.key, "name": l.name, "equipment_id": l.equipment_id, "manufacturer": l.manufacturer,
            "agreed": l.agreed, "planned": l.planned, "ordered": l.ordered,
            "confirmed": l.confirmed, "expected": l.expected, "delivered": l.delivered,
            "installed": l.installed, "approved": l.approved, "changed": l.changed,
            "unknown": l.unknown, "at_risk": l.at_risk,
            "shortage": l.shortage, "supply_gap": l.supply_gap,
            "installation_gap": l.installation_gap, "approval_gap": l.approval_gap,
            "match_basis": l.match_basis,
            "initial_quantity": l.initial_quantity, "initial_unit_price": l.initial_unit_price,
            "current_unit_price": l.current_unit_price,
            "deviations": l.deviations(), "lineage": l.lineage,
        }


def handover_scores(truth: ProjectTruth, *, docs_total: int, docs_present: int, open_critical_issues: int,
                    open_changes: int, works_total: int, works_done: int, finance_ok: bool) -> dict:
    """Handover Score по измерениям, не «магический процент» (ТЗ 42 ч.2, 10.45-10.46)."""
    def pct(part: int, total: int) -> float:
        return round(100.0 * part / total, 1) if total else None

    equipment_pct = None
    if truth.totals["agreed"] > 0:
        equipment_pct = round(100.0 * min(truth.totals["approved"], truth.totals["agreed"]) / truth.totals["agreed"], 1)

    scores = {
        "DOCUMENTATION": pct(docs_present, docs_total),
        "EQUIPMENT": equipment_pct,
        "EXECUTION": pct(works_done, works_total),
        "APPROVALS": None if open_changes == 0 else 100.0,
        "ISSUES": None if open_critical_issues == 0 else 0.0,
        "FINANCE": 100.0 if finance_ok else 0.0,
    }
    scores["APPROVALS"] = None if open_changes == 0 else round(max(0.0, 100.0 - open_changes * 10), 1)

    known = [v for v in scores.values() if v is not None]
    reasons = []
    if open_critical_issues:
        reasons.append(f"Открытых критических проблем: {open_critical_issues}")
    if open_changes:
        reasons.append(f"Несогласованных изменений: {open_changes}")
    if docs_total > docs_present:
        reasons.append(f"Отсутствуют обязательные документы: {docs_total - docs_present}")
    if truth.totals["shortage"] > 0:
        reasons.append(f"Недопоставка: {truth.totals['shortage']:g}")
    if not finance_ok:
        reasons.append("Незакрытые финансовые вопросы")

    if not known:
        status = "UNKNOWN"
    # (v or 100) считало 0.0 как 100 — нулевой счёт документа/работ не блокировал NOT_READY
    # (найдено E2E Task 32: ворота закрытия пропускали проект без документов)
    elif any(v < 60 for v in known) or open_critical_issues > 0:
        status = "NOT_READY"
    elif reasons:
        status = "READY_WITH_WARNINGS"
    else:
        status = "READY"
    return {"scores": scores, "status": status, "reasons": reasons,
            "overall": round(sum(known) / len(known), 1) if known else None}
