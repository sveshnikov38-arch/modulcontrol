"""Demand Engine: покрытие потребности на всём жизненном цикле поставки.

P0-5 (аддитивное расширение, ТЗ 27 ч.2, 10.33): поверх прежней цепочки
REQUIRED → STOCK → RESERVED → ORDERED → NEED добавлены стадии
CONFIRMED → EXPECTED → RECEIVED, серверная формула GAP, row_status
(COVERED/PARTIAL/OPEN/RISK), риск остановки проекта и объяснимые источники.

ЗАФИКСИРОВАННАЯ СЕРВЕРНАЯ СЕМАНТИКА (единственный источник определения):

REQUIRED    Потребность проекта по текущей (current) версии спецификации,
            агрегированная по equipment_id (дубли позиции в спецификации
            суммируются — иначе одна потребность считалась бы дважды).
STOCK       Физический остаток по позиции: Σ quantity по ВСЕМ складам org
            (StockItem). Прежняя реализация брала произвольную первую строку —
            при нескольких складах занижала остаток.
RESERVED    Σ reserved_quantity: зарезервировано и недоступно для новой
            потребности.
AVAILABLE   max(STOCK − RESERVED, 0) — прежняя семантика сохранена.
ORDERED     Накопленно заказано по позициям PO проекта со статусом не в
            {DRAFT, CANCELLED}. Прежняя семантика НЕ изменена (включает
            уже полученное; историческая линза).
CONFIRMED   Заказано и подтверждено поставщиком: Σ qty позиций PO, прошедших
            подтверждение (PO.status ∈ {CONFIRMED, PARTIALLY_RECEIVED,
            RECEIVED, CLOSED}). Подтверждение = легальный переход
            SENT → CONFIRMED («Подтверждено поставщиком», workflow
            PURCHASE_ORDER). Информационная линза: в GAP не входит.
EXPECTED    Ожидается к получению по АКТИВНЫМ заказам (PO.status ∈ {SENT,
            CONFIRMED, PARTIALLY_RECEIVED}): Σ max(qty − received_quantity, 0)
            по позициям. ETA = min(expected_date) позиций с остатком > 0
            (fallback PO.expected_delivery_date).
RECEIVED    Фактически принято: Σ accepted_quantity по DeliveryItem поставок
            проекта (delivery.project_id или PO проекта) со статусом
            ACCEPTED | PARTIALLY_ACCEPTED — тот же критерий «принято», что и
            в Project Truth (delivered). Поставки в статусе RECEIVED/INSPECTION
            ещё не «приняты» — они в RECEIVED_PENDING.
RECEIVED_PENDING  Доставлено на площадку, приёмка не завершена:
            Σ delivered_quantity по поставкам в статусе RECEIVED | INSPECTION.
INSTALLED   Σ InstalledEquipment по проекту (финал цепочки
            требуется → заказано → подтверждено → ожидается → получено →
            смонтировано).

БЕЗ ДВОЙНОГО СЧЁТА — ИНВАРИАНТ (зафиксирован, регресс в smoke-сценарии 13):
    Одна и та же единица физического покрытия никогда не учитывается
    одновременно более чем в одном bucket покрытия (AVAILABLE / RECEIVED /
    RECEIVED_PENDING / EXPECTED). Путь единицы заказа:
      EXPECTED (остаток активного PO) → доставка (receive: po_item.received_quantity
      += qty, единица ПОКИДАЕТ EXPECTED) → RECEIVED_PENDING (поставка RECEIVED/
      INSPECTION) → приёмка (ACCEPTED/PARTIALLY_ACCEPTED) → RECEIVED
      (accepted_quantity). Отклонённая при приёмке единица (accepted < delivered)
      не считается НИГДЕ — фактический GAP обязывает дозаказать (не списывается
      молча и не дублируется).
    Единицы склада (AVAILABLE) физически отличны от единиц поставок: приёмка
    поставки НЕ создаёт StockItem (нет авто-оприходования), поэтому пересечения
    склад/поставка невозможны. RESERVED — линза, в покрытие не входит.
    Поставки без equipment_id не атрибутируются (видны в аудите поставок);
    поставка с purchase_order_id создаётся только с проектом заказа (validate
    create, resources.py) — кросс-проектного учёта одной единицы нет.
    Отменённые заказы (CANCELLED) не считаются нигде; закрытый после частичной
    поставки заказ даёт EXPECTED = 0 — фактический GAP обнаруживается (кейс
    «заказано 10, получено 6, остальное закрыто»). Проверка-идентичность для
    позиций без брака: EXPECTED = ORDERED(активные+закрытые PO) − RECEIVED −
    RECEIVED_PENDING — регресс в smoke Case 6.

ФОРМУЛА GAP (серверная, зафиксирована):
    EFFECTIVE_COVERAGE = AVAILABLE + RECEIVED + RECEIVED_PENDING + EXPECTED
    GAP = max(REQUIRED − EFFECTIVE_COVERAGE, 0)

CONFIRMED в покрытие не входит (это обещание, а не единица в пути/на складе).
LEGACY net_need = max(REQUIRED − AVAILABLE − ORDERED, 0) сохранён без изменений
для обратной совместимости UI/интеграций.

ROW_STATUS (формализованные правила, не «по количеству»):
    RISK     есть хотя бы один risk-флаг (см. risk_flags) — датный риск или
             открытая недопоставка перевешивает объёмную классификацию;
    COVERED  GAP = 0 и риск-флагов нет — потребность обеспечена;
    PARTIAL  GAP > 0 и EFFECTIVE_COVERAGE > 0 — покрыта только часть;
    OPEN     GAP > 0 и EFFECTIVE_COVERAGE = 0 — нет ни склада, ни заказов,
             ни поставок.

RISK-ФЛАГИ:
    ETA_AFTER_REQUIRED     ETA > требуемой даты (поставка опоздает) —
                           риск остановки даже при формально полном покрытии;
    ETA_MISSING            требуемая дата известна, GAP > 0, EXPECTED = 0 —
                           к сроку ничего не едет (ETA отсутствует);
    INSUFFICIENT_EXPECTED  требуемая дата известна, GAP > 0, EXPECTED < GAP —
                           в пути меньше, чем не хватает;
    OPEN_SHORTAGE          открытая недопоставка (Shortage OPEN/
                           PARTIALLY_CLOSED) — поставщик уже нарушил
                           обязательства, ожидаемый остаток под вопросом.

UNKNOWN: показатель не «выдумывается», если БД не позволяет его определить:
даты отсутствуют → required_date/expected_date = None, датные флаги не
возникают; поставки без equipment_id не атрибутируются в покрытие
(видны в аудите поставок), позиция без спецификации не попадает в расчёт.

LIFECYCLE АВТО-ISSUE ДЕФИЦИТА (зафиксирован, см. services/demand_service.py;
синхронизация — ТОЛЬКО при POST /demand/recalculate, GET чистый):
    GAP > 0          → авто-Issue SUPPLY_SHORTAGE открыт (дедуп по fingerprint
                       project+type+equipment; RESOLVED дедупом не считается);
    GAP уменьшился   → Issue обновляется актуальными снимками (заголовок/снимки/
                       severity), occurrence_count++ — каждое переобнаружение в audit;
    GAP = 0          → авто-Issue RESOLVED: resolution «кто/когда» (система,
                       Demand Engine), resolved_at, audit + событие; запись,
                       evidence и occurrence history СОХРАНЯЮТСЯ;
    ETA-риск ушёл    → авто-Issue SUPPLY_DELAY RESOLVED (симметрично).
    Авто-close затрагивает ТОЛЬКО source_type=DEMAND_COVERAGE (и связку
    Shortage→DELIVERY_AUDIT при физическом покрытии недопоставки) из открытых
    статусов; ручные Issues (USER) и финальные решения человека не трогаются.
    Shortage-записи аудита поставок: физически покрыта → CLOSED, остаток
    компенсирован EXPECTED → PARTIALLY_CLOSED, реальный дефицит → статус
    сохраняется (активный блокер). Удаление записей не производится нигде.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date as date_cls

# Статусы PO, прошедших подтверждение поставщика (SENT → CONFIRMED, workflow PURCHASE_ORDER)
PO_CONFIRMED_STATUSES = ("CONFIRMED", "PARTIALLY_RECEIVED", "RECEIVED", "CLOSED")
# Активные заказы: ожидается остаток к получению
PO_ACTIVE_STATUSES = ("SENT", "CONFIRMED", "PARTIALLY_RECEIVED")
# Заказы, попадающие в линзу ORDERED (прежняя семантика, не менялась)
PO_ORDERED_EXCLUDED = ("DRAFT", "CANCELLED")
# Поставки: приёмка завершена (единица считается «полученной»)
# W15-A1 (ТЗ 10.39, R-10-039): ACCEPTED_WITH_APPROVAL — согласованная приёмка
# замены, тоже факт приёмки (аддитивно; прежние статусы не изменены)
DELIVERY_ACCEPTED_STATUSES = ("ACCEPTED", "PARTIALLY_ACCEPTED", "ACCEPTED_WITH_APPROVAL")
# Поставки: на площадке, приёмка не завершена
DELIVERY_PENDING_STATUSES = ("RECEIVED", "INSPECTION")

ROW_STATUSES = ("COVERED", "PARTIAL", "OPEN", "RISK")


def q(x) -> float:
    """Округление до 3 знаков: Numeric(18,3) без плавающей пыли."""
    return round(float(x or 0), 3)


@dataclass
class DemandRow:
    """Строка потребности по одной позиции оборудования.

    Прежние поля (required/stock/reserved/available/ordered/net_need) сохранены
    с прежней семантикой; новые добавлены аддитивно (P0-5).
    """
    equipment_id: str
    name: str
    part_number: str | None = None
    required: float = 0.0
    stock: float = 0.0
    reserved: float = 0.0
    ordered: float = 0.0
    # --- P0-5: покрытие жизненного цикла ---
    confirmed: float = 0.0
    expected: float = 0.0
    received: float = 0.0
    received_pending: float = 0.0
    installed: float = 0.0
    required_date: str | None = None
    expected_date: str | None = None  # ETA по активным заказам
    risk_flags: list[dict] = field(default_factory=list)
    sources: dict = field(default_factory=dict)

    @property
    def available(self) -> float:
        return max(self.stock - self.reserved, 0.0)

    @property
    def net_need(self) -> float:
        """Required − Available − Already Ordered = Need (ТЗ 10.33, legacy)."""
        return max(self.required - self.available - self.ordered, 0.0)

    @property
    def effective_coverage(self) -> float:
        """Реальное покрытие: склад (доступный) + принято + на площадке + ожидается."""
        return self.available + self.received + self.received_pending + self.expected

    @property
    def gap(self) -> float:
        """Серверная формула GAP (P0-5): max(REQUIRED − EFFECTIVE_COVERAGE, 0)."""
        return max(self.required - self.effective_coverage, 0.0)

    def row_status(self) -> str:
        """COVERED / PARTIAL / OPEN / RISK — по зафиксированным правилам (см. модуль)."""
        if self.risk_flags:
            return "RISK"
        if self.gap <= 0:
            return "COVERED"
        if self.effective_coverage > 0:
            return "PARTIAL"
        return "OPEN"

    def as_dict(self) -> dict:
        return {
            "equipment_id": self.equipment_id, "name": self.name, "part_number": self.part_number,
            # legacy-поля (семантика не менялась)
            "required": q(self.required), "stock": q(self.stock), "reserved": q(self.reserved),
            "available": q(self.available), "ordered": q(self.ordered), "net_need": q(self.net_need),
            # P0-5: покрытие жизненного цикла поставки
            "confirmed": q(self.confirmed), "expected": q(self.expected),
            "received": q(self.received), "received_pending": q(self.received_pending),
            "installed": q(self.installed),
            "effective_coverage": q(self.effective_coverage), "gap": q(self.gap),
            "required_date": self.required_date, "expected_date": self.expected_date,
            "row_status": self.row_status(),
            "risk_flags": self.risk_flags,
            "sources": self.sources,
        }


def compute_demand(rows: list[DemandRow]) -> list[DemandRow]:
    """Прежняя контрактная функция: только позиции с потребностью > 0."""
    return [r for r in rows if r.required > 0]


def eta_risk_flags(required_date: str | None, expected_date: str | None,
                   gap: float, expected: float, open_shortage: bool) -> list[dict]:
    """Риск-флаги по зафиксированным правилам (чистая функция — unit-тестабельно).

    required_date/expected_date — ISO-строки или None (UNKNOWN, флаг не возникает).
    """
    flags: list[dict] = []
    if open_shortage:
        flags.append({
            "code": "OPEN_SHORTAGE",
            "message": "Открытая недопоставка: поставщик уже нарушил сроки/объём — ожидаемый остаток под вопросом",
        })
    if not required_date:
        return flags
    if gap > 0 and expected <= 0:
        flags.append({
            "code": "ETA_MISSING",
            "message": f"Требуется к {required_date}, дефицит {q(gap):g} — в пути ничего нет (ETA отсутствует)",
        })
    elif gap > 0 and expected < gap:
        flags.append({
            "code": "INSUFFICIENT_EXPECTED",
            "message": f"Требуется к {required_date}: в пути {q(expected):g}, дефицит останется {q(gap):g}",
        })
    if required_date and expected_date and expected_date > required_date:
        days_late = (date_cls.fromisoformat(expected_date) - date_cls.fromisoformat(required_date)).days
        flags.append({
            "code": "ETA_AFTER_REQUIRED",
            "message": f"Поставка ожидается {expected_date} — позже требуемой даты {required_date} на {days_late} дн.",
            "days_late": days_late,
        })
    return flags
