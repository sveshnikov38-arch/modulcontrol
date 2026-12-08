"""Закупочные правила КП поставщика (roadmap C-5 / REQ-061, REQ-062 [в части], REQ-009).

Первоисточники — дорожная карта C-5 «Закупочные правила, эскалации замен и
сравнение поставщиков» (критерий 1) и ТЗ 05 §9.5:
- «истёкшее КП поставщика → запрос нового КП»;
- «price > historical average + threshold → warning».

БЕЗОПАСНЫЙ ДЕФОЛТ (прецедент W2-2/GAP-001, план Wave 2 §Г.6): правила НЕАКТИВНЫ,
пока организация явным образом не включила их. До настройки:
- никакого придуманного порога ценовой аномалии (отсутствие настройки ≠ нулевой
  порог; порог — значение владельца, per-org);
- существующий закупочный процесс не меняется и НЕ БЛОКИРУЕТСЯ (опасная зона
  C-5: контракт place-order FROZEN — правила только Issue/уведомление);
- API/интерфейс не утверждают активность правил (config_state=NOT_CONFIGURED).

Конфигурация — ТОЛЬКО настройка организации (Organization.settings["procurement_rules"],
тот же механизм, что rfq_qualification/Margin Guard; параллельной подсистемы
конфигурации не создаётся). Обновление — существующий PATCH /admin/orgs с правом
admin.settings; валидация централизована здесь.

Контракт конфигурации (строгий, без выдуманных бизнес-диапазонов):
    {
      "enabled": true,                  # обязательное ЯВНОЕ включение
      "price_anomaly_percent": 20.0     # опционально; число > 0; порог превышения
    }                                   # исторической средней цены, %
- НЕ dict / пустой dict                     → NOT_CONFIGURED (неактивно);
- dict без enabled=true                     → DISABLED (неактивно, различимо);
- enabled=true + структурные нарушения      → INVALID (неактивно; отрицательный/
  нечисловой порог — структурная ошибка, не бизнес-значение);
- корректный dict                           → VALID; правило «истёкшее КП» активно
  сразу, правило «ценовая аномалия» — только при установленном пороге (частичная
  конфигурация активирует только независимые правила — прецедент W2-2).

История цен (критерий 2): supplier_price_history (ТЗ 9.26, 12.30 — append-only).
Единственная точка записи из процесса — ПРИНЯТИЕ КП поставщика (PATCH статуса
→ ACCEPTED, resources.py after_write → record_quote_price_history): фиксируются
цены позиций с привязанным оборудованием, source=SUPPLIER_QUOTE, ссылка на КП
(идемпотентность: КП попадает в историю не более одного раза). Средняя по
(supplier, equipment, currency) — базлайн ценовой аномалии; при отсутствии
истории аномалия НЕ вычисляется (нет базлайна — нет выдуманного сравнения).

Соответствие действий ТЗ и исполнителей Rules Engine:
- «запрос нового КП»             → CREATE_ISSUE(EXPIRED_SUPPLIER_QUOTE) + уведомление
                                   закупке (авто-создание нового запроса КП —
                                   автодействие, не выполняется);
- «price > avg + threshold»      → SEND_NOTIFICATION (WARNING, дедуп 24ч) —
                                   warning по ТЗ; блокировки нет.
Правила — ДАННЫЕ Rules Engine (is_system, business_rules — единый источник,
P1-8), порог аномалии зашивается в условие правила при засеивании per-org.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.equipment import SupplierPriceHistory
from app.models.procurement import SupplierQuote, SupplierQuoteItem
from app.models.system import BusinessRule

logger = logging.getLogger("modulcontrol.procurement_rules")

# --- Ключ настройки организации (Organization.settings) ---
SETTING_KEY = "procurement_rules"

# --- Состояния конфигурации (различимы в логике и API; контракт W2-2) ---
STATE_NOT_CONFIGURED = "NOT_CONFIGURED"
STATE_DISABLED = "DISABLED"
STATE_INVALID = "INVALID"
STATE_VALID = "VALID"

# Статусы КП, в которых оно ещё «живое» (истечение срока актуально);
# ACCEPTED/REJECTED/EXPIRED — решённые состояния, повторно не срабатывают.
ACTIVE_SQ_STATUSES = ("REQUESTED", "RECEIVED", "COMPARING")

# Коды находок (не меняют статусы КП; видны в API/аудите/уведомлениях)
FINDING_EXPIRED = "EXPIRED_SUPPLIER_QUOTE"       # «истёкшее КП → запрос нового КП»
FINDING_PRICE_ANOMALY = "SUPPLIER_QUOTE_PRICE_ANOMALY"

# Правила (is_system) в business_rules; имена — ключ дедупа засеивания (P1.6)
RULE_EXPIRED_ID = "sys-sq-expired-quote"
RULE_PRICE_ANOMALY_ID = "sys-sq-price-anomaly"
# W15-A1 (R-10-034, ТЗ 10.34): «IF net_need > 0 THEN create_purchase_request» —
# правило PROJECT-сущности; активация — отдельный флаг конфигурации (безопасный
# дефолт W2-2: авто-создание заявок на закупку — тяжёлое бизнес-действие, оно
# НЕ включается отсутствием настройки).
RULE_NET_NEED_ID = "sys-proc-net-need"
RULE_NET_NEED_NAME = "Закупочные правила: непокрытая потребность проекта — заявка на закупку (10.34)"

RULE_EXPIRED_NAME = "Закупочные правила: истёкшее КП поставщика — запрос нового КП (C-5)"
RULE_PRICE_ANOMALY_NAME = "Закупочные правила: ценовая аномалия КП поставщика (C-5)"

# Получатель находок — существующая роль закупщика (bootstrap); прецедент W2-2
# (роль COMMERCIAL для RFQ). include_owner не используется: у КП нет владельца.
NOTIFY_ROLE = "PROCUREMENT_MANAGER"


def resolve_config(raw: Any) -> dict:
    """Разрешить конфигурацию закупочных правил из настройки организации.

    Чистая функция: без значений по умолчанию, без скрытой активации.
    """
    base = {
        "state": STATE_NOT_CONFIGURED, "valid": False, "configured_raw": None,
        "enabled": False, "price_anomaly_percent": None,
        "expired_rule_active": False, "price_anomaly_rule_active": False,
        # W15-A1 (R-10-034): правило net_need → заявка на закупку; активируется
        # ЯВНЫМ флагом (безопасный дефолт: нет настройки — нет авто-заявок)
        "net_need_rule_active": False,
        "problems": None,
    }
    if raw is None:
        return base
    if not isinstance(raw, dict) or not raw:
        return {**base, "configured_raw": raw if isinstance(raw, (str, int, float, list)) else None}
    base["configured_raw"] = raw
    enabled = raw.get("enabled")
    if enabled is not True:
        # ЯВНО выключено (никакой магии «настроено — значит включено»)
        return {**base, "state": STATE_DISABLED}
    problems: list[str] = []

    threshold = raw.get("price_anomaly_percent")
    if threshold is not None:
        if isinstance(threshold, bool) or not isinstance(threshold, (int, float)):
            problems.append("price_anomaly_percent: должно быть числом (проценты)")
        elif not (threshold > 0):
            # неположительный порог структурно бессмыслен (0% = «любое отклонение»,
            # отрицательный — не порог) — не бизнес-значение, а ошибка конфигурации
            problems.append("price_anomaly_percent: значение должно быть > 0")

    # W15-A1 (R-10-034): опциональный флаг активации net_need-правила — только bool
    net_need_flag = raw.get("net_need_rule_active")
    if net_need_flag is not None and not isinstance(net_need_flag, bool):
        problems.append("net_need_rule_active: должно быть boolean")

    if problems:
        return {**base, "state": STATE_INVALID, "problems": problems}

    anomaly_active = threshold is not None
    return {**base, "state": STATE_VALID, "valid": True, "enabled": True,
            "price_anomaly_percent": float(threshold) if threshold is not None else None,
            "expired_rule_active": True,           # правило 1 не требует значений владельца
            "price_anomaly_rule_active": anomaly_active,
            "net_need_rule_active": net_need_flag is True}


async def load_config(session: AsyncSession, organization_id: str) -> dict:
    """Конфигурация закупочных правил организации (Organization.settings[SETTING_KEY])."""
    from app.models.tenancy import Organization

    org = (await session.execute(select(Organization).where(
        Organization.id == organization_id))).scalars().first()
    return resolve_config((org.settings or {}).get(SETTING_KEY) if org else None)


async def compute_quote_rule_facts(session: AsyncSession, organization_id: str,
                                   quote: SupplierQuote) -> dict:
    """Факты закупочных правил КП для Rules Engine (плоские, ТЗ 10.83-10.84).

    Факты ДАННЫХ честные независимо от конфигурации (expired_quote,
    price_anomaly_percent); активация — отдельный факт procurement_rules_active,
    входящий в условие каждого правила (двойная защита: sync_rules + условие).
    Аномалия при отсутствии истории НЕ вычисляется (None) — нет базлайна,
    нет выдуманного сравнения.
    """
    cfg = await load_config(session, organization_id)
    today = datetime.now(timezone.utc).date()
    valid_until = quote.valid_until
    expired_quote = bool(
        valid_until is not None
        and valid_until < today
        and (quote.status or "") in ACTIVE_SQ_STATUSES)
    days_expired = (today - valid_until).days if expired_quote else None

    anomaly = await _max_price_anomaly(session, organization_id, quote)
    return {
        "procurement_rules_active": cfg["state"] == STATE_VALID,
        "procurement_rules_config_state": cfg["state"],
        "expired_quote": expired_quote,
        "days_expired": days_expired,
        "price_anomaly_percent": anomaly["percent"] if anomaly else None,
        "price_anomaly_equipment_id": anomaly["equipment_id"] if anomaly else None,
        "price_anomaly_item": anomaly["item"] if anomaly else None,
        "price_anomaly_unit_price": anomaly["unit_price"] if anomaly else None,
        "price_anomaly_avg_price": anomaly["avg_price"] if anomaly else None,
        "price_anomaly_history_points": anomaly["points"] if anomaly else None,
    }


async def _max_price_anomaly(session: AsyncSession, organization_id: str,
                             quote: SupplierQuote) -> dict | None:
    """Максимальное превышение ценой позиции исторической средней (в %).

    Средняя — по supplier_price_history (org, поставщик, оборудование, валюта).
    Истории нет → None для этой позиции; ни одной аномалии → None (UNKNOWN).
    """
    items = (await session.execute(select(SupplierQuoteItem).where(
        SupplierQuoteItem.supplier_quote_id == quote.id,
        SupplierQuoteItem.equipment_id.is_not(None)))).scalars().all()
    best: dict | None = None
    for item in items:
        currency = (item.currency or quote.currency or "RUB").strip()
        row = (await session.execute(
            select(func.avg(SupplierPriceHistory.price), func.count(SupplierPriceHistory.id)).where(
                SupplierPriceHistory.organization_id == organization_id,
                SupplierPriceHistory.supplier_id == quote.supplier_id,
                SupplierPriceHistory.equipment_id == item.equipment_id,
                SupplierPriceHistory.currency == currency))).first()
        avg_price, points = (row[0], row[1]) if row else (None, 0)
        if avg_price is None or not points or item.unit_price is None:
            continue
        avg = float(avg_price)
        if avg <= 0:
            continue
        percent = round((float(item.unit_price) - avg) / avg * 100.0, 1)
        if best is None or percent > best["percent"]:
            best = {"percent": percent, "equipment_id": item.equipment_id,
                    "item": item.description, "unit_price": float(item.unit_price),
                    "avg_price": round(avg, 2), "points": int(points), "currency": currency}
    return best


def procurement_rules(price_anomaly_percent: float | None = None,
                      net_need_rule_active: bool = False) -> list[dict]:
    """Определения системных правил закупок (ДАННЫЕ Rules Engine; C-5 критерий 1, ТЗ 10.34).

    Условия — над фактами compute_quote_rule_facts / compute_project_net_need_facts;
    активация конфигурации входит в условие каждого правила. Порог аномалии
    зашивается в условие (per-org значение владельца; None → правило аномалии
    не определяется вовсе). Действия — исполнители Rule Engine; уведомления
    с dedup_hours=24 (повторные события/контрольный прогон не штормят).
    """
    rules = [
        {
            "id": RULE_EXPIRED_ID,
            "name": RULE_EXPIRED_NAME,
            "entity_type": "SUPPLIER_QUOTE", "is_system": True, "status": "ACTIVE",
            "condition": {"all": [
                {"field": "supplier_quote.procurement_rules_active", "operator": "eq", "value": True},
                {"field": "supplier_quote.expired_quote", "operator": "eq", "value": True},
            ]},
            # ТЗ 05 §9.5 «expired supplier quote → запрос нового КП»: отслеживаемый
            # Issue (дедуп issue_service по rule+entity) + уведомление закупке.
            # Автосоздание нового запроса КП НЕ выполняется (автодействие).
            "action": {"type": "CREATE_ISSUE", "params": {
                "type": FINDING_EXPIRED, "severity": "MEDIUM",
                "title": "Истёкшее КП поставщика — запросите новое КП",
                "description": "Срок действия КП истёк; для продолжения закупки запросите "
                               "у поставщика новое КП (автоматический запрос не выполняется).",
            }, "then": {"type": "SEND_NOTIFICATION", "params": {
                "notification_type": "SUPPLIER_QUOTE_EXPIRED", "severity": "WARNING",
                "role": NOTIFY_ROLE, "dedup_hours": 24,
                "title": "Закупки: истёкшее КП поставщика — запросите новое КП",
            }}},
        },
    ]
    if price_anomaly_percent is not None:
        rules.append({
            "id": RULE_PRICE_ANOMALY_ID,
            "name": RULE_PRICE_ANOMALY_NAME,
            "entity_type": "SUPPLIER_QUOTE", "is_system": True, "status": "ACTIVE",
            "condition": {"all": [
                {"field": "supplier_quote.procurement_rules_active", "operator": "eq", "value": True},
                {"field": "supplier_quote.price_anomaly_percent", "operator": "exists"},
                {"field": "supplier_quote.price_anomaly_percent", "operator": "gt",
                 "value": price_anomaly_percent},
            ]},
            # ТЗ 05 §9.5 «price > historical average + threshold → warning»:
            # предупреждение закупке (дедуп 24ч); НЕ блокирует place-order
            # (опасная зона C-5: контракт place-order FROZEN).
            "action": {"type": "SEND_NOTIFICATION", "params": {
                "notification_type": "SUPPLIER_QUOTE_PRICE_ANOMALY", "severity": "WARNING",
                "role": NOTIFY_ROLE, "dedup_hours": 24,
                "title": "Закупки: ценовая аномалия КП поставщика",
                "message": f"Цена позиции КП превышает историческую среднюю поставщика "
                           f"более чем на {price_anomaly_percent:g}% (порог организации).",
            }},
        })
    # W15-A1 (R-10-034, ТЗ 10.34): «IF net_need > 0 THEN create_purchase_request».
    # Действие CREATE_PURCHASE_REQUEST проходит СУЩЕСТВУЮЩИЙ контур заявок
    # (generic-CRUD PR: DRAFT, автономер PR-, позиции из build_demand_coverage,
    # quantity = net_need; цена/поставщик не выдумываются), дедуп открытого PR
    # по (rule, source) — см. rule_engine._action_create_purchase_request.
    if net_need_rule_active:
        rules.append({
            "id": RULE_NET_NEED_ID,
            "name": RULE_NET_NEED_NAME,
            "entity_type": "PROJECT", "is_system": True, "status": "ACTIVE",
            "condition": {"all": [
                {"field": "project.net_need_rule_active", "operator": "eq", "value": True},
                {"field": "project.demand_net_need_max", "operator": "gt", "value": 0},
            ]},
            "action": {"type": "CREATE_PURCHASE_REQUEST", "params": {
                "priority": "NORMAL",
                "title": "Заявка на закупку: непокрытая потребность проекта (10.34)",
            }},
        })
    return rules


async def sync_rules(session: AsyncSession, organization_id: str,
                     config: dict | None = None) -> list[str]:
    """Синхронизировать системные правила закупок организации с конфигурацией.

    Единый источник правил — business_rules (контракт P1-8); засеивание — паттерн
    builtin-правил (per-org id, дедуп по имени). VALID → активные по конфигурации
    правила ACTIVE (условие аномалии обновляется при смене порога — расхождение
    только по значению); правила, не активируемые конфигурацией (например
    аномалия без порога), и все правила при NOT_CONFIGURED/DISABLED/INVALID
    переводятся в INACTIVE — интерфейс не показывает активные правила, которых
    нет. Идемпотентно: запись только при фактическом расхождении.
    """
    cfg = config if config is not None else await load_config(session, organization_id)
    # Полное множество определений правил (с порогом и без; net_need вкл/выкл) —
    # чтобы деактивация затрагивала ВСЕ правила закупок, а не только активируемые
    # текущей конфигурацией (иначе «аномалия» без порога оставалась ACTIVE — скрытая
    # активность после смены конфигурации).
    all_defs: dict[str, dict] = {}
    for tpl in (*procurement_rules(None), *procurement_rules(1.0),
                *procurement_rules(None, True), *procurement_rules(1.0, True)):
        all_defs.setdefault(tpl["name"], tpl)
    wanted = {r["name"]: r for r in procurement_rules(
        cfg.get("price_anomaly_percent"),
        bool(cfg.get("net_need_rule_active")))}
    rows = (await session.execute(select(BusinessRule).where(
        BusinessRule.organization_id == organization_id,
        BusinessRule.name.in_(set(all_defs))))).scalars().all()
    by_name = {r.name: r for r in rows}
    touched: list[str] = []

    if cfg["state"] == STATE_VALID:
        for name, tpl in wanted.items():
            rule = by_name.get(name)
            if rule is None:
                session.add(BusinessRule(
                    id=f"{tpl['id']}-{organization_id[:8]}", organization_id=organization_id,
                    name=name,
                    description="Системное правило закупок (roadmap C-5; активация "
                                "управляется настройкой procurement_rules)",
                    # W15-A1 (R-10-034): entity_type — из шаблона (net_need-правило —
                    # PROJECT); раньше тип был зашит SUPPLIER_QUOTE для всех правил
                    rule_type="GUARD", scope="ORGANIZATION", entity_type=tpl["entity_type"],
                    condition=tpl["condition"], action=tpl["action"], priority=0,
                    status="ACTIVE", is_system=True))
                touched.append(tpl["id"])
            else:
                # порог аномалии живёт в УСЛОВИИ правила — при смене конфигурации
                # обновляем условие из шаблона (идемпотентно, по расхождению)
                if (rule.condition or None) != (tpl["condition"] or None):
                    rule.condition = tpl["condition"]
                    touched.append(f"{tpl['id']}:condition")
                if rule.status != "ACTIVE":
                    rule.status = "ACTIVE"
                    touched.append(f"{tpl['id']}:ACTIVE")
    # определённые, но не активируемые конфигурацией (и ВСЕ — при неактивной
    # конфигурации NOT_CONFIGURED/DISABLED/INVALID) правила: INACTIVE (честное
    # состояние, без скрытой активности)
    for name, rule in by_name.items():
        should_be_active = cfg["state"] == STATE_VALID and name in wanted
        if not should_be_active and rule.status != "INACTIVE":
            rule.status = "INACTIVE"
            touched.append(f"{all_defs[name]['id']}:INACTIVE")
    if touched:
        await session.flush()
        logger.info("procurement_rules_synced", extra={"props": {
            "organization_id": organization_id, "state": cfg["state"], "rules": touched}})
    return touched


async def compute_project_net_need_facts(session: AsyncSession, organization_id: str,
                                         project, rows: list[dict] | None = None) -> dict:
    """Факты непокрытой потребности проекта для Rules Engine (W15-A1, R-10-034).

    Факты ДАННЫХ честные независимо от конфигурации (build_demand_coverage —
    тот же слой, что Demand Coverage UI/RECALCULATE); флаг активации — отдельный
    факт net_need_rule_active, входящий в условие правила (двойная защита:
    sync_rules + условие). Плоские значения (ТЗ 10.83-10.84).

    W15-A2 (R-10-051): rows можно передать готовым (один build_demand_coverage на
    прогон фактов — нетто-потребность и критичные поставки считают одни строки);
    None — строки собираются здесь (прежнее поведение всех существующих вызовов).
    """
    from app.services.demand_service import build_demand_coverage

    cfg = await load_config(session, organization_id)
    if rows is None:
        rows = await build_demand_coverage(session, project_id=project.id,
                                           organization_id=organization_id)
    net_rows = [r for r in rows if float(r.get("net_need") or 0) > 0]
    values = [float(r.get("net_need") or 0) for r in net_rows]
    return {
        "procurement_rules_active": cfg["state"] == STATE_VALID,
        "net_need_rule_active": bool(cfg.get("net_need_rule_active")),
        "procurement_rules_config_state": cfg["state"],
        "demand_net_need_max": max(values) if values else 0.0,
        "demand_net_need_total": round(sum(values), 3),
        "demand_net_need_positions": len(net_rows),
    }


async def record_quote_price_history(session: AsyncSession, quote: SupplierQuote) -> list[str]:
    """Зафиксировать цены ПРИНЯТОГО КП в истории цен (C-5 критерий 2).

    Вызывается после записи КП со статусом ACCEPTED (resources.py after_write,
    до коммита — атомарно с переходом). Append-only (ТЗ 9.26, 12.30):
    - фиксируются ТОЛЬКО позиции с привязанным оборудованием;
    - идемпотентность по ссылке на КП: принятое КП попадает в историю
      не более одного раза (повторный PATCH ACCEPTED → 0 новых строк).
    Возвращает список id добавленных строк (пустой — уже зафиксировано/нечего).
    """
    if (quote.status or "") != "ACCEPTED":
        return []
    existing = (await session.execute(select(SupplierPriceHistory.id).where(
        SupplierPriceHistory.supplier_quote_id == quote.id).limit(1))).scalars().first()
    if existing is not None:
        return []
    items = (await session.execute(select(SupplierQuoteItem).where(
        SupplierQuoteItem.supplier_quote_id == quote.id,
        SupplierQuoteItem.equipment_id.is_not(None)))).scalars().all()
    added: list[str] = []
    from app.core.db import utcnow

    now = utcnow()
    for item in items:
        row = SupplierPriceHistory(
            organization_id=quote.organization_id,
            supplier_id=quote.supplier_id,
            equipment_id=item.equipment_id,
            supplier_quote_id=quote.id,
            price=float(item.unit_price or 0),
            currency=(item.currency or quote.currency or "RUB"),
            recorded_at=now,
            source="SUPPLIER_QUOTE",
        )
        session.add(row)
        await session.flush()
        added.append(row.id)
    if added:
        logger.info("supplier_price_history_recorded", extra={"props": {
            "supplier_quote_id": quote.id, "rows": len(added)}})
    return added
