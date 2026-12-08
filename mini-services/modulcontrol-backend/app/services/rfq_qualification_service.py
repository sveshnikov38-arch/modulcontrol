"""Qualification RFQ — три детерминированных правила ТЗ 10.22 (GAP-001 / REQ-195).

Первисточник — ТЗ §10.22 «RFQ Qualification Rules»:

    IF deadline < minimum_preparation_time THEN CREATE_WARNING
    IF required_equipment_count = 0    THEN CREATE_ISSUE(INCOMPLETE_RFQ)
    IF client_blacklist = true         THEN BLOCK_RFQ

и §10.20-10.21 (машина NEW→…→QUOTATION; «данных достаточно → QUOTATION»).

БЕЗОПАСНЫЙ ДЕФОЛТ (решение плана Wave 2, W2-1 §Г.6): правила НЕАКТИВНЫ, пока
квалификация не настроена организацией явным образом. До настройки:
- никакого придуманного значения min_prep (отсутствие ≠ нулевой порог);
- никакого подразумеваемого blacklist (отсутствие ≠ пустой список с семантикой
  «никто не заблокирован» — состояния различимы);
- существующий процесс RFQ не блокируется и не меняется;
- API/интерфейс не утверждают, что квалификация активна (config_state=NOT_CONFIGURED).

Конфигурация — ТОЛЬКО настройка организации (Organization.settings["rfq_qualification"],
тот же механизм, что quote_readiness_policy/Margin Guard; параллельной подсистемы
конфигурации не создаётся). Обновление — существующий PATCH /admin/orgs с правом
admin.settings; валидация централизована здесь.

Контракт конфигурации (строгий, без выдуманных бизнес-диапазонов):
    {
      "enabled": true,                        # обязательное ЯВНОЕ включение
      "min_prep_days": 3,                     # опционально; число ≥ 0 (дни)
      "blacklist_clients": ["<client.id>"…],  # опционально; список id клиентов org
      "mode": "WARN" | "BLOCK"                # опционально; по умолчанию WARN
    }
- НЕ dict / пустой dict                          → NOT_CONFIGURED (неактивно);
- dict без enabled=true                          → DISABLED (неактивно, различимо);
- enabled=true + структурные нарушения           → INVALID (неактивно + valid:false;
  отрицательный min_prep_days — структурно бессмыслен, не бизнес-порог);
- корректный dict                                → VALID; режим без mode = WARN.
Активация BLOCK-режима (реальные блокировки переходов) — отдельное решение
владельца (план W2-1 §Г.6); механизм реализован, производственная конфигурация
в W2-2 не менялась.

Соответствие действий ТЗ и исполнителей Rules Engine:
- CREATE_WARNING            → действие правила SEND_NOTIFICATION (severity WARNING)
                              c дедупликацией 24ч (params.dedup_hours);
- CREATE_ISSUE(INCOMPLETE)  → CREATE_ISSUE (issue_service, дедуп по fingerprint);
- BLOCK_RFQ                 → CRITICAL-уведомление правилом + ВОРОТА переходов
                              (gate_transition, 409 BUSINESS_RULE_BLOCKED) в режиме
                              BLOCK; WARN-режим фиксирует находку, но не блокирует.
Правила — ДАННЫЕ Rules Engine (условия над фактами, действия исполнителей),
засеиваются в business_rules организации лениво (тот же паттерн builtin-правил
P1.5/P1.6: per-org id, дедуп по имени, единый источник — business_rules).

Интерпретация required_equipment_count (зафиксирована отчётом W2-2): число
требований RFQ со связанным оборудованием (requirements.matched_equipment_id —
единственная существующая связь «требование↔оборудование», шаг Match Equipment
ТЗ 10.21). 0 = RFQ без привязанных позиций оборудования.

BLOCK_RFQ закрывает продвижение RFQ по процессу, но НЕ терминальные выходы
(LOST/ARCHIVED): заблокированный RFQ остаётся закрываемым (запирание записи
в неотменяемом состоянии не требуется ни ТЗ, ни backlog).
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain import workflows
from app.models.commercial import Client, Requirement, Rfq
from app.models.system import BusinessRule

logger = logging.getLogger("modulcontrol.rfq_qualification")

# --- Ключ настройки организации (Organization.settings) ---
SETTING_KEY = "rfq_qualification"

# --- Состояния конфигурации (различимы в логике и API) ---
STATE_NOT_CONFIGURED = "NOT_CONFIGURED"
STATE_DISABLED = "DISABLED"
STATE_INVALID = "INVALID"
STATE_VALID = "VALID"

MODE_WARN = "WARN"
MODE_BLOCK = "BLOCK"
MODES = (MODE_WARN, MODE_BLOCK)

# Коды находок (не меняют статусы RFQ; коды видны в API/аудите/уведомлениях)
FINDING_DEADLINE = "DEADLINE_BELOW_MIN_PREP"   # ТЗ 10.22: deadline < minimum_preparation_time
FINDING_INCOMPLETE = "INCOMPLETE_RFQ"          # ТЗ 10.22: CREATE_ISSUE(INCOMPLETE_RFQ)
FINDING_BLACKLIST = "CLIENT_BLACKLISTED"       # ТЗ 10.22: BLOCK_RFQ

# Правила (is_system) в business_rules; имена — ключ дедупа засеивания (P1.6)
RULE_DEADLINE_ID = "sys-rfq-deadline-prep"
RULE_INCOMPLETE_ID = "sys-rfq-incomplete-equipment"
RULE_BLACKLIST_ID = "sys-rfq-client-blacklist"

# Выходы, которые ворота BLOCK_RFQ не закрывают (заблокированный RFQ закрываем).
# D-1 (W2-5): WON добавлен к терминальным выходам — ТЗ 10.20 завершает процесс
# WON/LOST, 10.92 фиксирует «После победы: RFQ WON»; запирание выигранной сделки
# в незакрываемом состоянии не требуется ТЗ (семантика W2-2: терминальные выходы
# не закрываются). Продвижение по процессу (IN_PROGRESS/QUOTATION/NEGOTIATION)
# по-прежнему блокируется.
BLOCK_RFQ_ALLOWED_TARGETS = ("LOST", "ARCHIVED", "WON")


def resolve_config(raw: Any) -> dict:
    """Разрешить конфигурацию квалификации из значения настройки организации.

    Чистая функция: без значений по умолчанию, без скрытой активации.
    Возвращает нормализованное описание состояния; effective-поля заполнены
    только в состоянии VALID.
    """
    base = {
        "state": STATE_NOT_CONFIGURED, "valid": False, "configured_raw": None,
        "enabled": False, "mode": None, "min_prep_days": None,
        "blacklist_clients": None,
        "deadline_rule_active": False, "equipment_rule_active": False,
        "blacklist_rule_active": False,
    }
    if raw is None:
        return base
    if not isinstance(raw, dict) or not raw:
        # не-dict/пустой — организация не настраивала квалификацию осмысленно:
        # неактивно, состояние различимо (INVALID-like без enabled невозможно
        # отделить от «сохранён мусор» — фиксируем как NOT_CONFIGURED с raw)
        return {**base, "configured_raw": raw if isinstance(raw, (str, int, float, list)) else None}
    base["configured_raw"] = raw
    enabled = raw.get("enabled")
    if enabled is not True:
        # enabled отсутствует/False — ЯВНО выключено (никакой магии «настроено — значит включено»)
        return {**base, "state": STATE_DISABLED}
    # enabled=true: проверяем структуру присутствующих полей
    problems: list[str] = []

    mode = raw.get("mode")
    if mode is not None and mode not in MODES:
        problems.append(f"mode: неизвестное значение {mode!r} (допустимо WARN|BLOCK)")

    min_prep = raw.get("min_prep_days")
    if min_prep is not None:
        if isinstance(min_prep, bool) or not isinstance(min_prep, (int, float)):
            problems.append("min_prep_days: должно быть числом (дни)")
        elif not (min_prep >= 0):
            # отрицательное время подготовки структурно бессмысленно — это не
            # бизнес-порог, а ошибка конфигурации; включать правило по нему нельзя
            problems.append("min_prep_days: отрицательное значение недопустимо")

    blacklist = raw.get("blacklist_clients")
    if blacklist is not None:
        if not isinstance(blacklist, list) or any(not isinstance(x, str) or not x.strip() for x in blacklist):
            problems.append("blacklist_clients: должен быть непустым списком строк (id клиентов)")
        else:
            blacklist = [x.strip() for x in blacklist]

    if problems:
        return {**base, "state": STATE_INVALID, "problems": problems,
                "mode": mode if mode in MODES else None}
    # VALID: правила активны по своим условиям активации
    deadline_active = min_prep is not None
    blacklist_active = bool(blacklist)
    return {**base, "state": STATE_VALID, "valid": True, "enabled": True,
            "mode": mode or MODE_WARN,  # режим по умолчанию — WARN (без блокировок)
            "min_prep_days": float(min_prep) if min_prep is not None else None,
            "blacklist_clients": blacklist or [],
            "deadline_rule_active": deadline_active,
            "equipment_rule_active": True,       # правило 2 не требует значений владельца
            "blacklist_rule_active": blacklist_active}


async def load_config(session: AsyncSession, organization_id: str) -> dict:
    """Конфигурация квалификации организации (Organization.settings[SETTING_KEY])."""
    from app.models.tenancy import Organization

    org = (await session.execute(select(Organization).where(
        Organization.id == organization_id))).scalars().first()
    return resolve_config((org.settings or {}).get(SETTING_KEY) if org else None)


def _deadline_date(v: Any) -> date | None:
    if v is None:
        return None
    return v.date() if isinstance(v, datetime) else v


async def compute_facts(session: AsyncSession, organization_id: str, rfq: Rfq,
                        config: dict | None = None) -> dict:
    """Факты квалификации RFQ для Rules Engine и ворот переходов.

    Все факты детерминированы данными org+RFQ и конфигурацией; при неактивной
    квалификации «находочные» факты равны False — условия правил never-match
    (никаких блокировок/предупреждений из-за отсутствия настройки).
    """
    cfg = config if config is not None else await load_config(session, organization_id)
    today = datetime.now(timezone.utc).date()
    deadline = _deadline_date(rfq.deadline)
    days_to_deadline = (deadline - today).days if deadline is not None else None

    required_equipment_count = int((await session.execute(
        select(func.count(Requirement.id)).where(
            Requirement.rfq_id == rfq.id,
            Requirement.matched_equipment_id.is_not(None)))).scalar() or 0)

    active = cfg["state"] == STATE_VALID
    client_blacklisted = bool(
        active and cfg["blacklist_rule_active"] and rfq.client_id
        and rfq.client_id in (cfg["blacklist_clients"] or []))
    deadline_below = bool(
        active and cfg["deadline_rule_active"] and days_to_deadline is not None
        and days_to_deadline < cfg["min_prep_days"])
    return {
        "qualification_config_state": cfg["state"],
        "qualification_active": active,
        "qualification_mode": cfg["mode"] if active else None,
        "min_prep_days": cfg["min_prep_days"] if active else None,
        "required_equipment_count": required_equipment_count,
        "client_blacklisted": client_blacklisted,
        "deadline_below_min_prep": deadline_below,
        "deadline_days_to_deadline": days_to_deadline,
    }


def qualification_rules() -> list[dict]:
    """Определения трёх системных правил квалификации (ДАННЫЕ Rules Engine).

    Условия — над фактами compute_facts (активация зашита в факты: при
    неактивной квалификации факты-находки False). Действия — исполнители
    Rule Engine; SEND_NOTIFICATION квалификации несёт dedup_hours=24
    (повторные события/прогоны не штормят уведомлениями).
    """
    return [
        {
            "id": RULE_DEADLINE_ID,
            "name": "Qualification RFQ: дедлайн раньше минимального времени подготовки (ТЗ 10.22)",
            "entity_type": "RFQ", "is_system": True, "status": "ACTIVE",
            "condition": {"all": [
                {"field": "rfq.qualification_active", "operator": "eq", "value": True},
                {"field": "rfq.deadline_below_min_prep", "operator": "eq", "value": True},
            ]},
            # ТЗ 10.22 CREATE_WARNING → предупреждение владельцу RFQ и ответственным
            # за коммерцию (уведомление о СВОЕМ RFQ — include_owner)
            "action": {"type": "SEND_NOTIFICATION", "params": {
                "notification_type": "RFQ_QUALIFICATION", "severity": "WARNING",
                "role": "COMMERCIAL", "include_owner": True, "dedup_hours": 24,
                "title": "Qualification RFQ: дедлайн раньше минимального времени подготовки",
            }},
        },
        {
            "id": RULE_INCOMPLETE_ID,
            "name": "Qualification RFQ: нет привязанного оборудования — INCOMPLETE_RFQ (ТЗ 10.22)",
            "entity_type": "RFQ", "is_system": True, "status": "ACTIVE",
            "condition": {"all": [
                {"field": "rfq.qualification_active", "operator": "eq", "value": True},
                {"field": "rfq.required_equipment_count", "operator": "eq", "value": 0},
            ]},
            # ТЗ 10.22 CREATE_ISSUE(INCOMPLETE_RFQ); дедуп issues — issue_service
            "action": {"type": "CREATE_ISSUE", "params": {
                "type": "INCOMPLETE_RFQ", "severity": "HIGH",
                "title": "Qualification RFQ: требуемое оборудование не определено (INCOMPLETE_RFQ)",
            }},
        },
        {
            "id": RULE_BLACKLIST_ID,
            "name": "Qualification RFQ: клиент в чёрном списке — BLOCK_RFQ (ТЗ 10.22)",
            "entity_type": "RFQ", "is_system": True, "status": "ACTIVE",
            "condition": {"all": [
                {"field": "rfq.qualification_active", "operator": "eq", "value": True},
                {"field": "rfq.client_blacklisted", "operator": "eq", "value": True},
            ]},
            # ТЗ 10.22 BLOCK_RFQ: уведомление владельцу RFQ + коммерции + ворота
            # переходов (gate_transition, режим BLOCK). BLOCK_ACTION задним числом
            # невозможен (см. rule_engine._action_block) — фиксация блокировки
            # живёт в воротах и аудите переходов.
            "action": {"type": "SEND_NOTIFICATION", "params": {
                "notification_type": "RFQ_QUALIFICATION_BLOCK", "severity": "CRITICAL",
                "role": "COMMERCIAL", "include_owner": True, "dedup_hours": 24,
                "title": "Qualification RFQ: клиент в чёрном списке (BLOCK_RFQ)",
            }},
        },
    ]


async def sync_rules(session: AsyncSession, organization_id: str,
                     config: dict | None = None) -> list[str]:
    """Синхронизировать системные правила квалификации организации с её конфигурацией.

    Единый источник правил — business_rules (контракт P1-8); засеивание — паттерн
    builtin-правил (per-org id, дедуп по имени). Конфигурация VALID → правила
    ACTIVE; иначе (NOT_CONFIGURED/DISABLED/INVALID) существующие правила переводятся
    в INACTIVE — интерфейс не показывает активную квалификацию, которой нет.
    Идемпотентно: запись только при фактическом расхождении.
    """
    cfg = config if config is not None else await load_config(session, organization_id)
    wanted = {r["name"]: r for r in qualification_rules()}
    rows = (await session.execute(select(BusinessRule).where(
        BusinessRule.organization_id == organization_id,
        BusinessRule.name.in_(set(wanted))))).scalars().all()
    by_name = {r.name: r for r in rows}
    touched: list[str] = []
    if cfg["state"] == STATE_VALID:
        for name, tpl in wanted.items():
            rule = by_name.get(name)
            if rule is None:
                session.add(BusinessRule(
                    id=f"{tpl['id']}-{organization_id[:8]}", organization_id=organization_id,
                    name=name,
                    description="Системное правило Qualification RFQ (GAP-001/ТЗ 10.22; "
                                "активация управляется настройкой rfq_qualification)",
                    rule_type="GUARD", scope="ORGANIZATION", entity_type="RFQ",
                    condition=tpl["condition"], action=tpl["action"], priority=0,
                    status="ACTIVE", is_system=True))
                touched.append(tpl["id"])
            elif rule.status != "ACTIVE":
                # возврат конфигурации в VALID реактивирует ранее деактивированные
                # правила (синхронизация обеих сторон; факты дополнительно защищают
                # от срабатывания при неактивной квалификации)
                rule.status = "ACTIVE"
                touched.append(f"{tpl['id']}:ACTIVE")
        if touched:
            await session.flush()
            logger.info("rfq_qualification_rules_synced", extra={"props": {
                "organization_id": organization_id, "rules": touched}})
    else:
        for name, rule in by_name.items():
            if rule.status != "INACTIVE":
                rule.status = "INACTIVE"
                touched.append(f"{wanted[name]['id']}:INACTIVE")
        if touched:
            await session.flush()
            logger.info("rfq_qualification_rules_deactivated", extra={"props": {
                "organization_id": organization_id, "rules": touched}})
    return touched


def _finding(code: str, explain: list[str]) -> dict:
    return {"code": code, "explain": explain}


async def evaluate_rfq(session: AsyncSession, organization_id: str, rfq: Rfq) -> dict:
    """Полная оценка квалификации RFQ (read-only, БЕЗ исполнения действий).

    Используется GET /rfqs/{id}/qualification и воротами; прогон правил с
    записью RuleExecution/действиями выполняет Rule Engine по событиям/расписанию.
    """
    from app.domain.rules import run_rule

    cfg = await load_config(session, organization_id)
    facts = await compute_facts(session, organization_id, rfq, cfg)
    findings: list[dict] = []
    if facts["qualification_active"]:
        for rule in qualification_rules():
            outcome = run_rule({**rule, "explain": []}, {"rfq": facts})
            if outcome.matched:
                code = {RULE_DEADLINE_ID: FINDING_DEADLINE,
                        RULE_INCOMPLETE_ID: FINDING_INCOMPLETE,
                        RULE_BLACKLIST_ID: FINDING_BLACKLIST}[rule["id"]]
                findings.append(_finding(code, outcome.explain))
    would_block = bool(facts["qualification_active"] and cfg["mode"] == MODE_BLOCK
                       and _block_codes(facts, None))
    return {
        "rfq_id": rfq.id, "number": rfq.number, "status": rfq.status,
        "config": {k: cfg[k] for k in ("state", "valid", "mode", "min_prep_days",
                                       "blacklist_clients", "deadline_rule_active",
                                       "equipment_rule_active", "blacklist_rule_active")},
        "active": facts["qualification_active"],
        "mode": facts["qualification_mode"],
        "findings": findings,
        "would_block": would_block,
        "facts": {k: v for k, v in facts.items() if k != "qualification_config_state"},
        "rules_note": "правила исполняются Rule Engine по событиям/расписанию; "
                      "эндпоинт — детерминированная оценка текущего состояния",
    }


def _block_codes(facts: dict, to_status: str | None) -> list[str]:
    """Коды блокирующих находок для перехода to_status (режим BLOCK).

    - CLIENT_BLACKLISTED закрывает продвижение RFQ по процессу, кроме
      терминальных выходов LOST/ARCHIVED (см. докстринг модуля);
    - INCOMPLETE_RFQ закрывает переход в QUOTATION (backlog: «RFQ без требуемого
      оборудования не уходит в QUOTATION»);
    - DEADLINE_BELOW_MIN_PREP по ТЗ 10.22 — CREATE_WARNING, не блокер.
    """
    codes: list[str] = []
    if facts.get("client_blacklisted") and (to_status is None or to_status not in BLOCK_RFQ_ALLOWED_TARGETS):
        codes.append(FINDING_BLACKLIST)
    if (to_status == "QUOTATION" and facts.get("required_equipment_count") == 0
            and facts.get("qualification_active")):
        codes.append(FINDING_INCOMPLETE)
    return codes


async def gate_transition(session: AsyncSession, organization_id: str, rfq: Rfq,
                          to_status: str) -> dict:
    """Ворота квалификации при переходе статуса RFQ (ТЗ 10.22 BLOCK_RFQ).

    НЕАКТИВНАЯ квалификация (NOT_CONFIGURED/DISABLED/INVALID) → переход разрешён
    без изменений поведения (безопасный дефолт; никаких блокировок из-за
    отсутствия настройки). Реальные блокировки — ТОЛЬКО в режиме BLOCK (активация
    BLOCK — решение владельца) и ТОЛЬКО по подтверждённым правилам:
    клиент в blacklist → BLOCK_RFQ; required_equipment_count = 0 и цель
    QUOTATION → INCOMPLETE_RFQ. WARN-режим — находки без блокировок.

    Вызывается из ЕДИНЫХ точек смены статуса RFQ: POST /rfqs/{id}/transition
    и lifecycle_service.enforce_patch_status (generic PATCH) — обхода нет.
    Возвращает диагностику; блокировку выполняет вызывающая сторона
    (BusinessRuleBlocked 409 BUSINESS_RULE_BLOCKED).
    """
    if not workflows.can_transition("RFQ", rfq.status, to_status):
        return {"gate": "qualification", "blocked": False, "checked": False,
                "reason": "переход не разрешён статус-машиной — проверяется workflow"}
    cfg = await load_config(session, organization_id)
    if cfg["state"] != STATE_VALID:
        return {"gate": "qualification", "blocked": False, "checked": True,
                "config_state": cfg["state"],
                "note": "квалификация не настроена — правила неактивны (безопасный дефолт)"}
    facts = await compute_facts(session, organization_id, rfq, cfg)
    blocking = _block_codes(facts, to_status) if cfg["mode"] == MODE_BLOCK else []
    return {"gate": "qualification", "blocked": bool(blocking), "checked": True,
            "mode": cfg["mode"], "config_state": cfg["state"],
            "codes": blocking, "findings": _facts_findings(facts, blocking),
            "to_status": to_status}


def _facts_findings(facts: dict, blocking: list[str]) -> list[dict]:
    out: list[dict] = []
    if facts.get("deadline_below_min_prep"):
        out.append(_finding(FINDING_DEADLINE, ["deadline раньше минимального времени подготовки"]))
    if facts.get("required_equipment_count") == 0:
        out.append(_finding(FINDING_INCOMPLETE, ["нет требований с привязанным оборудованием"]))
    if facts.get("client_blacklisted"):
        out.append(_finding(FINDING_BLACKLIST,
                            ["клиент в чёрном списке организации"]
                            + (["блокирует переход (режим BLOCK)"] if FINDING_BLACKLIST in blocking else [])))
    return out
