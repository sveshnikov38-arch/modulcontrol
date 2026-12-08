"""Единый механизм Source Priority (P1-3) — ранги источников фактов и детерминированное разрешение.

Цель (P1-3): если источники противоречат друг другу, система НЕ выбирает значение молча.

Механизм:
  факт (TruthFact: source, source_type, rank, timestamp, status, evidence)
  → resolve_facts()
  → RESOLVED (источники согласованы) | CONFLICT (расхождение: показываются ОБА
    источника — source/value/priority/resolution status/impact/action required).

Правила:
- ранг источника определяет авторитетное значение (меньше = авторитетнее);
- при равном ранге авторитетна более поздняя запись (recorded_at);
- CONFLICT НЕ разрешается AI и не «угадывается»: авторитетное значение берётся
  по корпоративному правилу приоритета, конфликт остаётся видимым
  (resolution_status=UNRESOLVED) до явного решения пользователя;
- реестр источников расширяемый: сейчас CONTRACT и APPROVED_SPECIFICATION
  (минимум P1-3); далее — DOCUMENT, CRM/ERP, PO, DELIVERY, AS-BUILT, USER, AI.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime

# Ранги источников (меньше = авторитетнее) — ТЗ 4.52-4.53, P0/P1 аудит §Source Priority.
APPROVED_SYSTEM_RECORD = 10   # утверждённая запись системы (спецификация APPROVED/current, baseline APPROVED)
APPROVED_DOCUMENT = 20        # утверждённый документ
SIGNED_CONTRACT = 30          # подписанный договор
USER_CONFIRMED = 40           # подтверждено пользователем
EXTERNAL_INTEGRATION = 50     # внешняя интеграция (CRM/ERP/склад)
AI_EXTRACTION = 60            # извлечено AI из документа (без подтверждения)
AI_INFERENCE = 70             # выведено AI (инференс)

SOURCE_PRIORITY: dict[str, dict] = {
    "APPROVED_SPECIFICATION": {"rank": APPROVED_SYSTEM_RECORD, "label": "Утверждённая спецификация (система)"},
    "APPROVED_BASELINE": {"rank": APPROVED_SYSTEM_RECORD, "label": "Утверждённый базовый план (система)"},
    # MASTER SPEC S1 (группа A, ТЗ 5.2 нового промпта): полный реестр источников —
    # приоритет зависит от типа утверждения, не «договор всегда важнее всего».
    "APPROVED_QUOTE_VERSION": {"rank": APPROVED_SYSTEM_RECORD, "label": "Утверждённая версия КП (система)"},
    "PROJECT_BASELINE": {"rank": APPROVED_SYSTEM_RECORD, "label": "Утверждённый базовый план"},
    "APPROVED_DOCUMENT": {"rank": APPROVED_DOCUMENT, "label": "Утверждённый документ"},
    "PURCHASE_ORDER": {"rank": APPROVED_DOCUMENT, "label": "Заказ поставщику (заголовок)"},
    "PURCHASE_ORDER_ITEMS": {"rank": APPROVED_DOCUMENT, "label": "Σ позиций заказа (первичные данные)"},
    "DELIVERY_ACTUAL": {"rank": APPROVED_DOCUMENT, "label": "Фактическая приёмка поставки"},
    "ACT_APPROVED": {"rank": APPROVED_DOCUMENT, "label": "Утверждённый акт"},
    "AS_BUILT_APPROVED": {"rank": APPROVED_DOCUMENT, "label": "Утверждённый as-built"},
    "CONTRACT": {"rank": SIGNED_CONTRACT, "label": "Подписанный договор"},
    "CLARIFICATION_ANSWER": {"rank": USER_CONFIRMED, "label": "Ответ клиента (уточнение)"},
    "USER_CONFIRMED": {"rank": USER_CONFIRMED, "label": "Подтверждено пользователем"},
    "EXTERNAL_INTEGRATION": {"rank": EXTERNAL_INTEGRATION, "label": "Внешняя интеграция (CRM/ERP)"},
    "AI_EXTRACTION": {"rank": AI_EXTRACTION, "label": "AI-извлечение из документа"},
    "AI_INFERENCE": {"rank": AI_INFERENCE, "label": "AI-инференс"},
}

# Статусы разрешения конфликта: только UNRESOLVED/RESOLVED_BY_USER — система
# никогда не помечает конфликт «разрешённым» автоматически.
CONFLICT_UNRESOLVED = "UNRESOLVED"
CONFLICT_RESOLVED_BY_USER = "RESOLVED_BY_USER"

# W14 Block F (R-09-106, ТЗ 9.114): обобщённые виды источников (провенанс
# ACTOR_TYPES/SOURCE_TYPES: USER/IMPORT/INTEGRATION/AI) → базовые ранги.
# Используются, когда факт несёт обобщённый вид источника, а не ключ реестра.
SOURCE_KIND_RANKS: dict[str, int] = {
    "MANUAL": USER_CONFIRMED,        # введено/подтверждено человеком
    "IMPORT": EXTERNAL_INTEGRATION,  # массовый импорт файлов
    "INTEGRATION": EXTERNAL_INTEGRATION,  # коннектор CRM/ERP/склада
    "AI": AI_EXTRACTION,             # AI-извлечение/инференс без подтверждения
}

# Ключ org-settings, в котором организация переопределяет ранги источников:
# settings["source_priority"] = {"overrides": {"AI_EXTRACTION": 35, ...}}
# Валидация — app/services/source_priority_service.py (ранг 1..99, ключ из
# SOURCE_PRIORITY ∪ SOURCE_KIND_RANKS); без переопределения — константы выше.
ORG_SETTINGS_KEY = "source_priority"


def rank_for(source_type: str, org_settings: dict | None = None) -> int:
    """Ранг источника с учётом org-переопределений (R-09-106).

    Приоритет конфигурации: organization.settings[source_priority][overrides]
    → SOURCE_PRIORITY (реестр кода). Неизвестный источник — самый низкий
    авторитет (AI_INFERENCE), как и раньше (TruthFact.rank)."""
    if org_settings:
        overrides = ((org_settings.get(ORG_SETTINGS_KEY) or {}).get("overrides")) or {}
        if source_type in overrides:
            try:
                return int(overrides[source_type])
            except (TypeError, ValueError):
                pass
    return SOURCE_PRIORITY.get(source_type, {}).get("rank", AI_INFERENCE)


def conflict_id(entity: str, field_name: str, source_a: dict, source_b: dict) -> str:
    """Стабильный идентификатор конфликта — детерминированный хеш сторон (P1-3 финализация).

    Устойчив, пока неизменны участники и их значения: один и тот же конфликт даёт
    один и тот же id при любом числе пересчётов (GET /truth — чистое чтение).
    Изменение любого участника/значения (новая версия спецификации, правка
    договора) порождает НОВЫЙ conflict_id: прежнее решение пользователя к нему
    не применяется, а история решений сохраняется (append-only).
    """
    raw = "|".join([
        entity, field_name,
        str(source_a.get("source_type") or ""), str(source_a.get("source_ref") or ""),
        f"{float(source_a.get('value') or 0):.2f}",
        str(source_b.get("source_type") or ""), str(source_b.get("source_ref") or ""),
        f"{float(source_b.get('value') or 0):.2f}",
    ])
    return "TC-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


@dataclass
class TruthFact:
    """Факт из источника: значение + полный след источника (ТЗ 9.110)."""
    source_type: str                 # ключ SOURCE_PRIORITY
    source_ref: str                  # человекочитаемая ссылка (номер договора, «Спецификация v2»…)
    value: float
    recorded_at: datetime | None = None
    status: str = "ACTIVE"           # статус источника (SIGNED/ACTIVE/APPROVED…)
    evidence: dict = field(default_factory=dict)  # document/version/page/fragment и т.п.
    # W14 Block F (R-09-106): org-переопределение ранга (ставится при сборке
    # фактов из organization.settings); None = константа реестра.
    rank_override: int | None = None

    @property
    def effective_rank(self) -> int:
        if self.rank_override is not None:
            return int(self.rank_override)
        return SOURCE_PRIORITY.get(self.source_type, {}).get("rank", AI_INFERENCE)

    # Совместимость: rank теперь эффективный ранг (override > реестр).
    @property
    def rank(self) -> int:
        return self.effective_rank

    @property
    def label(self) -> str:
        return SOURCE_PRIORITY.get(self.source_type, {}).get("label", self.source_type)

    def to_dict(self) -> dict:
        return {
            "source_type": self.source_type, "label": self.label, "source_ref": self.source_ref,
            "value": self.value, "rank": self.rank, "recorded_at": self.recorded_at.isoformat()
            if self.recorded_at else None,
            "status": self.status, "evidence": self.evidence,
        }


def _as_datetime(value) -> datetime:
    """date/datetime → datetime (для сравнения recorded_at; None → min)."""
    if value is None:
        return datetime.min
    if isinstance(value, datetime):
        return value
    return datetime(value.year, value.month, value.day)


def resolve_facts(facts: list[TruthFact], *, epsilon: float = 1e-9,
                  org_settings: dict | None = None) -> dict:
    """Разрешить набор фактов: RESOLVED / CONFLICT (детерминированно, без AI).

    W14 Block F (R-09-106): org_settings включает org-переопределения рангов
    (organization.settings[source_priority][overrides]) — переопределение
    применяется к фактам БЕЗ явного rank_override (явный override сильнее).

    Возвращает:
      {"status": "NO_DATA" | "RESOLVED" | "CONFLICT",
       "value": float | None,          — авторитетное значение (по рангу; при CONFLICT тоже задаётся)
       "authoritative": dict | None,   — след авторитетного источника
       "conflict": dict | None}        — при CONFLICT: source_a/source_b/priority/
                                         resolution_status/impact/action_required
    """
    if not facts:
        return {"status": "NO_DATA", "value": None, "authoritative": None, "conflict": None}

    if org_settings:
        for f in facts:
            if f.rank_override is None:
                f.rank_override = rank_for(f.source_type, org_settings)

    top_rank = min(f.rank for f in facts)
    # Авторитетный источник: наивысший ранг; при равном ранге — более поздняя запись.
    authoritative = max((f for f in facts if f.rank == top_rank), key=lambda f: _as_datetime(f.recorded_at))
    distinct = {round(f.value, 6) for f in facts}
    value = authoritative.value

    if len(distinct) <= 1 or all(abs(f.value - value) <= epsilon for f in facts):
        return {"status": "RESOLVED", "value": value,
                "authoritative": authoritative.to_dict(), "conflict": None}

    # Источник-противоположность: ближайший по рангу после авторитетного, с максимальным расхождением.
    others = [f for f in facts if abs(f.value - value) > epsilon]
    counterpart = max(others, key=lambda f: (-f.rank, _as_datetime(f.recorded_at)))
    delta = abs(value - counterpart.value)

    conflict = {
        "source_a": authoritative.to_dict(),
        "source_b": counterpart.to_dict(),
        "priority": f"{authoritative.label} (ранг {authoritative.rank}) > "
                    f"{counterpart.label} (ранг {counterpart.rank})",
        "resolution_status": CONFLICT_UNRESOLVED,
        "impact": f"Расхождение {delta:g} между {authoritative.label} "
                  f"({authoritative.source_ref}) и {counterpart.label} "
                  f"({counterpart.source_ref}); влияет на объём, закупку и финансы проекта.",
        "action_required": "Требуется явное решение пользователя: привести договор и "
                           "спецификацию к согласованному виду (изменение договора, новая версия "
                           "спецификации илиCR). Система и AI конфликт автоматически не разрешают.",
    }
    return {"status": "CONFLICT", "value": value,
            "authoritative": authoritative.to_dict(), "conflict": conflict}
