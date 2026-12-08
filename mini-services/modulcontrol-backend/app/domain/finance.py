"""Финансовая доменная логика: маржа, waterfall, прогноз (ТЗ 17-18 ч.2, 44-45 ч.2, 9.72, 10.84)."""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP


def d(value) -> Decimal:
    return Decimal(str(value if value is not None else 0))


def q2(value: Decimal) -> float:
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


@dataclass
class QuoteItemCalc:
    description: str
    quantity: float
    unit: str = "шт"
    buy_price: Decimal = Decimal(0)
    logistics: Decimal = Decimal(0)
    other: Decimal = Decimal(0)
    markup_percent: Decimal = Decimal(0)
    discount: Decimal = Decimal(0)

    @property
    def real_cost(self) -> Decimal:
        """BUY + LOGISTICS + OTHER = REAL COST (ТЗ 17 ч.2)."""
        return (self.buy_price + self.logistics + self.other) * d(self.quantity)

    @property
    def base_sale(self) -> Decimal:
        unit_price = self.buy_price * (1 + self.markup_percent / 100)
        return unit_price * d(self.quantity)

    @property
    def sale(self) -> Decimal:
        return self.base_sale - self.discount

    @property
    def gross_profit(self) -> Decimal:
        """SALE − REAL COST = GROSS PROFIT."""
        return self.sale - self.real_cost


@dataclass
class QuoteTotals:
    subtotal: Decimal = Decimal(0)   # продажа без скидки
    discount: Decimal = Decimal(0)
    cost: Decimal = Decimal(0)       # себестоимость
    margin: Decimal = Decimal(0)     # абсолютная прибыль
    margin_percent: Decimal = Decimal(0)
    total: Decimal = Decimal(0)

    def as_dict(self) -> dict:
        return {
            "subtotal": q2(self.subtotal), "discount": q2(self.discount), "cost": q2(self.cost),
            "margin": q2(self.margin), "margin_percent": float(self.margin_percent.quantize(Decimal("0.01"))),
            "total": q2(self.total),
        }


def calculate_quote(items: list[QuoteItemCalc]) -> QuoteTotals:
    """Расчёт выполняется ТОЛЬКО backend'ом (ТЗ 5.18)."""
    totals = QuoteTotals()
    for item in items:
        totals.subtotal += item.base_sale
        totals.discount += item.discount
        totals.cost += item.real_cost
        totals.margin += item.gross_profit
    totals.total = totals.subtotal - totals.discount
    if totals.total > 0:
        totals.margin_percent = (totals.margin / totals.total) * 100
    return totals


def margin_guard_status(margin_percent: float, minimum_margin: float = 18.0, critical_margin: float = 10.0) -> dict:
    """Margin Guard: WARNING ниже минимума, APPROVAL_REQUIRED ниже критического (ТЗ 18 ч.2, 10.26)."""
    mp = d(margin_percent)
    if mp < d(critical_margin):
        return {"status": "BLOCKED", "approval_required": True,
                "message": f"Маржа {mp}% ниже критического порога {critical_margin}%. Отправка заблокирована."}
    if mp < d(minimum_margin):
        return {"status": "WARNING", "approval_required": True,
                "message": f"Маржа {mp}% ниже минимальной {minimum_margin}%. Требуется согласование."}
    return {"status": "OK", "approval_required": False, "message": f"Маржа {mp}% выше минимального порога {minimum_margin}%."}


@dataclass
class WaterfallStep:
    label: str
    amount: Decimal
    kind: str = "cost"  # start | cost | result


def margin_waterfall(
    contract_value: float,
    equipment_cost: float = 0,
    logistics: float = 0,
    labor: float = 0,
    other: float = 0,
    discounts: float = 0,
    penalties: float = 0,
    result_label: str = "Маржа (плановая база)",
) -> list[WaterfallStep]:
    """Margin Waterfall: где исчезла прибыль (ТЗ 45 ч.2, 6.31, 9.72, 10.84).

    Базис — плановая выручка: итоговый шаг честно назван «Маржа (плановая база)»,
    а не «Фактическая маржа» (подмена факта планом устранена — аудит F-04).
    Затраты передаются каноническими (нетто: принятая часть заказа не удваивается).
    """
    steps = [WaterfallStep("Стоимость договора", d(contract_value), "start")]
    for label, value in [
        ("Закупка оборудования", equipment_cost), ("Логистика", logistics),
        ("Работы и персонал", labor), ("Доп. расходы", other),
        ("Скидки", discounts), ("Неустойки", penalties),
    ]:
        if value:
            steps.append(WaterfallStep(label, d(value), "cost"))
    result = d(contract_value) - sum(s.amount for s in steps[1:])
    steps.append(WaterfallStep(result_label, result, "result"))
    return steps


def forecast_margin(planned_margin_percent: float, factors: list[dict]) -> dict:
    """Прогноз всегда помечается FORECAST ≠ FACT (ТЗ 5.46, 10.70)."""
    mp = d(planned_margin_percent)
    total_delta = Decimal(0)
    detail = []
    for f in factors:  # [{label, delta_percent}]
        delta = d(f.get("delta_percent", 0))
        total_delta += delta
        detail.append({"label": f.get("label"), "delta_percent": float(delta)})
    forecast = mp + total_delta
    return {
        "planned_margin_percent": float(mp),
        "forecast_margin_percent": float(forecast.quantize(Decimal("0.1"))),
        "factors": detail,
        "kind": "FORECAST",  # отображать как прогноз
    }
