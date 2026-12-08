#!/usr/bin/env python3
"""D-5 (roadmap): ЭТАЛОННЫЙ ДЕМОНСТРАЦИОННЫЙ НАБОР MODULCONTROL — D-1…D-4.

Консолидирует четыре доказанные цепочки Wave 2 в воспроизводимый набор
в отдельной демо-организации на ИЗОЛИРОВАННОМ контуре (run_isolated.py /
standalone isolated_backend). Никаких параллельных упрощённых бизнес-путей:
каждая связь создаётся проектными сервисами и валидными переходами машин.

Состав набора (детерминированный, контрольные числа — константы ниже):

  Организация:  D5-REF Демо-контур MODULCONTROL (demo-d5@modulcontrol.ru)

  ЦЕПОЧКА 1 (полоса MANAGER) — D-1…D-4 на собственном сквозном проекте:
  D-1 (коммерция):  Lead → RFQ → КП (маржа 20,00% → полоса MANAGER)
                    → согласование → APPROVED → SENT → WON → RFQ WON
                    → договор SIGNED (1 000 000) → проект ACTIVE
  D-2 (снабжение):  спецификация (10×60 000 + 20×5 000 = 700 000, APPROVED)
                    → потребность REQUIRED/GAP → заявка (spec-связи)
                    → согласование → place-order (PO 700 000 + COMMITTED)
                    → CONFIRMED → поставка 1 (6 из 10 — НЕДОПОСТАВКА 4)
                    → Shortage OPEN → приёмка PARTIALLY_ACCEPTED → ACTUAL 460 000
                    → событийный авто-recalc (DEMAND_RECALC воркером)
                    → поставка 2 (4 из 4 — полный приём) → ACCEPTED → ACTUAL 700 000
                    → пересчёт: физическое покрытие → Shortage AUTO_CLOSED
                    → PO RECEIVED
  D-4 (конфликт):   PROJECT TRUTH: CONTRACT 1 000 000 (ранг 30) vs
                    APPROVED_SPECIFICATION 700 000 (ранг 10) — дельта 300 000
                    → снимок v1 UNRESOLVED → решение уполномоченного
                    (RESOLVED_BY_USER) → СНАПШОТ РЕЗОЛЮЦИИ v2 → аудит old→new
                    → канон НЕ изменён (решение владельца В8 не подтверждено)
  D-3 (сдача):      монтаж (ворота P1-6) → верификация (замена → Issue) →
                    WP COMPLETED → as-built MISSING → CHANGED → MATCHED →
                    APPROVED → акт 800 000 DRAFT→SUBMITTED→APPROVED → Revenue
                    РОВНО ОДНА → premature closure 409 → документы → COMPLETED
                    → канон: recognized 800 000 / ACTUAL 700 000 / COMMITTED 700 000

  ЦЕПОЧКА 2 (полоса DIRECTOR) — независимая D-1…D-4 на СВОЁМ сквозном проекте
  (собственные сущности, суммы и полоса согласования; те же сервисы и машины):
  D-1:  Lead → RFQ → КП 5 × (180 000 + 15%) = 1 035 000, маржа 13,04% →
        полоса DIRECTOR → согласование → APPROVED → SENT → WON → RFQ WON →
        договор SIGNED (1 035 000) → проект ACTIVE
  D-2:  спецификация (6×95 000 + 8×12 500 = 670 000, APPROVED) → потребность →
        заявка (spec-связи) → place-order (PO 670 000 + COMMITTED) → CONFIRMED →
        поставка 1 (генератор 4 из 6 — НЕДОПОСТАВКА 2) → Shortage OPEN →
        PARTIALLY_ACCEPTED, ACTUAL 480 000 → авто-recalc → поставка 2 (2 из 2) →
        ACCEPTED, ACTUAL 190 000 → Shortage CLOSED → PO RECEIVED
  D-4:  CONTRACT 1 035 000 (ранг 30) vs APPROVED_SPECIFICATION 670 000 (ранг 10),
        дельта 365 000 → снимок v1 UNRESOLVED → решение → СНАПШОТ РЕЗОЛЮЦИИ v2 →
        аудит → канон НЕ изменён (В8)
  D-3:  монтаж → верификация → WP COMPLETED → as-built → акт 950 000 →
        Revenue РОВНО ОДНА → закрытие → COMPLETED (канон recognized 950 000 /
        ACTUAL 670 000 / COMMITTED 670 000)

  D-10 (финансовый конфликт — НЕИЗМЕНЁННОЕ контрольное состояние):
                    отдельная фикстура: PO Σ позиций 763 340 (2×300 000 +
                    1×163 340), заголовок 753 340 (легаси-расхождение, прямая
                    запись в изолированную БД — валидация API расхождение
                    новыми данными не позволяет: PATCH total → 422)
                    → PARTIALLY_RECEIVED (частичная поставка 1 из 2)
                    → PO_TOTAL_MISMATCH активен, знак header − items = −10 000
                    → обязательство по Σ позиций 763 340 (POSITIONS),
                    производная Cost(COMMITTED) = po.total 753 340 — отдельная
                    запись, ACTUAL 300 000 не смешивается.
                    Кейс НЕ исправляется и НЕ резолвится: демонстрация объясняет
                    расхождение, а не скрывает его. Канонический override
                    (RESOLVED_BY_USER меняет канон) НЕ реализован — решение
                    владельца В8 не подтверждено (защитный контракт проверяется).

  Изоляция org B:  вторая организация D5-REF Контур B (изоляция) — негативные
                   проверки межорганизационной изоляции (404 без записей),
                   счётчики org A до/после, позитив-контроль своих операций.

Идемпотентность и восстановление:
  - имена сущностей детерминированы (маркер владения "D5-REF "), числа — константы;
  - повторный create на существующем наборе: полный → skip БЕЗ единой записи
    (skip учитывается в реестре проверок как SKIP, а не PASS; доказательство
    отсутствия записей — счётчики БД до/после), частичный → отказ с подсказкой;
  - очистка демо-набора НЕ реализуется широкими DELETE (события/аудит не имеют
    DELETE): восстановление = СВЕЖАЯ изолированная БД (run_isolated создаёт её
    автоматически; standalone — каждый --create поднимает новый контур);
  - dry-run печатает план и контрольные числа без записи (создание организации
    не выполняется).

Учёт проверок (W2-10B):
  единый реестр LEDGER считает фактически выполненные проверки (executed),
  PASS/FAIL/SKIP и информационные сообщения; итог прогона — машинный
  summary.json + первичный лог в tests/artifacts/demo_d5_logs/; exit code
  процесса = 1 при наличии FAIL. Предзаданные знаменатели не используются.

Команды:
    # полный прогон на свежей изолированной БД (рекомендуется):
    /home/z/.venv/bin/python3 tests/run_isolated.py tests/demo_reference_d5.py
    # режимы:
    python3 tests/demo_reference_d5.py --dry-run          # план без записи
    python3 tests/demo_reference_d5.py --create           # создание (идемпотентно)
    python3 tests/demo_reference_d5.py --verify           # контрольные проверки
    python3 tests/demo_reference_d5.py --idempotence      # повтор-проверка дублей
    python3 tests/demo_reference_d5.py --serve            # создать и держать контур
    # работа с ЖИВУЩИМ изолированным контуром (--serve в другом терминале):
    MC_SMOKE_BASE=http://127.0.0.1:<port>/api/v1 MC_DB_PATH=<isolated.db> \
        python3 tests/demo_reference_d5.py --verify

Запрещено по границам безопасности: живой backend :3010, рабочая БД,
постоянная SMOKE-организация — не используются ни чтением, ни записью.
Канонические данные рабочей БД (PO-2025-0192) — ТОЛЬКО чтение (mode=ro).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR / "tests" / "smoke"))
sys.path.insert(0, str(BACKEND_DIR))

MC_BASE = os.environ.get("MC_SMOKE_BASE", "")
MC_DB = os.environ.get("MC_DB_PATH", "")

# ==================================================================== КОНСТАНТЫ
# Демонстрационные реквизиты (детерминированные; НЕ секреты — изолированный контур)
DEMO_EMAIL = "demo-d5@modulcontrol.ru"
DEMO_PASSWORD = "d5-ref-demo-2026"
DEMO_ORG = "D5-REF Демо-контур MODULCONTROL"
DEMO_ORGB_EMAIL = "demo-d5-orgb@modulcontrol.ru"
DEMO_ORGB_PASSWORD = "d5-ref-orgb-2026"
DEMO_ORGB_ORG = "D5-REF Контур B (изоляция)"
DEMO_SALES_USERNAME = "d5ref.sales"
DEMO_SALES_PASSWORD = "d5-ref-sales-2026"
MARK = "D5-REF "  # маркер владения набором

# --- контрольные числа D-1 (коммерческая цепочка, ЦЕПОЧКА 1) ---
D1_QTY = 4
D1_COST_PRICE = 200_000.0
D1_MARKUP = 25.0            # % → цена 250 000
D1_UNIT_PRICE = 250_000.0
D1_QUOTE_TOTAL = 1_000_000.0      # 4 × 250 000
D1_QUOTE_COST = 800_000.0         # 4 × 200 000
D1_MARGIN_PERCENT = 20.0          # (1 000 000 − 800 000) / 1 000 000
D1_MARGIN_BAND = "MANAGER"        # полоса при дефолтах 25/18/10

# --- контрольные числа D-2 (снабжение, ЦЕПОЧКА 1) ---
D2_SHIELD_QTY = 10
D2_SHIELD_PRICE = 60_000.0
D2_CABLE_QTY = 20
D2_CABLE_PRICE = 5_000.0
D2_SPEC_TOTAL = 700_000.0         # 10×60 000 + 20×5 000
D2_PO_TOTAL = 700_000.0
D2_D1_SHIELD = 6                  # поставка 1: 6 из 10 (недопоставка 4)
D2_D1_CABLE = 20                  # поставка 1: 20 из 20
D2_D1_ACTUAL = 460_000.0          # 6×60 000 + 20×5 000
D2_SHORTAGE_QTY = 4.0
D2_D2_SHIELD = 4                  # поставка 2: 4 из 4 (полный приём)
D2_D2_ACTUAL = 240_000.0          # 4×60 000
D2_ACTUAL_TOTAL = 700_000.0

# --- контрольные числа D-4 (конфликт Project Truth, ЦЕПОЧКА 1) ---
D4_CONTRACT_VALUE = D1_QUOTE_TOTAL          # 1 000 000 (ранг 30)
D4_SPEC_VALUE = D2_SPEC_TOTAL               # 700 000 (ранг 10)
D4_DELTA = 300_000.0

# --- контрольные числа D-3 (сдача, ЦЕПОЧКА 1) ---
D3_ACT_AMOUNT = 800_000.0
D3_REVENUE = 800_000.0
D3_MARGIN_ACTUAL = 100_000.0                # 800 000 − 700 000

# --- контрольные числа D-10 (финансовый конфликт, неизменённое состояние) ---
D10_ITEM_A_QTY = 2
D10_ITEM_A_PRICE = 300_000.0
D10_ITEM_B_QTY = 1
D10_ITEM_B_PRICE = 163_340.0
D10_ITEMS_TOTAL = 763_340.0                 # Σ позиций = обязательство (POSITIONS)
D10_HEADER_TOTAL = 753_340.0                # легаси-заголовок (прямая запись)
D10_DIFFERENCE = -10_000.0                  # header − items
D10_DELIVERED_A = 1                         # частичная поставка 1 из 2
D10_ACTUAL = 300_000.0

# Профиль ЦЕПОЧКИ 1 — исторические контрольные числа W2-10 (без изменений)
CHAIN_A: dict = {
    "key": "A", "label": "Цепочка 1 (полоса MANAGER)",
    "lead_name": f"{MARK}Обращение: ПАО «Завод ЖБИ»",
    "client_name": f"{MARK}ПАО «Завод ЖБИ»",
    "rfq_title": f"{MARK}Запрос модульного щита 5000 кВ·А",
    "quote_title": f"{MARK}КП: модульный щит 5000 кВ·А",
    "position_desc": f"{MARK}Модульный щит 5000 кВ·А",
    "project_name": f"{MARK}Проект: модульный щит «Завод ЖБИ»",
    "project_marker": "модульный щит",
    "qty": D1_QTY, "cost_price": D1_COST_PRICE, "markup": D1_MARKUP,
    "quote_total": D1_QUOTE_TOTAL, "quote_cost": D1_QUOTE_COST,
    "margin_percent": D1_MARGIN_PERCENT, "margin_band": D1_MARGIN_BAND,
    "eq1_name": f"{MARK}Щит модульный ШМ-5000", "eq1_unit": "шт",
    "eq1_qty": D2_SHIELD_QTY, "eq1_price": D2_SHIELD_PRICE,
    "eq2_name": f"{MARK}Кабель силовой КГ 3×2,5", "eq2_unit": "м",
    "eq2_qty": D2_CABLE_QTY, "eq2_price": D2_CABLE_PRICE,
    "spec_name": f"{MARK}Спецификация поставки", "spec_total": D2_SPEC_TOTAL,
    "supplier_name": f"{MARK}ООО «ЭлектроПоставка»",
    "po_total": D2_PO_TOTAL,
    "d1_qty1": D2_D1_SHIELD, "d1_actual": D2_D1_ACTUAL,
    "d2_qty": D2_D2_SHIELD, "d2_actual": D2_D2_ACTUAL,
    "actual_total": D2_ACTUAL_TOTAL,
    "contract_value": D4_CONTRACT_VALUE, "spec_value": D4_SPEC_VALUE,
    "delta": D4_DELTA,
    "wp_name": f"{MARK}Монтаж щита ШМ-5000",
    "inst1_serial": f"{MARK}ШМ5000-СН-001", "inst2_serial": f"{MARK}КГ3x2,5-СН-001",
    "inst_over_serial": f"{MARK}ШМ5000-СН-ПРЕВЫШЕНИЕ",
    "model1": "ШМ-5000", "model2": "КГ 3×2,5",
    "asbuilt_wrong_qty": 12,
    "act_amount": D3_ACT_AMOUNT, "revenue": D3_REVENUE,
    "margin_actual": D3_MARGIN_ACTUAL,
    "ref1": " накладная №D5-1", "ref2": " накладная №D5-2",
    "resolve_reason": f"Договор подписан на {D1_QUOTE_TOTAL:,.0f} ₽; спецификация "
                      "подлежит корректировке по change request (эталонное демо D-4)",
}

# Профиль ЦЕПОЧКИ 2 — независимая цепочка: собственные сущности, суммы и
# полоса DIRECTOR (маржа 13,04% ∈ [10;18)); те же сервисы и машины статусов.
_D1B_QTY = 5
_D1B_COST = 180_000.0
_D1B_MARKUP = 15.0                       # % → цена 207 000
_D1B_UNIT = 207_000.0
_D1B_TOTAL = 1_035_000.0                 # 5 × 207 000
_D1B_COST_TOTAL = 900_000.0              # 5 × 180 000
_D1B_MARGIN = round((_D1B_TOTAL - _D1B_COST_TOTAL) / _D1B_TOTAL * 100, 2)  # 13,04
_D1B_BAND = "DIRECTOR"
_D2B_EQ1_QTY = 6
_D2B_EQ1_PRICE = 95_000.0
_D2B_EQ2_QTY = 8
_D2B_EQ2_PRICE = 12_500.0
_D2B_SPEC_TOTAL = 670_000.0              # 6×95 000 + 8×12 500
_D2B_D1_QTY1 = 4                         # поставка 1: 4 из 6 (недопоставка 2)
_D2B_D1_ACTUAL = 480_000.0               # 4×95 000 + 8×12 500
_D2B_D2_QTY = 2                          # поставка 2: 2 из 2
_D2B_D2_ACTUAL = 190_000.0               # 2×95 000
CHAIN_B: dict = {
    "key": "B", "label": "Цепочка 2 (полоса DIRECTOR)",
    "lead_name": f"{MARK}Обращение: АО «Механический завод»",
    "client_name": f"{MARK}АО «Механический завод»",
    "rfq_title": f"{MARK}Запрос дизель-генератора 100 кВт",
    "quote_title": f"{MARK}КП: дизель-генератор 100 кВт",
    "position_desc": f"{MARK}Дизель-генератор ДГ-100",
    "project_name": f"{MARK}Проект: дизель-генератор «Механический завод»",
    "project_marker": "дизель-генератор",
    "qty": _D1B_QTY, "cost_price": _D1B_COST, "markup": _D1B_MARKUP,
    "quote_total": _D1B_TOTAL, "quote_cost": _D1B_COST_TOTAL,
    "margin_percent": _D1B_MARGIN, "margin_band": _D1B_BAND,
    "eq1_name": f"{MARK}Дизель-генератор ДГ-100", "eq1_unit": "шт",
    "eq1_qty": _D2B_EQ1_QTY, "eq1_price": _D2B_EQ1_PRICE,
    "eq2_name": f"{MARK}Щит АВР-2", "eq2_unit": "шт",
    "eq2_qty": _D2B_EQ2_QTY, "eq2_price": _D2B_EQ2_PRICE,
    "spec_name": f"{MARK}Спецификация энергоснабжения", "spec_total": _D2B_SPEC_TOTAL,
    "supplier_name": f"{MARK}ООО «ГенСтройМаш»",
    "po_total": _D2B_SPEC_TOTAL,
    "d1_qty1": _D2B_D1_QTY1, "d1_actual": _D2B_D1_ACTUAL,
    "d2_qty": _D2B_D2_QTY, "d2_actual": _D2B_D2_ACTUAL,
    "actual_total": _D2B_SPEC_TOTAL,
    "contract_value": _D1B_TOTAL, "spec_value": _D2B_SPEC_TOTAL,
    "delta": _D1B_TOTAL - _D2B_SPEC_TOTAL,          # 365 000
    "wp_name": f"{MARK}Монтаж генератора ДГ-100",
    "inst1_serial": f"{MARK}ДГ100-СН-001", "inst2_serial": f"{MARK}АВР2-СН-001",
    "inst_over_serial": f"{MARK}ДГ100-СН-ПРЕВЫШЕНИЕ",
    "model1": "ДГ-100", "model2": "АВР-2",
    "asbuilt_wrong_qty": _D2B_EQ1_QTY + 2,
    "act_amount": 950_000.0, "revenue": 950_000.0,
    "margin_actual": 280_000.0,                      # 950 000 − 670 000
    "ref1": " накладная №D5-B1", "ref2": " накладная №D5-B2",
    "resolve_reason": f"Договор подписан на {_D1B_TOTAL:,.0f} ₽; спецификация "
                      "подлежит корректировке по change request "
                      "(эталонное демо D-4, цепочка 2)",
}

# Таблицы точного подсчёта состава набора (в демо-организации; users — глобальная
# без organization_id, подсчитывается отдельно по email)
COUNTED_TABLES = (
    "leads", "clients", "rfqs", "quotes", "contracts", "projects",
    "specifications", "procurement_requests", "purchase_orders", "deliveries",
    "work_packages", "installed_equipment", "as_built_documents", "acts",
    "costs", "revenues", "shortages", "issues",
    "project_truth_snapshots", "project_truth_conflict_resolutions",
)

# Ожидаемый состав набора: 2 полные цепочки (каждая D-1…D-4 на своём проекте)
# + отдельная фикстура D-10. Пояснения:
#   projects 3       = 2 сквозных проекта цепочек + проект фикстуры D-10;
#   deliveries 5     = 2+2 поставки цепочек (частичная + дозакрытие) + 1 у D-10;
#   shortages 3      = недопоставка каждой цепочки (CLOSED после дозакрытия) +
#                      OPEN-недопоставка D-10 (1 из 2 — часть кейса);
#   issues 5         = 2 UNAUTHORIZED_SUBSTITUTION (демонстрация верификации,
#                      по одной на цепочку) + 3 Issue аудита недопоставок
#                      (цепочка 1, цепочка 2, D-10);
#   snapshots 4      = v1 UNRESOLVED + v2 RESOLVED_BY_USER на каждую цепочку;
#   resolutions 2    = по одному решению на цепочку;
#   revenues 2       = ровно одна APPROVED-выручка на каждую цепочку;
#   installed 4      = 2 позиции монтажа на цепочку;
#   costs подсчитываются отдельно: COMMITTED 3 (по одному на PO), ACTUAL 7
#                      (строки приёмки: 3+3 у цепочек, 1 у D-10).
EXPECTED_SET: dict[str, int] = {
    "leads": 2, "clients": 2, "rfqs": 2, "quotes": 2, "contracts": 2,
    "projects": 3, "specifications": 2, "procurement_requests": 3,
    "purchase_orders": 3, "deliveries": 5, "work_packages": 2,
    "installed_equipment": 4, "as_built_documents": 2, "acts": 2,
    "revenues": 2, "shortages": 3, "issues": 5,
    "project_truth_snapshots": 4,
    "project_truth_conflict_resolutions": 2,
}

# Ожидаемый состав затрат (отдельно от EXPECTED_SET: зависят от строк приёмки)
EXPECTED_COSTS = {"COMMITTED": 3, "ACTUAL": 7}

Api = None  # type: ignore[assignment] — инициализируется в main() из smoke_common

failures: list[str] = []
trace: list[dict] = []

# ==================================================================== РЕЕСТР
# Единый механизм учёта проверок (W2-10B): фактически выполненные проверки,
# PASS/FAIL/SKIP, информационные сообщения, попытки повторного создания.
# Предзаданные знаменатели (типа «120/120») не используются: знаменатель —
# только фактический счётчик executed.
LEDGER: dict[str, int] = {"executed": 0, "pass": 0, "fail": 0, "skip": 0,
                          "info": 0, "recreate_attempts": 0}


def ledger_reset() -> None:
    LEDGER.update({"executed": 0, "pass": 0, "fail": 0, "skip": 0,
                   "info": 0, "recreate_attempts": 0})


def check(name: str, passed: bool, detail: str = "") -> bool:
    LEDGER["executed"] += 1
    if passed:
        LEDGER["pass"] += 1
    else:
        LEDGER["fail"] += 1
        failures.append(f"{name} :: {detail}")
    mark = "PASS" if passed else "FAIL"
    print(f"    [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    return passed


def skip(name: str, reason: str = "") -> None:
    """Пропущенная проверка/действие: фиксируется явно как SKIP, а не PASS."""
    LEDGER["skip"] += 1
    print(f"    [SKIP] {name}" + (f" — {reason}" if reason else ""))


def info(msg: str) -> None:
    LEDGER["info"] += 1
    print(f"    [INFO] {msg}")


def build_summary(mode: str, exit_code: int) -> dict:
    """Машинный итог прогона: фактические счётчики, а не заданный знаменатель."""
    return {
        "tool": "demo_reference_d5",
        "mode": mode,
        "contour": MC_BASE,
        "db": MC_DB,
        "started_utc": getattr(build_summary, "_started", ""),
        "finished_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "checks": {k: LEDGER[k] for k in ("executed", "pass", "fail", "skip",
                                          "info")},
        "recreate_attempts": LEDGER["recreate_attempts"],
        "failures": list(failures),
        "exit_code": exit_code,
    }


def note_trace(step: str, entity: str, entity_id: str, **extra) -> None:
    trace.append({"step": step, "entity": entity, "entity_id": entity_id,
                  "at": dt.datetime.now().isoformat(), **extra})


# ================================================================== БД-утилиты

def db_rows(db_path: str, sql: str, params: tuple = ()) -> list:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


def db_count(db_path: str, sql: str, params: tuple = ()) -> int:
    rows = db_rows(db_path, sql, params)
    return int(rows[0][0]) if rows else 0


def db_exec(db_path: str, sql: str, args: tuple = ()) -> None:
    """Прямая запись в ИЗОЛИРОВАННУЮ БД — ТОЛЬКО симуляция легаси-данных
    фикстуры D-10 (заголовок заказа вне валидации API). Рабочая/постоянная БД
    этим путём не трогается никогда; канонический PO-2025-0192 — только ro."""
    con = sqlite3.connect(db_path)
    try:
        con.execute(sql, args)
        con.commit()
    finally:
        con.close()


def org_counts(db_path: str, org_id: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for t in COUNTED_TABLES:
        out[t] = db_count(db_path, f"SELECT COUNT(*) FROM {t} WHERE organization_id=?",
                          (org_id,))
    return out


def org_service_counts(db_path: str, org_id: str) -> dict[str, int]:
    """Счётчики побочных эффектов: аудит, события, уведомления организации."""
    return {
        "audit_logs": db_count(db_path, "SELECT COUNT(*) FROM audit_logs "
                                        "WHERE organization_id=?", (org_id,)),
        "events": db_count(db_path, "SELECT COUNT(*) FROM events "
                                    "WHERE organization_id=?", (org_id,)),
        "notifications": db_count(db_path, "SELECT COUNT(*) FROM notifications "
                                           "WHERE organization_id=?", (org_id,)),
    }


def wait_worker_idle(db_path: str, timeout_s: float = 20.0) -> int:
    """Ожидание опустошения очереди воркера (0 QUEUED/RUNNING): устраняет гонку
    асинхронных следствий собственных операций демо при сравнении счётчиков
    до/после негативных запросов изоляции (события/уведомления пишутся
    асинхронно — без квизации лаг воркера можно ложно приписать чужой операции)."""
    def _idle():
        return db_count(db_path, "SELECT COUNT(*) FROM jobs WHERE "
                                 "status IN ('QUEUED','RUNNING')") == 0
    wait_for(_idle, timeout_s=timeout_s)
    return db_count(db_path, "SELECT COUNT(*) FROM jobs WHERE "
                             "status IN ('QUEUED','RUNNING')")


def wait_for(predicate, timeout_s: float = 25.0, interval: float = 1.0):
    """Адресное детерминированное ожидание результата (DEF-W24-1: не wait_quiescent)."""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(interval)
    return None


# ============================================================ организация демо

def register_or_login(api, email: str, password: str, org_name: str) -> str:
    st, body = api.try_req("POST", "/auth/register", {
        "email": email, "password": password, "first_name": "D5-REF",
        "last_name": "Демо-контур", "organization_name": org_name})
    if st == 200:
        return body["data"]["access_token"]
    if st == 409:
        st2, body2 = api.try_req("POST", "/auth/login",
                                 {"email": email, "password": password})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2} {str(body2)[:200]}")
        return body2["data"]["access_token"]
    raise RuntimeError(f"register {email} → неожиданный статус {st}: {str(body)[:300]}")


def org_id_of(api) -> str:
    me = api.data("GET", "/auth/me")
    return (me.get("organization") or {}).get("id", "")


def detection_state(api) -> str:
    """absent | complete | partial — по маркер-сущностям демо-организации.

    Полный набор: 2 lead'а (по одному на цепочку) + оба сквозных проекта
    цепочек + проект фикстуры D-10."""
    leads = api.data("GET", f"/leads?page_size=100") or []
    demo_leads = [l for l in leads if str(l.get("name") or "").startswith(MARK)]
    projects = api.data("GET", "/projects?page_size=100") or []
    demo_projects = [p for p in projects if str(p.get("name") or "").startswith(MARK)]
    has_chain_a = any("модульный щит" in str(p.get("name") or "") for p in demo_projects)
    has_chain_b = any("дизель-генератор" in str(p.get("name") or "")
                      for p in demo_projects)
    has_d10 = any("D-10" in str(p.get("name") or "") for p in demo_projects)
    if not demo_leads and not demo_projects:
        return "absent"
    if len(demo_leads) >= 2 and has_chain_a and has_chain_b and has_d10:
        return "complete"
    return "partial"


# ======================================================================= ПЛАН

def plan_lines() -> list[str]:
    b = CHAIN_B
    return [
        f"Организация «{DEMO_ORG}» ({DEMO_EMAIL}) — изолированный контур",
        "ЦЕПОЧКА 1 (полоса MANAGER) — сквозной проект D-1→D-2→D-4→D-3:",
        f"D-1: КП {D1_QTY} × ({D1_COST_PRICE:,.0f} + {D1_MARKUP:.0f}%) = "
        f"{D1_QUOTE_TOTAL:,.0f} ₽, себестоимость {D1_QUOTE_COST:,.0f} ₽, "
        f"маржа {D1_MARGIN_PERCENT:.2f}% → полоса {D1_MARGIN_BAND}",
        "     Lead → RFQ → КП → согласование → APPROVED → SENT → WON → RFQ WON → "
        f"договор SIGNED {D1_QUOTE_TOTAL:,.0f} ₽ → проект ACTIVE",
        f"D-2: спецификация 10×60 000 + 20×5 000 = {D2_SPEC_TOTAL:,.0f} ₽ (APPROVED)",
        "     заявка (spec-связи) → согласование → PO 700 000 (SENT→CONFIRMED) "
        "+ COMMITTED 700 000",
        f"     поставка 1: щит {D2_D1_SHIELD}/{D2_SHIELD_QTY} (недопоставка "
        f"{D2_SHIELD_QTY - D2_D1_SHIELD}), кабель {D2_D1_CABLE}/{D2_CABLE_QTY} → "
        f"PARTIALLY_ACCEPTED, ACTUAL {D2_D1_ACTUAL:,.0f} ₽, Shortage OPEN "
        f"{D2_SHORTAGE_QTY:.0f}",
        "     событийный авто-recalc (DEMAND_RECALC воркером, без ручного API)",
        f"     поставка 2: щит {D2_D2_SHIELD}/{D2_SHIELD_QTY - D2_D1_SHIELD} "
        f"(полный приём) → ACCEPTED, ACTUAL {D2_D2_ACTUAL:,.0f} ₽",
        "•      пересчёт: физическое покрытие → Shortage CLOSED (авто, Issue закрыт), "
        "PO RECEIVED, ACTUAL суммарно 700 000 ₽; кейс D-10 несёт свою OPEN-недопоставку "
        "(1 из 2 — часть кейса, честное состояние частичной поставки)",
        f"D-4: конфликт PROJECT TRUTH: CONTRACT {D4_CONTRACT_VALUE:,.0f} ₽ (ранг 30) "
        f"vs APPROVED_SPECIFICATION {D4_SPEC_VALUE:,.0f} ₽ (ранг 10), дельта "
        f"{D4_DELTA:,.0f} ₽",
        "     снимок v1 UNRESOLVED → решение уполномоченного (RESOLVED_BY_USER) → "
        "СНАПШОТ РЕЗОЛЮЦИИ v2 → аудит old→new",
        "     канон НЕ изменён решением (В8 не подтверждён — защитный контракт)",
        f"D-3: монтаж {D2_SHIELD_QTY} (ворота P1-6: монтаж 11 → 409 без записи), "
        "верификация (замена → Issue UNAUTHORIZED_SUBSTITUTION) → WP COMPLETED",
        "     as-built: MISSING → CHANGED (12) → MATCHED (10) → CHECKED → APPROVED",
        f"     акт {D3_ACT_AMOUNT:,.0f} ₽ DRAFT→SUBMITTED (Revenue 0)→APPROVED "
        "(Revenue ровно 1)",
        "     premature closure 409 (UNSIGNED_DOCUMENT) → документы своей org → "
        "проект COMPLETED",
        f"     канон: recognized {D3_REVENUE:,.0f} ₽ / ACTUAL {D2_ACTUAL_TOTAL:,.0f} ₽ / "
        f"COMMITTED {D2_PO_TOTAL:,.0f} ₽ / факт-маржа {D3_MARGIN_ACTUAL:,.0f} ₽",
        f"ЦЕПОЧКА 2 (полоса DIRECTOR) — НЕЗАВИСИМЫЙ сквозной проект D-1→D-2→D-4→D-3:",
        f"D-1: КП {b['qty']} × ({b['cost_price']:,.0f} + {b['markup']:.0f}%) = "
        f"{b['quote_total']:,.0f} ₽, себестоимость {b['quote_cost']:,.0f} ₽, "
        f"маржа {b['margin_percent']:.2f}% → полоса {b['margin_band']}",
        f"     Lead → RFQ → КП → согласование → APPROVED → SENT → WON → RFQ WON → "
        f"договор SIGNED {b['quote_total']:,.0f} ₽ → проект ACTIVE",
        f"D-2: спецификация {b['eq1_qty']}×{b['eq1_price']:,.0f} + "
        f"{b['eq2_qty']}×{b['eq2_price']:,.0f} = {b['spec_total']:,.0f} ₽ (APPROVED)",
        f"     заявка (spec-связи) → PO {b['po_total']:,.0f} (SENT→CONFIRMED) "
        f"+ COMMITTED {b['po_total']:,.0f}",
        f"     поставка 1: генератор {b['d1_qty1']}/{b['eq1_qty']} (недопоставка "
        f"{b['eq1_qty'] - b['d1_qty1']}), АВР {b['eq2_qty']}/{b['eq2_qty']} → "
        f"PARTIALLY_ACCEPTED, ACTUAL {b['d1_actual']:,.0f} ₽, Shortage OPEN "
        f"{b['eq1_qty'] - b['d1_qty1']:.0f}",
        f"     поставка 2: генератор {b['d2_qty']}/{b['eq1_qty'] - b['d1_qty1']} → "
        f"ACCEPTED, ACTUAL {b['d2_actual']:,.0f} ₽ → Shortage CLOSED → PO RECEIVED",
        f"D-4: CONTRACT {b['contract_value']:,.0f} ₽ (ранг 30) vs "
        f"APPROVED_SPECIFICATION {b['spec_value']:,.0f} ₽ (ранг 10), дельта "
        f"{b['delta']:,.0f} ₽ → снимки v1/v2 → решение → аудит → канон НЕ изменён (В8)",
        f"D-3: монтаж {b['eq1_qty']} (ворота P1-6: {b['eq1_qty'] + 1} → 409) → "
        "верификация → WP COMPLETED → as-built → "
        f"акт {b['act_amount']:,.0f} ₽ → Revenue ровно 1 → закрытие COMPLETED",
        f"     канон: recognized {b['revenue']:,.0f} ₽ / ACTUAL {b['actual_total']:,.0f} ₽ / "
        f"COMMITTED {b['po_total']:,.0f} ₽ / факт-маржа {b['margin_actual']:,.0f} ₽",
        f"D-10 (НЕИЗМЕНЁННОЕ состояние): PO Σ позиций {D10_ITEMS_TOTAL:,.0f} ₽ "
        f"(2×300 000 + 1×163 340), заголовок {D10_HEADER_TOTAL:,.0f} ₽ (легаси, "
        "прямая запись; PATCH через API → 422)",
        f"     PARTIALLY_RECEIVED, PO_TOTAL_MISMATCH активен, "
        f"header − items = {D10_DIFFERENCE:,.0f} ₽",
        f"     обязательство = Σ позиций {D10_ITEMS_TOTAL:,.0f} ₽ (POSITIONS); "
        f"Cost(COMMITTED) = po.total {D10_HEADER_TOTAL:,.0f} ₽ — отдельная запись; "
        f"ACTUAL {D10_ACTUAL:,.0f} ₽",
        "     кейс НЕ исправляется и НЕ резолвится (В8): демонстрация объясняет "
        "расхождение, а не скрывает его",
        "Изоляция org B: негативы 404 (проект/truth/резолюция/акт/total-check/канон) "
        "без записей в org A; счётчики аудит/события/уведомления до/после",
        "Идемпотентность: повторный create → 0 новых записей (счётчики БД); "
        "skip фиксируется как SKIP, а не PASS",
        "Восстановление: свежая изолированная БД (широких DELETE нет)",
        "Гигиена: 0 FAILED в outbox/jobs; канонический PO-2025-0192 рабочей БД — "
        "только чтение",
    ]


# ============================================================ цепочка: D-1

def chain_d1(api, prof: dict) -> dict:
    """D-1 профиля: Lead → RFQ → КП → согласование → SENT → WON → договор → проект."""
    print(f"\n▶ D-1. Коммерческая цепочка [{prof['label']}]: RFQ → КП "
          f"(полоса {prof['margin_band']}) → WON → договор → проект")
    key = prof["key"]
    lead = api.data("POST", "/leads", {"name": prof["lead_name"],
                                       "source": "WEBSITE"})
    note_trace("lead_created", "lead", lead["id"], status=lead.get("status"),
               chain=key)
    client = api.data("POST", "/clients", {"name": prof["client_name"]})
    rfq = api.data("POST", "/rfqs", {"lead_id": lead["id"], "client_id": client["id"],
                                     "title": prof["rfq_title"],
                                     "source_channel": "MANUAL"})
    api.data("POST", f"/rfqs/{rfq['id']}/transition", {"to_status": "QUALIFICATION"})
    api.data("POST", f"/rfqs/{rfq['id']}/transition", {"to_status": "IN_PROGRESS"})
    note_trace("rfq_in_progress", "rfq", rfq["id"], chain=key)

    quote = api.data("POST", "/quotes", {"rfq_id": rfq["id"], "client_id": client["id"],
                                         "title": prof["quote_title"]})
    v1 = api.data("POST", f"/quotes/{quote['id']}/versions", {
        "items": [{"description": prof["position_desc"],
                   "quantity": prof["qty"], "cost_price": prof["cost_price"],
                   "markup_percent": prof["markup"]}],
        "change_note": f"v1 — эталонная конфигурация (цепочка {key})"})
    check(f"[{key}] версия КП: сумма {prof['quote_total']:,.0f}, маржа "
          f"{prof['margin_percent']:.2f}%",
          abs(float(v1.get("total") or 0) - prof["quote_total"]) < 0.01
          and abs(float(v1.get("margin_percent") or 0) - prof["margin_percent"]) < 0.01,
          f"total={v1.get('total')}, margin={v1.get('margin_percent')}")
    api.data("POST", f"/quotes/{quote['id']}/transition", {"to_status": "CALCULATED"})
    api.data("POST", f"/quotes/{quote['id']}/transition", {"to_status": "MARGIN_CHECK"})

    # Гейт полос: прямой APPROVED при полосе согласования без решения → 409
    st, body = api.try_req("POST", f"/quotes/{quote['id']}/transition",
                           {"to_status": "APPROVED"})
    check(f"[{key}] обход согласования при полосе {prof['margin_band']} → 409 "
          "(гейт полос)", st == 409, f"st={st}")
    api.data("POST", f"/quotes/{quote['id']}/submit-approval",
             {"reason": f"D5-REF эталонное согласование (цепочка {key})"})
    approvals = api.data("GET", "/approval-requests")
    approval = next(a for a in approvals if a.get("entity_id") == quote["id"]
                    and a.get("status") == "PENDING")
    band = (approval.get("payload") or {}).get("band")
    check(f"[{key}] полоса согласования = {prof['margin_band']} "
          f"(маржа {prof['margin_percent']:.2f}%)",
          band == prof["margin_band"], f"band={band}")
    api.data("POST", f"/approval-requests/{approval['id']}/approve",
             {"decision": "APPROVE"})
    q = api.data("GET", f"/quotes/{quote['id']}")
    check(f"[{key}] КП APPROVED после решения согласующего",
          q.get("status") == "APPROVED", q.get("status"))
    api.data("POST", f"/quotes/{quote['id']}/send", {})
    q = api.data("GET", f"/quotes/{quote['id']}")
    check(f"[{key}] КП SENT (доставка DRAFT_ONLY — внешний SMTP вне пилота, В12)",
          q.get("status") == "SENT", q.get("status"))
    note_trace("quote_sent", "quote", quote["id"], chain=key)

    # RBAC: пользователь без quote.approve/contract.create не ведёт цепочку
    sales = make_sales_user(api)
    if sales:
        st, _ = sales.try_req("POST", f"/quotes/{quote['id']}/transition",
                              {"to_status": "WON"})
        check(f"[{key}] RBAC: SALES_MANAGER без quote.approve → WON 403", st == 403,
              f"st={st}")
        st, _ = sales.try_req("POST", "/contracts/from-quote", {"quote_id": quote["id"]})
        check(f"[{key}] RBAC: SALES_MANAGER без contract.create → договор 403",
              st == 403, f"st={st}")

    api.data("POST", f"/quotes/{quote['id']}/transition",
             {"to_status": "WON", "reason": f"D5-REF сделка выиграна (цепочка {key})"})
    rfq_now = api.data("GET", f"/rfqs/{rfq['id']}")
    check(f"[{key}] после КП WON: RFQ автоматически WON (синхронизация ТЗ 10.20/10.92)",
          rfq_now.get("status") == "WON", rfq_now.get("status"))
    won_events = db_rows(
        MC_DB, "SELECT payload FROM events WHERE event_type='RFQ_STATUS_CHANGED' "
               "AND entity_id=? ORDER BY created_at", (rfq["id"],))
    path = []
    for (payload,) in won_events:
        try:
            e = json.loads(payload or "{}")
            if e.get("via") == "quote_won_sync":
                path.append((e.get("from"), e.get("to")))
        except Exception:
            pass
    check(f"[{key}] след синхронизации по машине: QUOTATION→NEGOTIATION→WON",
          path == [("QUOTATION", "NEGOTIATION"), ("NEGOTIATION", "WON")], str(path))
    st, body = api.try_req("PATCH", f"/quotes/{quote['id']}", {"status": "WON"})
    won_events_after = []
    for (payload,) in db_rows(
            MC_DB, "SELECT payload FROM events WHERE event_type='RFQ_STATUS_CHANGED' "
                   "AND entity_id=? ORDER BY created_at", (rfq["id"],)):
        try:
            e = json.loads(payload or "{}")
            if e.get("via") == "quote_won_sync":
                won_events_after.append(e)
        except Exception:
            pass
    check(f"[{key}] идемпотентность WON: повторный PATCH не добавляет RFQ-переходов",
          st == 200 and len(won_events_after) == 2,
          f"st={st}, won_events={len(won_events_after)}")
    note_trace("quote_won", "quote", quote["id"], rfq_id=rfq["id"], chain=key)

    contract = api.data("POST", "/contracts/from-quote", {"quote_id": quote["id"]})
    for step_to in ("INTERNAL_REVIEW", "LEGAL_REVIEW", "APPROVAL", "SIGNED"):
        contract = api.data("POST", f"/contracts/{contract['id']}/transition",
                            {"to_status": step_to})
    c = api.data("GET", f"/contracts/{contract['id']}")
    check(f"[{key}] договор SIGNED на {prof['quote_total']:,.0f} ₽ (контрольный "
          "прогон D-1)",
          c.get("status") == "SIGNED"
          and abs(float(c.get("value") or c.get("contract_value") or 0)
                  - prof["quote_total"]) < 0.01,
          f"status={c.get('status')}, value={c.get('value') or c.get('contract_value')}")
    note_trace("contract_signed", "contract", contract["id"], chain=key)

    project = api.data("POST", "/projects", {
        "name": prof["project_name"],
        "client_id": contract.get("client_id"), "contract_id": contract["id"],
        "quote_id": quote["id"], "rfq_id": rfq["id"],
        "planned_revenue": prof["quote_total"], "planned_cost": prof["spec_total"]})
    api.data("POST", f"/projects/{project['id']}/transition", {"to_status": "ACTIVE"})
    p = api.data("GET", f"/projects/{project['id']}")
    check(f"[{key}] проект ACTIVE с привязками client/contract/quote/rfq (ТЗ 10.29)",
          p.get("status") == "ACTIVE" and p.get("contract_id") == contract["id"]
          and p.get("quote_id") == quote["id"] and p.get("rfq_id") == rfq["id"],
          str({k: p.get(k) for k in ("status", "contract_id", "quote_id", "rfq_id")}))
    note_trace("project_active", "project", project["id"], chain=key)
    return {"lead": lead, "client": client, "rfq": rfq, "quote": quote, "v1": v1,
            "contract": contract, "project": project, "sales": sales is not None}


def make_sales_user(api):
    """Пользователь SALES_MANAGER демо-организации (RBAC-демонстрация).

    Идемпотентно: сначала вход существующего пользователя (цепочка 2 и
    повторные прогоны), при отсутствии — создание + вход (цепочка 1)."""
    from smoke_common import Api as _Api  # noqa: PLC0415
    try:
        org_code = (api.data("GET", "/auth/me") or {}).get("organization", {}).get("org_code")
        st, body = api.try_req("POST", "/auth/employee-login",
                               {"company_code": org_code, "login": DEMO_SALES_USERNAME,
                                "password": DEMO_SALES_PASSWORD})
        if st == 200:
            return _Api(body["data"]["access_token"])
        roles = api.data("GET", "/roles")
        roles = roles if isinstance(roles, list) else (roles or {}).get("items") or []
        sales_role = next((r["id"] for r in roles
                           if r.get("code") == "SALES_MANAGER"
                           or "SALES" in (r.get("name") or "")), None)
        if not sales_role:
            return None
        api.data("POST", "/users", {"username": DEMO_SALES_USERNAME,
                                    "password": DEMO_SALES_PASSWORD,
                                    "first_name": "Дмитрий", "last_name": "Продажников",
                                    "role_id": sales_role})
        st, body = api.try_req("POST", "/auth/employee-login",
                               {"company_code": org_code, "login": DEMO_SALES_USERNAME,
                                "password": DEMO_SALES_PASSWORD})
        if st != 200:
            return None
        return _Api(body["data"]["access_token"])
    except Exception as exc:  # noqa: BLE001
        info(f"SALES-пользователь не создан: {str(exc)[:120]}")
        return None


# ============================================================ цепочка: D-2

def chain_d2(api, project_id: str, prof: dict) -> dict:
    """D-2 профиля: спецификация → потребность → заявка → PO → недопоставка →
    приёмка → пересчёт потребности."""
    print(f"\n▶ D-2. Цепочка снабжения [{prof['label']}]: спецификация → заявка → "
          "PO → недопоставка → приёмка → пересчёт потребности")
    key = prof["key"]
    eq1 = api.data("POST", "/equipment", {"name": prof["eq1_name"],
                                          "unit": prof["eq1_unit"]})
    eq2 = api.data("POST", "/equipment", {"name": prof["eq2_name"],
                                          "unit": prof["eq2_unit"]})
    spec = api.data("POST", "/specifications",
                    {"project_id": project_id, "name": prof["spec_name"]})
    version = api.data("POST", f"/projects/{project_id}/specifications", {
        "specification_id": spec["id"],
        "items": [
            {"name": prof["eq1_name"], "equipment_id": eq1["id"],
             "quantity": prof["eq1_qty"], "unit": prof["eq1_unit"],
             "unit_price": prof["eq1_price"]},
            {"name": prof["eq2_name"], "equipment_id": eq2["id"],
             "quantity": prof["eq2_qty"], "unit": prof["eq2_unit"],
             "unit_price": prof["eq2_price"]}]})
    api.data("POST", f"/specification-versions/{version['version_id']}/approve")
    spec_items = api.data("GET", f"/specifications/{version['version_id']}/items")
    item_by_eq = {i.get("equipment_id"): i["id"] for i in spec_items}
    spec_sum = sum(float(i["unit_price"]) * float(i["quantity"]) for i in spec_items)
    check(f"[{key}] спецификация APPROVED: Σ позиций {prof['spec_total']:,.0f} ₽ "
          "(2 позиции)",
          abs(spec_sum - prof["spec_total"]) < 0.01 and len(spec_items) == 2,
          f"items={len(spec_items)}, sum={spec_sum}")
    note_trace("spec_approved", "specification_version", version["version_id"],
               total=prof["spec_total"], chain=key)

    # Потребность до закупки: REQUIRED = спецификации, GAP = full (нет покрытия)
    row1 = demand_row(api, project_id, eq1["id"])
    check(f"[{key}] потребность до закупки: REQUIRED={prof['eq1_qty']:.0f}, "
          f"GAP={prof['eq1_qty']:.0f} ({prof['model1']})",
          float(row1.get("required") or 0) == prof["eq1_qty"]
          and float(row1.get("gap") or 0) == prof["eq1_qty"],
          str(row1))

    supplier = api.data("POST", "/suppliers", {"name": prof["supplier_name"]})
    pr = api.data("POST", "/procurement-requests",
                  {"project_id": project_id, "priority": "HIGH"})
    api.data("POST", f"/procurement-requests/{pr['id']}/items", {
        "equipment_id": eq1["id"], "quantity": prof["eq1_qty"],
        "planned_price": prof["eq1_price"],
        "specification_item_id": item_by_eq[eq1["id"]]})
    api.data("POST", f"/procurement-requests/{pr['id']}/items", {
        "equipment_id": eq2["id"], "quantity": prof["eq2_qty"],
        "planned_price": prof["eq2_price"],
        "specification_item_id": item_by_eq[eq2["id"]]})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    note_trace("pr_approved", "procurement_request", pr["id"], spec_links=2, chain=key)

    po = api.data("POST", f"/procurement-requests/{pr['id']}/place-order", {
        "supplier_id": supplier["id"],
        "expected_delivery_date": (dt.date.today() + dt.timedelta(days=10)).isoformat()})
    check(f"[{key}] PO SENT, total {prof['po_total']:,.0f} ₽ (= Σ позиций, "
          "контракт P0-8)",
          po.get("status") == "SENT" and abs(float(po.get("total") or 0)
                                             - prof["po_total"]) < 0.01,
          f"status={po.get('status')}, total={po.get('total')}")
    committed = db_rows(MC_DB, "SELECT amount FROM costs WHERE status='COMMITTED' "
                               "AND source_type='PURCHASE_ORDER' AND source_id=?",
                        (po["id"],))
    check(f"[{key}] обязательство COMMITTED {prof['po_total']:,.0f} ₽ записано "
          "(по позициям заказа)",
          len(committed) == 1 and abs(float(committed[0][0]) - prof["po_total"]) < 0.01,
          str(committed))
    api.data("POST", f"/purchase-orders/{po['id']}/transition", {"to_status": "CONFIRMED"})
    po_items = api.data("GET", f"/purchase-orders/{po['id']}/items")
    po_item_1 = next(i for i in po_items if i.get("equipment_id") == eq1["id"])
    po_item_2 = next(i for i in po_items if i.get("equipment_id") == eq2["id"])
    note_trace("po_confirmed", "purchase_order", po["id"], total=prof["po_total"],
               chain=key)

    # Поставка 1: недопоставка позиции 1 (частичный приём), полный приём позиции 2
    dlv1 = api.data("POST", "/deliveries", {"purchase_order_id": po["id"],
                                            "project_id": project_id})
    api.data("POST", f"/deliveries/{dlv1['id']}/receive", {
        "items": [
            {"purchase_order_item_id": po_item_1["id"],
             "equipment_id": eq1["id"],
             "description": f"{prof['model1']}: партия 1 "
                            f"({prof['d1_qty1']} из {prof['eq1_qty']} — недопоставка "
                            f"{prof['eq1_qty'] - prof['d1_qty1']})",
             "ordered_quantity": prof["eq1_qty"],
             "delivered_quantity": prof["d1_qty1"],
             "unit_price": prof["eq1_price"], "source_document_ref": prof["ref1"]},
            {"purchase_order_item_id": po_item_2["id"],
             "equipment_id": eq2["id"],
             "description": f"{prof['model2']}: партия 1 (полный)",
             "ordered_quantity": prof["eq2_qty"],
             "delivered_quantity": prof["eq2_qty"],
             "unit_price": prof["eq2_price"], "source_document_ref": prof["ref1"]}]})
    po_now = api.data("GET", f"/purchase-orders/{po['id']}")
    check(f"[{key}] после частичного приёма PO автоматически PARTIALLY_RECEIVED",
          po_now.get("status") == "PARTIALLY_RECEIVED", po_now.get("status"))
    shortages = [s for s in (api.data("GET", "/shortages") or [])
                 if s.get("purchase_order_id") == po["id"]]
    shortage_qty = float(prof["eq1_qty"] - prof["d1_qty1"])
    check(f"[{key}] недопоставка зафиксирована аудитом: Shortage OPEN, дефицит "
          f"{shortage_qty:.0f}",
          len(shortages) == 1 and shortages[0].get("status") == "OPEN"
          and abs(float(shortages[0].get("shortage_quantity") or 0)
                  - shortage_qty) < 0.01,
          str([(s.get("status"), s.get("shortage_quantity")) for s in shortages]))
    api.data("POST", f"/deliveries/{dlv1['id']}/transition", {"to_status": "INSPECTION"})
    api.data("POST", f"/deliveries/{dlv1['id']}/transition",
             {"to_status": "PARTIALLY_ACCEPTED"})
    actual1 = db_rows(MC_DB, "SELECT c.amount, di.delivery_id FROM costs c "
                             "JOIN delivery_items di ON di.id=c.source_id "
                             "WHERE c.status='ACTUAL' AND c.source_type='DELIVERY'")
    actual1_sum = sum(float(a[0]) for a in actual1 if a[1] == dlv1["id"])
    check(f"[{key}] ACTUAL поставки 1 = {prof['d1_actual']:,.0f} ₽ "
          f"({prof['d1_qty1']}×{prof['eq1_price']:,.0f} + "
          f"{prof['eq2_qty']}×{prof['eq2_price']:,.0f}, цены накладной, только "
          "принятые количества)",
          abs(actual1_sum - prof["d1_actual"]) < 0.01, f"actual={actual1_sum}")
    note_trace("delivery1_partial", "delivery", dlv1["id"], shortage=shortage_qty,
               chain=key)

    # Событийный авто-recalc (воркер контура; НЕ ручной вызов API)
    wait_recalc_done(min_completed=1 if key == "A" else 2)
    note_trace("auto_recalc", "job", "DEMAND_RECALC", chain=key)

    # Поставка 2: полный приём остатка позиции 1
    dlv2 = api.data("POST", "/deliveries", {"purchase_order_id": po["id"],
                                            "project_id": project_id})
    api.data("POST", f"/deliveries/{dlv2['id']}/receive", {
        "items": [{"purchase_order_item_id": po_item_1["id"],
                   "equipment_id": eq1["id"],
                   "description": f"{prof['model1']}: партия 2 "
                                  f"({prof['d2_qty']} из "
                                  f"{prof['eq1_qty'] - prof['d1_qty1']} — дозакрытие)",
                   "ordered_quantity": prof["eq1_qty"] - prof["d1_qty1"],
                   "delivered_quantity": prof["d2_qty"],
                   "unit_price": prof["eq1_price"], "source_document_ref": prof["ref2"]}]})
    api.data("POST", f"/deliveries/{dlv2['id']}/transition", {"to_status": "INSPECTION"})
    api.data("POST", f"/deliveries/{dlv2['id']}/transition", {"to_status": "ACCEPTED"})
    po_now = api.data("GET", f"/purchase-orders/{po['id']}")
    check(f"[{key}] после полного приёма PO RECEIVED",
          po_now.get("status") == "RECEIVED", po_now.get("status"))

    # Пересчёт: физическое покрытие → Shortage закрыт автоматически.
    # GET /shortages скрывает CLOSED по контракту (Roadmap §19) — закрытие
    # проверяем по БД (append-only история решений — отдельно). Ждём ЦЕЛЕВОЕ
    # состояние (shortage CLOSED), а не число job: пересчётов может быть
    # несколько (приёмка и ACCEPTED), последний доводит до CLOSED.
    def _shortage_closed():
        rows = db_rows(MC_DB, "SELECT status FROM shortages WHERE purchase_order_id=?",
                       (po["id"],))
        return bool(rows) and rows[0][0] == "CLOSED"
    wait_for(_shortage_closed, timeout_s=30.0)
    row = demand_row(api, project_id, eq1["id"])
    check(f"[{key}] пересчёт потребности (воркером): {prof['model1']} "
          f"received={prof['eq1_qty']:.0f}, gap=0",
          float(row.get("received") or 0) == prof["eq1_qty"]
          and float(row.get("gap") or 0) == 0.0,
          f"received={row.get('received')}, gap={row.get('gap')}")
    sh_db = db_rows(MC_DB, "SELECT status FROM shortages WHERE purchase_order_id=?",
                    (po["id"],))
    check(f"[{key}] недопоставка закрыта пересчётом (физическое покрытие → "
          "CLOSED/авто; ручное решение не требуется)",
          bool(sh_db) and sh_db[0][0] == "CLOSED",
          str(sh_db))
    actual2 = db_rows(MC_DB, "SELECT c.amount, di.delivery_id FROM costs c "
                             "JOIN delivery_items di ON di.id=c.source_id "
                             "WHERE c.status='ACTUAL' AND c.source_type='DELIVERY'")
    actual_sum = sum(float(a[0]) for a in actual2
                     if a[1] in (dlv1["id"], dlv2["id"]))
    check(f"[{key}] ACTUAL суммарно = {prof['actual_total']:,.0f} ₽ "
          f"({prof['d1_actual']:,.0f} + {prof['d2_actual']:,.0f})",
          abs(actual_sum - prof["actual_total"]) < 0.01, f"actual={actual_sum}")

    # Идемпотентность: повторные операции не дублируют
    st_place, _ = api.try_req("POST", f"/procurement-requests/{pr['id']}/place-order",
                              {"supplier_id": supplier["id"]})
    check(f"[{key}] идемпотентность: повторный place-order по ORDERED-заявке → 422",
          st_place == 422, f"st={st_place}")
    st_recv, _ = api.try_req("POST", f"/deliveries/{dlv1['id']}/receive",
                             {"items": [{"purchase_order_item_id": po_item_1["id"],
                                         "delivered_quantity": 1}]})
    check(f"[{key}] идемпотентность недопоставки: повторный receive по принятой "
          "поставке → 422",
          st_recv == 422, f"st={st_recv}")
    di_count = db_count(MC_DB, "SELECT COUNT(*) FROM delivery_items WHERE delivery_id=?",
                        (dlv1["id"],))
    check(f"[{key}] повторный receive не создал позиций приёмки (2 строки как было)",
          di_count == 2, f"delivery_items={di_count}")
    note_trace("delivery2_accepted", "delivery", dlv2["id"], po_status="RECEIVED",
               chain=key)

    return {"eq1": eq1, "eq2": eq2, "spec": spec, "version": version,
            "spec_items": spec_items, "supplier": supplier, "pr": pr, "po": po,
            "po_item_1": po_item_1, "dlv1": dlv1, "dlv2": dlv2,
            "shortage_status": "CLOSED"}


def demand_row(api, project_id: str, equipment_id: str) -> dict:
    rows = api.data("GET", f"/projects/{project_id}/demand") or []
    for row in rows:
        if row.get("equipment_id") == equipment_id:
            return row
    return {}


def recalc_jobs_completed() -> int:
    return db_count(MC_DB, "SELECT COUNT(*) FROM jobs WHERE job_type='DEMAND_RECALC' "
                           "AND status='COMPLETED'")


def wait_recalc_done(min_completed: int = 1, timeout_s: float = 25.0) -> int:
    def _done():
        return recalc_jobs_completed() >= min_completed
    wait_for(_done, timeout_s=timeout_s)
    return recalc_jobs_completed()


# ============================================================ цепочка: D-4

def chain_d4(api, main: dict, d2: dict, prof: dict) -> dict:
    """D-4 профиля: конфликт Project Truth (договор vs спецификация) → решение
    уполномоченного → снапшот резолюции → аудит. Канон НЕ изменяется (В8)."""
    print(f"\n▶ D-4. Конфликт Project Truth [{prof['label']}]: детекция → видимость "
          "→ решение уполномоченного → снапшот резолюции → аудит")
    key = prof["key"]
    project_id = main["project"]["id"]
    fin_before = dict(margin_of(api, project_id))

    conflicts = api.data("GET", f"/projects/{project_id}/truth").get("conflicts") or []
    check(f"[{key}] конфликт источников обнаружен и единственный "
          f"(CONTRACT {prof['contract_value']:,.0f} vs APPROVED_SPECIFICATION "
          f"{prof['spec_value']:,.0f})",
          len(conflicts) == 1, f"n={len(conflicts)}")
    c = conflicts[0]
    cid = c.get("conflict_id") or ""
    sa, sb = c.get("source_a") or {}, c.get("source_b") or {}
    spec_side = sa if sa.get("source_type") == "APPROVED_SPECIFICATION" else sb
    contract_side = sa if sa.get("source_type") == "CONTRACT" else sb
    check(f"[{key}] происхождение обеих сторон: значения, ранги (спецификация 10 / "
          "договор 30), evidence-ссылки на объекты",
          spec_side.get("source_type") == "APPROVED_SPECIFICATION"
          and abs(float(spec_side.get("value") or 0) - prof["spec_value"]) < 0.01
          and int(spec_side.get("rank") or 0) == 10
          and contract_side.get("source_type") == "CONTRACT"
          and abs(float(contract_side.get("value") or 0) - prof["contract_value"]) < 0.01
          and int(contract_side.get("rank") or 0) == 30
          and (spec_side.get("evidence") or {}).get("specification_id") == d2["spec"]["id"]
          and (spec_side.get("evidence") or {}).get("version_id") == d2["version"]["version_id"]
          and (contract_side.get("evidence") or {}).get("contract_id") == main["contract"]["id"],
          f"A={sa.get('source_type')}/{sa.get('value')}/rank={sa.get('rank')}, "
          f"B={sb.get('source_type')}/{sb.get('value')}/rank={sb.get('rank')}, "
          f"evidence={spec_side.get('evidence')}, "
          f"expect_spec={d2['spec']['id']}, expect_ver={d2['version']['version_id']}, "
          f"expect_contract={main['contract']['id']}, "
          f"eB={contract_side.get('evidence')}")
    impact_txt = str(c.get("impact") or "")
    check(f"[{key}] влияние на проект заполнено: дельта {prof['delta']:,.0f} ₽, "
          "оба источника названы",
          f"{int(prof['delta'])}" in impact_txt.replace(" ", "").replace("\u202f", ""),
          impact_txt[:160])
    check(f"[{key}] статус UNRESOLVED; авторитетное значение по рангу — спецификация",
          c.get("resolution_status") == "UNRESOLVED"
          and abs(float(c.get("authoritative_value") or 0) - prof["spec_value"]) < 0.01,
          f"status={c.get('resolution_status')}, auth={c.get('authoritative_value')}")

    keys_before = attention_keys(api)
    check(f"[{key}] неразрешённый конфликт виден в Attention Center",
          f"truth_conflict:{cid}" in keys_before, "")
    snap1 = api.data("POST", f"/projects/{project_id}/truth/snapshots")
    check(f"[{key}] снимок v1 фиксирует состояние UNRESOLVED (append-only)",
          snap1.get("created") is True
          and snap1["snapshot"]["snapshot_version"] == 1
          and (snap1["snapshot"]["summary"].get("conflicts") or [{}])[0]
              .get("resolution_status") == "UNRESOLVED",
          str(snap1.get("snapshot", {}).get("snapshot_version")))
    note_trace("truth_snapshot_v1", "project_truth_snapshot", snap1["snapshot"]["id"],
               conflict_id=cid, status="UNRESOLVED", chain=key)

    res = api.data("POST", f"/projects/{project_id}/truth/conflicts/{cid}/resolve", {
        "chosen_source_type": "CONTRACT",
        "reason": prof["resolve_reason"]})
    r = res.get("resolution") or {}
    check(f"[{key}] решение уполномоченного: chosen CONTRACT, значение "
          f"{prof['contract_value']:,.0f}, основание сохранено, атрибуция "
          "(resolved_by/время/обе стороны)",
          res.get("created") is True and r.get("chosen_source_type") == "CONTRACT"
          and abs(float(r.get("chosen_value") or 0) - prof["contract_value"]) < 0.01
          and bool(r.get("resolved_by")) and bool(r.get("resolved_at"))
          and abs(float((r.get("source_a") or {}).get("value") or 0)) > 0,
          f"created={res.get('created')}, chosen={r.get('chosen_value')}")

    hist = api.data("GET", f"/projects/{project_id}/truth/snapshots")
    snaps = hist.get("snapshots") or []
    check(f"[{key}] СНАПШОТ РЕЗОЛЮЦИИ: v2 с RESOLVED_BY_USER, fingerprint изменился, "
          "resolution.snapshot_id ссылается на снимок",
          len(snaps) == 2 and snaps[0]["snapshot_version"] == 2
          and (snaps[0]["summary"].get("conflicts") or [{}])[0]
              .get("resolution_status") == "RESOLVED_BY_USER"
          and snaps[0]["fingerprint"] != snaps[1]["fingerprint"]
          and r.get("snapshot_id") == snaps[0]["id"],
          f"snapshots={len(snaps)}, snapshot_id={r.get('snapshot_id')}")
    a_row = db_rows(MC_DB, "SELECT action, old_value, new_value FROM audit_logs "
                           "WHERE entity_type='project_truth_conflict' AND entity_id=? "
                           "ORDER BY created_at DESC LIMIT 1", (cid,))
    check(f"[{key}] аудит решения: old(UNRESOLVED) → new(RESOLVED_BY_USER + snapshot_id)",
          bool(a_row) and a_row[0][0] == "RESOLVE"
          and json.loads(a_row[0][1]).get("resolution_status") == "UNRESOLVED"
          and json.loads(a_row[0][2]).get("resolution_status") == "RESOLVED_BY_USER",
          str(a_row)[:200])
    ev = db_count(MC_DB, "SELECT COUNT(*) FROM events WHERE "
                         "event_type='TRUTH_CONFLICT_RESOLVED' AND entity_id=?",
                  (project_id,))
    check(f"[{key}] событие TRUTH_CONFLICT_RESOLVED записано", ev >= 1, f"n={ev}")
    keys_after = attention_keys(api)
    check(f"[{key}] решённый конфликт больше не повторяется в Attention Center",
          f"truth_conflict:{cid}" not in keys_after, "")

    fin_after = dict(margin_of(api, project_id))
    fin_keys = ("revenue", "cost", "margin", "committed", "actual_cost", "committed_open")
    check(f"[{key}] финансовый канон НЕ изменён решением (В8: канон не читает "
          "RESOLVED_BY_USER — защитный контракт)",
          all(abs(float(fin_before.get(k) or 0) - float(fin_after.get(k) or 0)) < 1e-9
              for k in fin_keys),
          str({k: (fin_before.get(k), fin_after.get(k)) for k in fin_keys}))
    contract_now = api.data("GET", f"/contracts/{main['contract']['id']}")
    check(f"[{key}] первичные данные не переписаны: договор по-прежнему "
          f"{prof['contract_value']:,.0f}",
          abs(float(contract_now.get("value") or contract_now.get("contract_value")
                    or 0) - prof["contract_value"]) < 0.01,
          f"value={contract_now.get('value') or contract_now.get('contract_value')}")
    res2 = api.data("POST", f"/projects/{project_id}/truth/conflicts/{cid}/resolve",
                    {"chosen_source_type": "CONTRACT",
                     "reason": "Повторное демо-решение"})
    check(f"[{key}] идемпотентность решения: повторный resolve → created=False",
          res2.get("created") is False, f"created={res2.get('created')}")
    note_trace("truth_resolved", "project_truth_conflict", cid,
               chosen="CONTRACT", snapshot_id=r.get("snapshot_id"), chain=key)
    return {"conflict_id": cid, "resolution": r,
            "snapshot_v1": snap1["snapshot"]["id"], "snapshot_v2": snaps[0]["id"]}


def margin_of(api, project_id: str) -> dict:
    return api.data("GET", f"/projects/{project_id}/margin")


def attention_keys(api) -> set[str]:
    body = api.data("GET", "/attention/center?page_size=200")
    items = body.get("data") if isinstance(body, dict) else body
    return {i.get("dedup_key") for i in (items or [])}


# ============================================================ цепочка: D-3

def chain_d3(api, main: dict, d2: dict, prof: dict) -> dict:
    """D-3 профиля: монтаж → верификация → WP COMPLETED → as-built → акт →
    Revenue → закрытие проекта (после устранения блокеров)."""
    print(f"\n▶ D-3. Цепочка сдачи [{prof['label']}]: монтаж → WP COMPLETED → "
          "as-built → акт → Revenue → закрытие проекта")
    key = prof["key"]
    project_id = main["project"]["id"]
    wp = api.data("POST", "/work-packages", {"project_id": project_id,
                                             "name": prof["wp_name"]})
    # Материальные ворота P1-6: монтаж сверх принятой поставки
    st, body = api.try_req("POST", "/installed-equipment",
                           {"project_id": project_id,
                            "equipment_id": d2["eq1"]["id"],
                            "work_package_id": wp["id"],
                            "quantity": prof["eq1_qty"] + 1,
                            "serial_number": prof["inst_over_serial"],
                            "model": prof["model1"]})
    check(f"[{key}] материальные ворота: монтаж {prof['eq1_qty'] + 1} при принятых "
          f"{prof['eq1_qty']} → 409 (без записи)",
          st == 409 and (body.get("error") or {}).get("code") == "BUSINESS_RULE_BLOCKED",
          f"st={st}")
    inst_rejected = db_count(MC_DB, "SELECT COUNT(*) FROM installed_equipment "
                                    "WHERE serial_number=?",
                             (prof["inst_over_serial"],))
    check(f"[{key}] отказ ворот ДО записи: превышающий монтаж не создан",
          inst_rejected == 0, f"n={inst_rejected}")
    inst = api.data("POST", "/installed-equipment",
                    {"project_id": project_id,
                     "equipment_id": d2["eq1"]["id"],
                     "work_package_id": wp["id"], "quantity": prof["eq1_qty"],
                     "serial_number": prof["inst1_serial"], "model": prof["model1"]})
    check(f"[{key}] монтаж {prof['eq1_qty']} {prof['model1']} в пределах принятой "
          "поставки создан",
          bool(inst.get("id")), str(inst.get("id")))
    inst2 = api.data("POST", "/installed-equipment",
                     {"project_id": project_id,
                      "equipment_id": d2["eq2"]["id"],
                      "work_package_id": wp["id"], "quantity": prof["eq2_qty"],
                      "serial_number": prof["inst2_serial"], "model": prof["model2"]})
    check(f"[{key}] монтаж {prof['eq2_qty']} {prof['model2']} в пределах принятой "
          "поставки создан",
          bool(inst2.get("id")), str(inst2.get("id")))
    # W17-FINAL: гейт READY (execution_gate, W16) — документ проекта + permit
    _gate_docs = [("CONTRACT", f"d5-contract-{int(time.time())}.txt"),
                  ("PERMIT", f"d5-permit-{int(time.time())}.txt")]
    for _dt, _fn in _gate_docs:
        api.http.post("/documents/upload",
                      files={"file": (_fn, f"D5 gate doc {_dt}".encode(), "text/plain")},
                      data={"document_type": _dt, "entity_type": "PROJECT",
                            "entity_id": project_id})
    api.data("POST", f"/work-packages/{wp['id']}/transition", {"to_status": "READY"})
    api.data("POST", f"/work-packages/{wp['id']}/transition",
             {"to_status": "IN_PROGRESS"})
    api.data("POST", f"/installed-equipment/{inst['id']}/verify", {"approved": False})
    subst = db_count(MC_DB, "SELECT COUNT(*) FROM issues WHERE "
                            "entity_type='installed_equipment' AND entity_id=? "
                            "AND type='UNAUTHORIZED_SUBSTITUTION'", (inst["id"],))
    check(f"[{key}] верификация: несоответствие фиксируется Issue "
          "UNAUTHORIZED_SUBSTITUTION (кр.2 D-3)",
          subst >= 1, f"n={subst}")
    st, _ = api.try_req("POST", f"/work-packages/{wp['id']}/transition",
                        {"to_status": "COMPLETED"})
    check(f"[{key}] WP COMPLETED с непроверенным монтажом → 409 (ворота закрытия)",
          st == 409, f"st={st}")
    api.data("POST", f"/installed-equipment/{inst['id']}/verify", {"approved": True})
    api.data("POST", f"/installed-equipment/{inst2['id']}/verify", {"approved": True})
    inst_now = api.data("GET", f"/installed-equipment/{inst['id']}")
    inst2_now = api.data("GET", f"/installed-equipment/{inst2['id']}")
    check(f"[{key}] после проверки монтаж VERIFIED ({prof['model1']} и {prof['model2']})",
          inst_now.get("verification_status") == "VERIFIED"
          and inst2_now.get("verification_status") == "VERIFIED",
          f"eq1={inst_now.get('verification_status')}, "
          f"eq2={inst2_now.get('verification_status')}")
    wp_done = api.data("POST", f"/work-packages/{wp['id']}/transition",
                       {"to_status": "COMPLETED"})
    check(f"[{key}] WP COMPLETED через ворота (легальный путь)",
          wp_done.get("status") == "COMPLETED", str(wp_done.get("status")))
    note_trace("wp_completed", "work_package", wp["id"], chain=key)

    # As-Built: классификации ТЗ 6.29
    ab = api.data("POST", "/as-built-documents", {"project_id": project_id})
    res_missing = api.data("POST", f"/as-built/{ab['id']}/check", {"items": []})
    check(f"[{key}] as-built сверка без позиций → MISSING → CONFLICT (утверждение "
          "блокировано)",
          res_missing.get("status") == "CONFLICT", str(res_missing.get("status")))
    res_changed = api.data("POST", f"/as-built/{ab['id']}/check", {
        "items": [{"equipment_id": d2["eq1"]["id"],
                   "description": prof["eq1_name"],
                   "quantity": prof["asbuilt_wrong_qty"]}]})
    check(f"[{key}] сверка qty={prof['asbuilt_wrong_qty']} при смонтированных "
          f"{prof['eq1_qty']} → CHANGED → CONFLICT (дедуп снимка)",
          res_changed.get("status") == "CONFLICT"
          and any(ch.get("type") == "CHANGED" for ch in (res_changed.get("conflicts") or [])),
          str(res_changed.get("conflicts")))
    res_matched = api.data("POST", f"/as-built/{ab['id']}/check", {
        "items": [{"equipment_id": d2["eq1"]["id"],
                   "description": prof["eq1_name"],
                   "quantity": prof["eq1_qty"]},
                  {"equipment_id": d2["eq2"]["id"],
                   "description": prof["eq2_name"],
                   "quantity": prof["eq2_qty"]}]})
    check(f"[{key}] сверка обеих позиций ({prof['eq1_qty']} + {prof['eq2_qty']}) → "
          "MATCHED, конфликтов нет → CHECKED",
          res_matched.get("status") == "CHECKED" and not res_matched.get("conflicts"),
          f"status={res_matched.get('status')}")
    st, _ = api.try_req("POST", f"/as-built/{ab['id']}/transition",
                        {"to_status": "APPROVED"})
    check(f"[{key}] CHECKED → APPROVED → 200 (легальный путь, approved_by сервером)",
          st == 200, f"st={st}")
    ab_now = api.data("GET", f"/as-built-documents/{ab['id']}")
    check(f"[{key}] as-built APPROVED, approved_by/at записаны сервером",
          ab_now.get("status") == "APPROVED" and bool(ab_now.get("approved_by"))
          and bool(ab_now.get("approved_at")),
          f"status={ab_now.get('status')}")
    note_trace("as_built_approved", "as_built_document", ab["id"], chain=key)

    # ACC-T5 (финальная приёмка): ворота D-1 (PKT-2) требуют Work Package в
    # статусе ACCEPTED (приёмка пакета) перед утверждением закрывающего акта —
    # COMPLETED недостаточно. Легальный путь w28: WP COMPLETED → ACCEPTED.
    api.data("POST", f"/work-packages/{wp['id']}/transition", {"to_status": "ACCEPTED"})

    # Акт → Revenue
    act = api.data("POST", "/acts", {"project_id": project_id,
                                     "work_package_id": wp["id"],
                                     "amount": prof["act_amount"]})
    check(f"[{key}] акт DRAFT создан, сумма {prof['act_amount']:,.0f} ₽",
          act.get("status") == "DRAFT", str(act.get("status")))
    st, _ = api.try_req("POST", f"/acts/{act['id']}/transition",
                        {"to_status": "APPROVED"})
    check(f"[{key}] DRAFT → APPROVED напрямую → 422 (машина ACT)", st == 422, f"st={st}")
    api.data("POST", f"/acts/{act['id']}/transition", {"to_status": "SUBMITTED"})
    revs_submitted = act_revenues(api, act["id"])
    check(f"[{key}] Revenue на этапе SUBMITTED НЕ создана (не подтверждено — не выручка)",
          len(revs_submitted) == 0, str(len(revs_submitted)))
    api.data("POST", f"/acts/{act['id']}/transition", {"to_status": "APPROVED"})
    revs = act_revenues(api, act["id"])
    check(f"[{key}] утверждение акта создаёт РОВНО ОДНУ Revenue ACTUAL на "
          f"{prof['revenue']:,.0f} ₽ (source_type=ACT)",
          len(revs) == 1 and revs[0].get("status") == "ACTUAL"
          and abs(float(revs[0].get("amount") or 0) - prof["revenue"]) < 0.01,
          f"n={len(revs)}, {[(r.get('amount'), r.get('status')) for r in revs]}")
    st, _ = api.try_req("POST", f"/acts/{act['id']}/transition",
                        {"to_status": "APPROVED"})
    check(f"[{key}] повторное утверждение акта → 422, дублей Revenue нет",
          st == 422 and len(act_revenues(api, act["id"])) == 1, f"st={st}")
    note_trace("act_approved", "act", act["id"], revenue=1, chain=key)

    # Закрытие: преждевременное — блокировано
    st, body = api.try_req("POST", f"/projects/{project_id}/transition",
                           {"to_status": "COMPLETED"})
    blocker_types = {b.get("type") for b in
                     ((body.get("error") or {}).get("details") or {}).get("blockers", [])
                     or []}
    check(f"[{key}] преждевременное закрытие → 409 со структурными блокерами "
          "(UNSIGNED_DOCUMENT)", st == 409 and "UNSIGNED_DOCUMENT" in blocker_types,
          f"st={st}, blockers={blocker_types}")
    for doc_type in ("CONTRACT", "SPECIFICATION", "ACT", "AS_BUILT"):
        st_d, body_d = upload_project_document(api, project_id, doc_type)
        if st_d != 200:
            check(f"[{key}] документ {doc_type} загружен своей org", False, f"st={st_d}")
            break
    else:
        check(f"[{key}] обязательные документы загружены своей организацией (4 шт)",
              True, "")
    st, _ = api.try_req("POST", f"/projects/{project_id}/transition",
                        {"to_status": "COMPLETED"})
    check(f"[{key}] закрытие после устранения блокеров → 200, проект COMPLETED",
          st == 200, f"st={st}")
    p_now = api.data("GET", f"/projects/{project_id}")
    check(f"[{key}] проект COMPLETED (полная цепочка D-1→D-2→D-4→D-3 завершена)",
          p_now.get("status") == "COMPLETED", p_now.get("status"))
    note_trace("project_completed", "project", project_id, chain=key)
    return {"wp": wp, "inst": inst, "inst2": inst2, "ab": ab, "act": act}


def act_revenues(api, act_id: str) -> list[dict]:
    return [r for r in (api.data("GET", "/revenues?page_size=100") or [])
            if r.get("source_type") == "ACT" and r.get("source_id") == act_id]


def upload_project_document(api, project_id: str, doc_type: str) -> tuple[int, dict]:
    """Обязательный документ проекта через легальный путь /documents/upload."""
    resp = api.http.post(
        "/documents/upload",
        files={"file": (f"{doc_type.lower()}.txt",
                        f"Документ {doc_type} проекта {project_id}".encode("utf-8"),
                        "text/plain")},
        data={"document_type": doc_type, "entity_type": "PROJECT",
              "entity_id": project_id})
    try:
        body = resp.json()
    except Exception:
        body = {}
    return resp.status_code, body


# ============================================================= ФИКСТУРА D-10

def fixture_d10(api, db_path: str) -> dict:
    """Кейс D-10 в НЕИЗМЕНЁННОМ контрольном состоянии (демонстрация объясняет
    расхождение, а не скрывает его)."""
    print("\n▶ D-10. Финансовый конфликт totals заказа — неизменённое контрольное "
          "состояние (объяснение, не исправление)")
    prj = api.data("POST", "/projects",
                   {"name": f"{MARK}Проект D-10: расхождение totals заказа",
                    "planned_revenue": 900_000})
    sup = api.data("POST", "/suppliers", {"name": f"{MARK}ООО «Легаси-Поставка»"})
    eq_a = api.data("POST", "/equipment", {"name": f"{MARK}Блок питания БП-10",
                                           "unit": "шт"})
    eq_b = api.data("POST", "/equipment", {"name": f"{MARK}Реле промежуточное РП",
                                           "unit": "шт"})
    pr = api.data("POST", "/procurement-requests", {"project_id": prj["id"]})
    api.data("POST", f"/procurement-requests/{pr['id']}/items", {
        "equipment_id": eq_a["id"], "quantity": D10_ITEM_A_QTY,
        "planned_price": D10_ITEM_A_PRICE})
    api.data("POST", f"/procurement-requests/{pr['id']}/items", {
        "equipment_id": eq_b["id"], "quantity": D10_ITEM_B_QTY,
        "planned_price": D10_ITEM_B_PRICE})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    po = api.data("POST", f"/procurement-requests/{pr['id']}/place-order", {
        "supplier_id": sup["id"],
        "expected_delivery_date": (dt.date.today() + dt.timedelta(days=12)).isoformat()})
    check(f"заказ D-10 создан согласованной заявкой: Σ позиций "
          f"{D10_ITEMS_TOTAL:,.0f} ₽",
          abs(float(po.get("total") or 0) - D10_ITEMS_TOTAL) < 0.01,
          f"total={po.get('total')}")
    po_items = api.data("GET", f"/purchase-orders/{po['id']}/items")
    item_a = next(i for i in po_items if i.get("equipment_id") == eq_a["id"])

    # Легаси-симуляция (только изолированная БД): заголовок 753 340 при Σ
    # позиций 763 340. Валидация API расхождение новыми данными не позволяет.
    db_exec(db_path, "UPDATE purchase_orders SET total=? WHERE id=?",
            (D10_HEADER_TOTAL, po["id"]))
    api.data("POST", f"/purchase-orders/{po['id']}/transition",
             {"to_status": "CONFIRMED"})

    # API-негатив: контролируемое расхождение через PATCH → 422
    st, body = api.try_req("PATCH", f"/purchase-orders/{po['id']}",
                           {"total": D10_ITEMS_TOTAL - 5_000})
    check("API-защита: PATCH total с расхождением Σ позиций → 422 "
          "(расхождение D-10 — только легаси-данные)",
          st == 422, f"st={st}")

    # Частичная поставка → PARTIALLY_RECEIVED
    dlv = api.data("POST", "/deliveries", {"purchase_order_id": po["id"],
                                           "project_id": prj["id"]})
    api.data("POST", f"/deliveries/{dlv['id']}/receive", {
        "items": [{"purchase_order_item_id": item_a["id"],
                   "equipment_id": eq_a["id"],
                   "description": f"{MARK}Партия 1: БП-10 (1 из 2)",
                   "ordered_quantity": D10_ITEM_A_QTY,
                   "delivered_quantity": D10_DELIVERED_A,
                   "unit_price": D10_ITEM_A_PRICE,
                   "source_document_ref": " накладная №D10-1"}]})
    api.data("POST", f"/deliveries/{dlv['id']}/transition", {"to_status": "INSPECTION"})
    api.data("POST", f"/deliveries/{dlv['id']}/transition",
             {"to_status": "PARTIALLY_ACCEPTED"})
    po_now = api.data("GET", f"/purchase-orders/{po['id']}")
    check("заказ в статусе PARTIALLY_RECEIVED (легальный частичный приём)",
          po_now.get("status") == "PARTIALLY_RECEIVED", po_now.get("status"))

    # Детекция: total-check и канон
    tc = api.data("GET", f"/purchase-orders/{po['id']}/total-check")
    check(f"total-check: расхождение обнаружено, обе суммы "
          f"({D10_HEADER_TOTAL:,.0f} / {D10_ITEMS_TOTAL:,.0f}), знак "
          f"header − items = {D10_DIFFERENCE:,.0f}",
          tc.get("total_mismatch") is True
          and abs(float(tc.get("po_total") or 0) - D10_HEADER_TOTAL) < 0.01
          and abs(float(tc.get("items_total") or 0) - D10_ITEMS_TOTAL) < 0.01
          and abs(float(tc.get("total_difference") or 0) - D10_DIFFERENCE) < 0.01,
          str({k: tc.get(k) for k in ("po_total", "items_total",
                                      "total_difference", "po_status")}))
    m1 = margin_of(api, prj["id"])
    warns = [w for w in (m1.get("warnings") or [])
             if w.get("type") == "PO_TOTAL_MISMATCH"]
    check("канон: ровно одно PO_TOTAL_MISMATCH с обеими суммами и знаковой разницей",
          len(warns) == 1
          and abs(float(warns[0].get("po_total") or 0) - D10_HEADER_TOTAL) < 0.01
          and abs(float(warns[0].get("items_total") or 0) - D10_ITEMS_TOTAL) < 0.01
          and abs(float(warns[0].get("difference") or 0) - D10_DIFFERENCE) < 0.01,
          str(warns))
    check(f"обязательство по Σ позиций (POSITIONS, D-10) = {D10_ITEMS_TOTAL:,.0f} ₽ "
          "— не по заголовку",
          abs(float(m1.get("committed") or 0) - D10_ITEMS_TOTAL) < 0.01,
          f"committed={m1.get('committed')}")
    cost_row = db_rows(db_path, "SELECT amount FROM costs WHERE "
                                "source_type='PURCHASE_ORDER' AND source_id=? AND "
                                "status='COMMITTED'", (po["id"],))
    check(f"производная Cost(COMMITTED) — отдельная запись по po.total = "
          f"{D10_HEADER_TOTAL:,.0f} ₽ (не канон)",
          bool(cost_row) and abs(float(cost_row[0][0]) - D10_HEADER_TOTAL) < 0.01,
          str(cost_row))
    actual_row = db_rows(db_path, "SELECT SUM(c.amount) FROM costs c WHERE "
                                  "c.status='ACTUAL' AND c.source_type='DELIVERY' "
                                  "AND c.project_id=?", (prj["id"],))
    check(f"факт ACTUAL {D10_ACTUAL:,.0f} ₽ (частичная приёмка) не смешивается "
          "с обязательством",
          bool(actual_row) and abs(float(actual_row[0][0] or 0) - D10_ACTUAL) < 0.01,
          str(actual_row))
    m2 = margin_of(api, prj["id"])
    warns2 = [w for w in (m2.get("warnings") or [])
              if w.get("type") == "PO_TOTAL_MISMATCH"]
    check("пересчёт канона стабилен: предупреждение не дублируется (ровно одно)",
          len(warns2) == 1
          and json.dumps(warns2, sort_keys=True) == json.dumps(warns, sort_keys=True),
          f"n={len(warns2)}")
    note_trace("d10_fixture", "purchase_order", po["id"],
               header=D10_HEADER_TOTAL, items=D10_ITEMS_TOTAL,
               status="PARTIALLY_RECEIVED", warning="PO_TOTAL_MISMATCH (активен)")
    return {"project": prj, "po": po, "dlv": dlv, "eq_a": eq_a, "eq_b": eq_b}


# ================================================================== ИЗОЛЯЦИЯ

def isolation_scenes(api_owner, entities: dict) -> None:
    """Негативы межорганизационной изоляции (вызывается в исполняемом пути D-5,
    W2-10B): контур B не видит и не оперирует демо-набором организации A.

    Доказательства:
    - негативные запросы с ВАЛИДНЫМИ идентификаторами набора (не случайные
      отсутствующие ID) → 404 по контракту org-scope;
    - до/после негативов: счётчики таблиц, аудита, событий и уведомлений
      организации A НЕИЗМЕННЫ (отказ не создаёт бизнес-записей и побочных
      эффектов в проверяемой организации);
    - позитив-контроль: штатные операции внутри своей организации работают;
    - собственная запись контура B (RFQ) создаётся В ОРГАНИЗАЦИИ B, org A
      не меняется (security-аудит самого запроса отличён от бизнес-следствий)."""
    print("\n▶ Изоляция: контур B не видит демо-набор и не оперирует им "
          "(негативы с валидными ID + счётчики побочных эффектов)")
    reg2 = register_or_login(api_owner, DEMO_ORGB_EMAIL, DEMO_ORGB_PASSWORD,
                             DEMO_ORGB_ORG)
    api_b = Api(reg2)
    chain_a = entities["chain_a"]
    chain_b = entities["chain_b"]
    org_a = entities["org_id"]

    # Валидные тестовые идентификаторы набора (не случайные отсутствующие ID)
    proj_a = chain_a["main"]["project"]["id"]
    proj_b = chain_b["main"]["project"]["id"]
    conflict_a = chain_a["d4"]["conflict_id"]
    act_a = chain_a["d3"]["act"]["id"]
    d10_po = entities["d10"]["po"]["id"]
    d10_proj = entities["d10"]["project"]["id"]

    wait_worker_idle(MC_DB)
    counts_before = org_counts(MC_DB, org_a)
    svc_before = org_service_counts(MC_DB, org_a)

    checks = [
        ("чужой проект цепочки 1 по id не виден (404)",
         api_b.try_req("GET", f"/projects/{proj_a}")[0] == 404),
        ("чужой проект цепочки 2 по id не виден (404)",
         api_b.try_req("GET", f"/projects/{proj_b}")[0] == 404),
        ("truth чужого проекта не виден (404)",
         api_b.try_req("GET", f"/projects/{proj_a}/truth")[0] == 404),
        ("резолюция чужого конфликта → 404 (без записей)",
         api_b.try_req("POST", f"/projects/{proj_a}/truth/conflicts/{conflict_a}/resolve",
                       {"chosen_source_type": "CONTRACT",
                        "reason": "чужая попытка"})[0] == 404),
        ("чужой акт не виден (404)",
         api_b.try_req("GET", f"/acts/{act_a}")[0] == 404),
        ("total-check чужого заказа D-10 → 404 (расхождение не раскрывается)",
         api_b.try_req("GET", f"/purchase-orders/{d10_po}/total-check")[0] == 404),
        ("канон чужого проекта D-10 → 404",
         api_b.try_req("GET", f"/projects/{d10_proj}/margin")[0] == 404),
    ]
    for name, ok_flag in checks:
        check(name, ok_flag)

    # Побочные эффекты негативов: таблицы/аудит/события/уведомления org A
    wait_worker_idle(MC_DB)
    counts_after = org_counts(MC_DB, org_a)
    svc_after = org_service_counts(MC_DB, org_a)
    check("негативы изоляции не создали записей в демо-организации (счётчики "
          "таблиц до/после идентичны)", counts_before == counts_after,
          str({k: (counts_before.get(k), counts_after.get(k)) for k in counts_before
               if counts_before.get(k) != counts_after.get(k)}))
    check("негативы изоляции не создали аудит/события/уведомлений в демо-"
          "организации (счётчики до/после идентичны)",
          svc_before == svc_after,
          str({k: (svc_before.get(k), svc_after.get(k)) for k in svc_before
               if svc_before.get(k) != svc_after.get(k)}))

    # Позитив-контроль: штатные операции внутри своей организации работают
    st_own, _ = api_owner.try_req("GET", f"/projects/{proj_a}")
    check("позитив-контроль: владелец org A видит свой проект после негативов (200)",
          st_own == 200, f"st={st_own}")

    # Собственная запись контура B пишется В ОРГАНИЗАЦИЮ B; демо-набор не меняется
    st_b = api_b.try_req("POST", "/rfqs", {"title": f"{MARK}Чужой RFQ контура B"})[0]
    wait_worker_idle(MC_DB)
    counts_final = org_counts(MC_DB, org_a)
    svc_final = org_service_counts(MC_DB, org_a)
    check("RFQ контура B создаётся В ЕГО организации (200); демо-набор org A "
          "не меняется",
          st_b == 200 and counts_after == counts_final,
          f"st={st_b}")
    check("успешная операция контура B не добавила аудит/события/уведомлений в "
          "org A (организационная привязка побочных эффектов)",
          svc_after == svc_final,
          str({k: (svc_after.get(k), svc_final.get(k)) for k in svc_after
               if svc_after.get(k) != svc_final.get(k)}))
    st_b_list = api_b.try_req("GET", "/rfqs?page_size=100")
    b_rfq_visible = st_b_list[0] == 200 and any(
        (r.get("title") or "") == f"{MARK}Чужой RFQ контура B"
        for r in (st_b_list[1].get("data") if isinstance(st_b_list[1], dict)
                  else st_b_list[1]) or [])
    check("контур B видит собственный RFQ (позитив-контроль внутри org B)",
          b_rfq_visible, "")


# =================================================================== ВЕРИФИКАЦИЯ

def verify_chain_lineage(api, ch: dict, prof: dict) -> None:
    """Машинно проверяемая таблица lineage цепочки: сквозные связи Lead → RFQ →
    КП → договор → проект → спецификация → заявка → заказ → поставки → работы →
    as-built → акт → выручка → конфликт → решение → снапшоты."""
    key = prof["key"]
    main, d2, d3 = ch["main"], ch["d2"], ch["d3"]
    project_id = main["project"]["id"]

    quote = api.data("GET", f"/quotes/{main['quote']['id']}")
    rfq = api.data("GET", f"/rfqs/{main['rfq']['id']}")
    contract = api.data("GET", f"/contracts/{main['contract']['id']}")
    project = api.data("GET", f"/projects/{project_id}")
    spec = api.data("GET", f"/specifications/{d2['spec']['id']}")
    pr = api.data("GET", f"/procurement-requests/{d2['pr']['id']}")
    po = api.data("GET", f"/purchase-orders/{d2['po']['id']}")
    wp = api.data("GET", f"/work-packages/{d3['wp']['id']}")
    act = api.data("GET", f"/acts/{d3['act']['id']}")

    check(f"[{key}][lineage] КП → RFQ: quote.rfq_id совпадает с созданным RFQ",
          quote.get("rfq_id") == main["rfq"]["id"],
          f"quote.rfq_id={quote.get('rfq_id')}, rfq={main['rfq']['id']}")
    check(f"[{key}][lineage] договор → КП: contract.quote_id совпадает",
          contract.get("quote_id") == main["quote"]["id"],
          f"contract.quote_id={contract.get('quote_id')}")
    check(f"[{key}][lineage] проект → договор/КП/RFQ (три привязки)",
          project.get("contract_id") == main["contract"]["id"]
          and project.get("quote_id") == main["quote"]["id"]
          and project.get("rfq_id") == main["rfq"]["id"],
          str({k: project.get(k) for k in ("contract_id", "quote_id", "rfq_id")}))
    check(f"[{key}][lineage] спецификация → проект",
          (spec.get("project_id") or "") == project_id,
          f"spec.project_id={spec.get('project_id')}")
    check(f"[{key}][lineage] заявка → проект; заказ → заявка",
          (pr.get("project_id") or "") == project_id
          and (po.get("procurement_request_id") or pr.get("id")) == d2["pr"]["id"],
          f"pr.project_id={pr.get('project_id')}, po.pr={po.get('procurement_request_id')}")
    check(f"[{key}][lineage] работы → проект",
          (wp.get("project_id") or "") == project_id,
          f"wp.project_id={wp.get('project_id')}")
    check(f"[{key}][lineage] акт → проект и work_package",
          (act.get("project_id") or "") == project_id
          and act.get("work_package_id") == d3["wp"]["id"],
          f"act.project_id={act.get('project_id')}, wp={act.get('work_package_id')}")
    revs = act_revenues(api, d3["act"]["id"])
    check(f"[{key}][lineage] выручка привязана к акту своего проекта (source=ACT, "
          "ровно одна)",
          len(revs) == 1 and revs[0].get("source_id") == d3["act"]["id"],
          f"n={len(revs)}")

    dlvs = api.data("GET", f"/deliveries?page_size=100") or []
    po_dlvs = [d for d in dlvs if d.get("purchase_order_id") == d2["po"]["id"]]
    check(f"[{key}][lineage] обе поставки привязаны к заказу своей цепочки "
          "(ровно 2)",
          len(po_dlvs) == 2, f"n={len(po_dlvs)}")

    # Конфликт: evidence обеих сторон указывает на объекты ЭТОЙ цепочки
    conflicts = api.data("GET", f"/projects/{project_id}/truth").get("conflicts") or []
    ok_ev = False
    if conflicts:
        sa, sb = conflicts[0].get("source_a") or {}, conflicts[0].get("source_b") or {}
        spec_side = sa if sa.get("source_type") == "APPROVED_SPECIFICATION" else sb
        contract_side = sa if sa.get("source_type") == "CONTRACT" else sb
        ok_ev = ((spec_side.get("evidence") or {}).get("specification_id")
                 == d2["spec"]["id"]
                 and (contract_side.get("evidence") or {}).get("contract_id")
                 == main["contract"]["id"]
                 and conflicts[0].get("conflict_id") == ch["d4"]["conflict_id"])
    check(f"[{key}][lineage] конфликт привязан к спецификации и договору ЭТОЙ "
          "цепочки (evidence)",
          ok_ev, str(conflicts[0].get("conflict_id") if conflicts else None))

    # Снапшоты этой цепочки: v1 UNRESOLVED → v2 RESOLVED_BY_USER
    snaps = (api.data("GET", f"/projects/{project_id}/truth/snapshots")
             or {}).get("snapshots") or []
    check(f"[{key}][lineage] снапшоты цепочки: v1 UNRESOLVED → v2 "
          "RESOLVED_BY_USER (fingerprint различны)",
          len(snaps) == 2
          and (snaps[1]["summary"].get("conflicts") or [{}])[0]
              .get("resolution_status") == "UNRESOLVED"
          and (snaps[0]["summary"].get("conflicts") or [{}])[0]
              .get("resolution_status") == "RESOLVED_BY_USER"
          and snaps[0]["fingerprint"] != snaps[1]["fingerprint"],
          f"n={len(snaps)}")


def lineage_table(ch: dict, prof: dict) -> list[dict]:
    """Таблица lineage цепочки для артефакта следа (машинно читаемая)."""
    main = ch["main"]
    d2 = ch["d2"]
    d4 = ch["d4"]
    d3 = ch["d3"]
    rows = [
        ("D-1", "lead", main["lead"]["id"]),
        ("D-1", "client", main["client"]["id"]),
        ("D-1", "rfq", main["rfq"]["id"]),
        ("D-1", "quote", main["quote"]["id"]),
        ("D-1", "contract", main["contract"]["id"]),
        ("D-1", "project", main["project"]["id"]),
        ("D-2", "specification", d2["spec"]["id"]),
        ("D-2", "specification_version", d2["version"]["version_id"]),
        ("D-2", "procurement_request", d2["pr"]["id"]),
        ("D-2", "purchase_order", d2["po"]["id"]),
        ("D-2", "delivery_1_partial", d2["dlv1"]["id"]),
        ("D-2", "delivery_2_closing", d2["dlv2"]["id"]),
        ("D-4", "truth_conflict", d4["conflict_id"]),
        ("D-4", "truth_snapshot_v1", d4["snapshot_v1"]),
        ("D-4", "truth_snapshot_v2_resolution", d4["snapshot_v2"]),
        ("D-3", "work_package", d3["wp"]["id"]),
        ("D-3", "installed_eq1", d3["inst"]["id"]),
        ("D-3", "installed_eq2", d3["inst2"]["id"]),
        ("D-3", "as_built", d3["ab"]["id"]),
        ("D-3", "act", d3["act"]["id"]),
    ]
    return [{"stage": s, "entity": e, "id": i}
            for (s, e, i) in rows]


def verify_set(api, entities: dict) -> int:
    """Машинно проверяемые контрольные результаты по реальным ответам API,
    состояниям БД, аудитам и событиям. Возвращает число провалов."""
    print("\n" + "=" * 76)
    print("КОНТРОЛЬНЫЕ ПРОВЕРКИ ЭТАЛОННОГО НАБОРА (verify)")
    print("=" * 76)
    db_path = MC_DB

    for ch_key in ("chain_a", "chain_b"):
        ch = entities[ch_key]
        prof = ch["profile"]
        key = prof["key"]
        main_id = ch["main"]["project"]["id"]

        # --- Полоса согласования (реальные данные согласования из БД) ---
        ap_row = db_rows(db_path, "SELECT payload FROM approval_requests WHERE "
                                  "entity_id=? ORDER BY created_at",
                         (ch["main"]["quote"]["id"],))
        ap_payload = json.loads(ap_row[0][0]) if ap_row and ap_row[0][0] else {}
        check(f"[{key}] D-1: согласование зафиксировало полосу "
              f"{prof['margin_band']} и маржу {prof['margin_percent']:.2f}%",
              ap_payload.get("band") == prof["margin_band"]
              and abs(float(ap_payload.get("margin_percent") or 0)
                      - prof["margin_percent"]) < 0.01,
              f"band={ap_payload.get('band')}, margin={ap_payload.get('margin_percent')}")

        # --- D-1: коммерческая цепочка в согласованных состояниях ---
        q = api.data("GET", f"/quotes/{ch['main']['quote']['id']}")
        r = api.data("GET", f"/rfqs/{ch['main']['rfq']['id']}")
        c = api.data("GET", f"/contracts/{ch['main']['contract']['id']}")
        p = api.data("GET", f"/projects/{main_id}")
        check(f"[{key}] D-1: КП WON → RFQ WON → договор SIGNED → проект COMPLETED "
              "(полная цепочка в финальных состояниях)",
              q.get("status") == "WON" and r.get("status") == "WON"
              and c.get("status") == "SIGNED" and p.get("status") == "COMPLETED",
              f"quote={q.get('status')}, rfq={r.get('status')}, "
              f"contract={c.get('status')}, project={p.get('status')}")
        won_path = db_rows(db_path, "SELECT payload FROM events WHERE "
                                    "event_type='RFQ_STATUS_CHANGED' AND entity_id=? "
                                    "ORDER BY created_at",
                           (ch["main"]["rfq"]["id"],))
        sync_path = []
        for (payload,) in won_path:
            try:
                e = json.loads(payload or "{}")
                if e.get("via") == "quote_won_sync":
                    sync_path.append((e.get("from"), e.get("to")))
            except Exception:
                pass
        check(f"[{key}] D-1: след синхронизации WON — ровно 2 перехода по машине "
              "(без дублей)",
              sync_path == [("QUOTATION", "NEGOTIATION"), ("NEGOTIATION", "WON")],
              str(sync_path))

        # --- D-2: прослеживаемость, недопоставка, приёмка, финансы ---
        po_id = ch["d2"]["po"]["id"]
        spec_item_1 = next((i for i in (ch["d2"].get("spec_items") or [])
                            if abs(float(i.get("quantity") or 0)
                                   - prof["eq1_qty"]) < 0.01),
                           (ch["d2"].get("spec_items") or [{}])[0])
        spec_item_id = spec_item_1.get("id", "")
        lineage_po = db_count(db_path, "SELECT COUNT(*) FROM purchase_order_items WHERE "
                                       "purchase_order_id=? AND specification_item_id=?",
                              (po_id, spec_item_id))
        lineage_dlv = db_count(db_path, "SELECT COUNT(*) FROM delivery_items di "
                                        "JOIN purchase_order_items pi "
                                        "ON pi.id=di.purchase_order_item_id "
                                        "WHERE pi.purchase_order_id=? AND "
                                        "di.specification_item_id=?", (po_id, spec_item_id))
        check(f"[{key}] D-2: lineage SPEC→PO→DELIVERY непустой (po_items и "
              "delivery_items несут specification_item_id)",
              lineage_po >= 1 and lineage_dlv >= 1, f"po={lineage_po}, dlv={lineage_dlv}")
        tr = api.data("GET", f"/specification-items/{spec_item_id}/supply-trace")
        check(f"[{key}] D-2: трассировка требование→исполнение: link_basis CONFIRMED, "
              "без UNCONFIRMED",
              tr.get("link_basis") == "CONFIRMED", str(tr.get("link_basis")))
        check(f"[{key}] D-2: ordered/delivered/accepted сходятся "
              f"({prof['eq1_qty']:.0f} после двух поставок), remaining=0, "
              "в трассировке обе поставки",
              abs(float(tr["ordered"]["total"]) - prof["eq1_qty"]) < 0.01
              and abs(float(tr["delivered"]["total"]) - prof["eq1_qty"]) < 0.01
              and abs(float(tr["accepted"]["total"]) - prof["eq1_qty"]) < 0.01
              and abs(float(tr.get("remaining_to_deliver") or 0)) < 0.01
              and len(tr.get("deliveries") or []) == 2,
              f"ordered={tr['ordered']['total']}, delivered={tr['delivered']['total']}, "
              f"accepted={tr['accepted']['total']}, "
              f"deliveries={len(tr.get('deliveries') or [])}")
        po_now = api.data("GET", f"/purchase-orders/{po_id}")
        check(f"[{key}] D-2: заказ RECEIVED (полный приём)",
              po_now.get("status") == "RECEIVED", po_now.get("status"))
        sh_open = [s for s in (api.data("GET", "/shortages") or [])
                   if s.get("purchase_order_id") == po_id]
        sh_status_db = db_rows(db_path, "SELECT status FROM shortages WHERE "
                                        "purchase_order_id=?", (po_id,))
        check(f"[{key}] D-2: недопоставка закрыта пересчётом (CLOSED в БД; из "
              "открытого списка исчезла по контракту §19)",
              bool(sh_status_db) and sh_status_db[0][0] == "CLOSED" and not sh_open,
              f"db={sh_status_db}, visible={len(sh_open)}")
        committed = db_rows(db_path, "SELECT amount FROM costs WHERE status='COMMITTED' "
                                     "AND source_type='PURCHASE_ORDER' AND source_id=?",
                            (po_id,))
        check(f"[{key}] D-2: COMMITTED {prof['po_total']:,.0f} ₽ (по позициям заказа)",
              len(committed) == 1 and abs(float(committed[0][0]) - prof["po_total"]) < 0.01,
              str(committed))
        actual_sum = db_rows(db_path, "SELECT SUM(c.amount) FROM costs c "
                                      "JOIN delivery_items di ON di.id=c.source_id "
                                      "WHERE c.status='ACTUAL' AND c.source_type='DELIVERY' "
                                      "AND di.delivery_id IN (?,?)",
                             (ch["d2"]["dlv1"]["id"], ch["d2"]["dlv2"]["id"]))[0][0]
        check(f"[{key}] D-2: ACTUAL суммарно {prof['actual_total']:,.0f} ₽ (только "
              "принятые количества)",
              abs(float(actual_sum or 0) - prof["actual_total"]) < 0.01,
              f"actual={actual_sum}")
        # Событийный пересчёт: job DEMAND_RECALC проекта цепочки выполнена
        # воркером (дедуп/батчинг событий — деталь реализации, контракт —
        # факт пересчёта по проекту; ручной вызов API не используется).
        recalc_chain = db_count(db_path, "SELECT COUNT(*) FROM jobs WHERE "
                                         "job_type='DEMAND_RECALC' AND status='COMPLETED' "
                                         "AND idempotency_key=?",
                                (f"demand-recalc:{main_id}",))
        check(f"[{key}] D-2: событийный пересчёт выполнен воркером (DEMAND_RECALC "
              "COMPLETED ≥ 1 по проекту цепочки, без ручного вызова API)",
              recalc_chain >= 1, f"completed={recalc_chain}")

        # --- D-4: резолюция, снапшоты, аудит, канон ---
        conflicts = api.data("GET", f"/projects/{main_id}/truth").get("conflicts") or []
        cid = ch["d4"]["conflict_id"]
        side_values = set()
        if conflicts:
            side_values = {round(float(conflicts[0]["source_a"]["value"]), 2),
                           round(float(conflicts[0]["source_b"]["value"]), 2)}
        check(f"[{key}] D-4: конфликт в состоянии RESOLVED_BY_USER; обе стороны не "
              "искажены",
              len(conflicts) == 1 and conflicts[0]["conflict_id"] == cid
              and conflicts[0]["resolution_status"] == "RESOLVED_BY_USER"
              and side_values == {round(prof["contract_value"], 2),
                                  round(prof["spec_value"], 2)},
              f"status={conflicts[0].get('resolution_status') if conflicts else None}, "
              f"values={side_values}")
        res_count_chain = db_count(db_path, "SELECT COUNT(*) FROM "
                                            "project_truth_conflict_resolutions "
                                            "WHERE organization_id=?",
                                   (entities["org_id"],))
        check(f"[{key}] D-4: решение цепочки присутствует (решений в организации "
              f"ровно 2 — по одному на цепочку)", res_count_chain == 2,
              f"n={res_count_chain}")
        canon_src = (BACKEND_DIR / "app" / "services" / "finance_canon.py").read_text(
            encoding="utf-8")
        check(f"[{key}] D-4/В8: в коде канона нет чтения RESOLVED_BY_USER "
              "(финансовое разрешение не меняет канон без подтверждённого правила)",
              "RESOLVED_BY_USER" not in canon_src, "")

        # --- D-3: Revenue ровно одна, закрытие, канон ---
        revs = act_revenues(api, ch["d3"]["act"]["id"])
        check(f"[{key}] D-3: Revenue ровно одна на {prof['revenue']:,.0f} ₽ "
              "(ACTUAL, source=ACT)",
              len(revs) == 1 and revs[0].get("status") == "ACTUAL"
              and abs(float(revs[0].get("amount") or 0) - prof["revenue"]) < 0.01,
              f"n={len(revs)}")
        summary = api.data("GET", f"/projects/{main_id}/finance-summary")
        recognized = float(((summary.get("actual") or {}).get("revenue")) or 0)
        check(f"[{key}] D-3: канон recognized = {prof['revenue']:,.0f} ₽ (признанная "
              "выручка акта)",
              abs(recognized - prof["revenue"]) < 0.01, f"recognized={recognized}")
        m = margin_of(api, main_id)
        check(f"[{key}] D-3: канон ACTUAL {prof['actual_total']:,.0f} ₽ / факт-маржа "
              f"{prof['margin_actual']:,.0f} ₽",
              abs(float(m.get("actual_cost") or 0) - prof["actual_total"]) < 0.01
              and abs(float((m.get("actual_margin") or {}).get("amount") or 0)
                      - prof["margin_actual"]) < 0.01,
              f"actual_cost={m.get('actual_cost')}, "
              f"actual_margin={(m.get('actual_margin') or {}).get('amount')}")

        # --- Машинная таблица lineage цепочки ---
        verify_chain_lineage(api, ch, prof)

    # --- Независимость цепочек: собственные сущности, а не подмена связей ---
    ids: dict[str, dict[str, str]] = {}
    for ch_key in ("chain_a", "chain_b"):
        ch = entities[ch_key]
        ids[ch_key] = {
            "project": ch["main"]["project"]["id"],
            "rfq": ch["main"]["rfq"]["id"],
            "quote": ch["main"]["quote"]["id"],
            "contract": ch["main"]["contract"]["id"],
            "spec": ch["d2"]["spec"]["id"],
            "pr": ch["d2"]["pr"]["id"],
            "po": ch["d2"]["po"]["id"],
            "act": ch["d3"]["act"]["id"],
            "conflict": ch["d4"]["conflict_id"],
        }
    ids["d10"] = {"project": entities["d10"]["project"]["id"],
                  "po": entities["d10"]["po"]["id"]}
    shared_cats = ("project", "rfq", "quote", "contract", "spec", "pr", "po",
                   "act", "conflict")
    disjoint_ok = all(
        ids["chain_a"].get(cat) != ids["chain_b"].get(cat)
        for cat in shared_cats if ids["chain_a"].get(cat) and ids["chain_b"].get(cat)
    )
    check("независимость цепочек: ID проектов/RFQ/КП/договоров/спецификаций/заявок/"
          "заказов/актов/конфликтов цепочек 1 и 2 попарно различны",
          disjoint_ok, "")
    check("независимость цепочек: у каждой цепочки собственные проект и заказ, "
          "не совпадающие с D-10",
          ids["chain_a"]["project"] != ids["d10"]["project"]
          and ids["chain_b"]["project"] != ids["d10"]["project"]
          and ids["chain_a"]["po"] != ids["d10"]["po"]
          and ids["chain_b"]["po"] != ids["d10"]["po"], "")
    check("независимость цепочек: суммы цепочек различны (КП 1 000 000 / 1 035 000; "
          "PO 700 000 / 670 000; акты 800 000 / 950 000)",
          CHAIN_A["quote_total"] != CHAIN_B["quote_total"]
          and CHAIN_A["po_total"] != CHAIN_B["po_total"]
          and CHAIN_A["act_amount"] != CHAIN_B["act_amount"], "")

    # --- Состав набора: ровно ожидаемые сущности (в демо-организации) ---
    counts = org_counts(db_path, entities["org_id"])
    for table, want in EXPECTED_SET.items():
        check(f"состав набора: {table} = {want}", counts.get(table) == want,
              f"факт={counts.get(table)}")
    costs_committed = db_count(db_path, "SELECT COUNT(*) FROM costs WHERE "
                                         "organization_id=? AND status='COMMITTED'",
                               (entities["org_id"],))
    costs_actual = db_count(db_path, "SELECT COUNT(*) FROM costs WHERE "
                                     "organization_id=? AND status='ACTUAL'",
                            (entities["org_id"],))
    check(f"состав набора: costs COMMITTED = {EXPECTED_COSTS['COMMITTED']} (по заказу "
          "на каждый PO)",
          costs_committed == EXPECTED_COSTS["COMMITTED"], f"факт={costs_committed}")
    check(f"состав набора: costs ACTUAL = {EXPECTED_COSTS['ACTUAL']} (строки приёмки: "
          "3+3 цепочки, 1 D-10)",
          costs_actual == EXPECTED_COSTS["ACTUAL"], f"факт={costs_actual}")
    demo_users = api.data("GET", "/users?page_size=100") or []
    demo_users = demo_users if isinstance(demo_users, list) else (demo_users or {}).get("items") or []
    check("состав набора: пользователи демо-организации = 2 (owner + SALES_MANAGER)",
          len(demo_users) == 2, f"факт={len(demo_users)}")

    # --- D-10: неизменённое контрольное состояние ---
    d10_po = api.data("GET", f"/purchase-orders/{entities['d10']['po']['id']}")
    check(f"D-10: заказ НЕИЗМЕНЁН: total {D10_HEADER_TOTAL:,.0f}, статус "
          f"PARTIALLY_RECEIVED, расхождение объясняется, а не исправляется",
          abs(float(d10_po.get("total") or 0) - D10_HEADER_TOTAL) < 0.01
          and d10_po.get("status") == "PARTIALLY_RECEIVED",
          f"total={d10_po.get('total')}, status={d10_po.get('status')}")
    m10 = margin_of(api, entities["d10"]["project"]["id"])
    warns10 = [w for w in (m10.get("warnings") or [])
               if w.get("type") == "PO_TOTAL_MISMATCH"]
    check(f"D-10: предупреждение PO_TOTAL_MISMATCH активно "
          f"({D10_HEADER_TOTAL:,.0f} vs {D10_ITEMS_TOTAL:,.0f}, "
          f"{D10_DIFFERENCE:,.0f})",
          len(warns10) == 1
          and abs(float(warns10[0].get("difference") or 0) - D10_DIFFERENCE) < 0.01,
          str(warns10))
    check(f"D-10: обязательство {D10_ITEMS_TOTAL:,.0f} ₽ (POSITIONS) / "
          f"Cost(COMMITTED) {D10_HEADER_TOTAL:,.0f} ₽ / ACTUAL {D10_ACTUAL:,.0f} ₽",
          abs(float(m10.get("committed") or 0) - D10_ITEMS_TOTAL) < 0.01,
          f"committed={m10.get('committed')}")

    # --- Гигиена и канонический контроль ---
    failed_outbox = db_count(db_path, "SELECT COUNT(*) FROM outbox_events WHERE "
                                      "status='FAILED'")
    failed_jobs = db_count(db_path, "SELECT COUNT(*) FROM jobs WHERE status='FAILED'")
    check("гигиена: 0 FAILED в outbox/jobs изолированного контура",
          failed_outbox == 0 and failed_jobs == 0,
          f"outbox={failed_outbox}, jobs={failed_jobs}")
    live = BACKEND_DIR / "data" / "modulcontrol.db"
    if live.exists():
        rows = db_rows(str(live), "SELECT total, status FROM purchase_orders "
                                  "WHERE number='PO-2025-0192'")
        items_sum = db_rows(str(live), "SELECT SUM(unit_price*quantity) FROM "
                                       "purchase_order_items WHERE purchase_order_id="
                                       "(SELECT id FROM purchase_orders WHERE "
                                       "number='PO-2025-0192')")
        check("канонический PO-2025-0192 рабочей БД (только чтение): 753 340 / "
              "PARTIALLY_RECEIVED / Σ позиций 763 340 — не изменялся",
              bool(rows) and abs(float(rows[0][0]) - 753_340.0) < 0.01
              and rows[0][1] == "PARTIALLY_RECEIVED"
              and abs(float(items_sum[0][0] or 0) - 763_340.0) < 0.01,
              f"{rows} {items_sum}")
    else:
        check("канонический контроль PO-2025-0192 пропущен (ro-копия БД "
              "отсутствует в рабочем дереве)", False,
              "data/modulcontrol.db не найден — восстановите по отчёту W2-2 §Г")
    return len(failures)


# ============================================================== ИДЕМПОТЕНТНОСТЬ

def idempotence_check(api, org_id: str) -> bool:
    """Повторный create по существующему набору: 0 новых записей, без дублей
    финансовых/аудиторских следствий."""
    print("\n▶ Идемпотентность: повторное создание по существующему набору")
    state = detection_state(api)
    check("набор опознан как полный (полный → skip)", state == "complete",
          f"state={state}")
    before = org_counts(MC_DB, org_id)
    rev_before = db_count(MC_DB, "SELECT COUNT(*) FROM revenues")
    res_before = db_count(MC_DB, "SELECT COUNT(*) FROM "
                                 "project_truth_conflict_resolutions")
    snap_before = db_count(MC_DB, "SELECT COUNT(*) FROM project_truth_snapshots")
    LEDGER["recreate_attempts"] += 1
    created = create_set(api, MC_DB)
    after = org_counts(MC_DB, org_id)
    rev_after = db_count(MC_DB, "SELECT COUNT(*) FROM revenues")
    res_after = db_count(MC_DB, "SELECT COUNT(*) FROM "
                                "project_truth_conflict_resolutions")
    snap_after = db_count(MC_DB, "SELECT COUNT(*) FROM project_truth_snapshots")
    check("повторное создание не дублирует ни одной сущности (счётчики "
          "таблиц идентичны)", before == after,
          str({k: (before.get(k), after.get(k)) for k in before
               if before.get(k) != after.get(k)}))
    check("повторное создание не создаёт Revenue/решений/снимков",
          rev_before == rev_after and res_before == res_after
          and snap_before == snap_after,
          f"revenues={rev_before}→{rev_after}, resolutions={res_before}→{res_after}, "
          f"snapshots={snap_before}→{snap_after}")
    return created == "exists"


# ===================================================================== CREATE

def create_chain(api, db_path: str, prof: dict) -> dict:
    """Создание ОДНОЙ полной цепочки D-1→D-2→D-4→D-3 по профилю (собственные
    сущности, суммы, полоса согласования; только проектные сервисы и валидные
    переходы машин)."""
    print(f"\n{'=' * 76}\n=== {prof['label']} — полная цепочка D-1→D-2→D-4→D-3\n{'=' * 76}")
    main = chain_d1(api, prof)
    d2 = chain_d2(api, main["project"]["id"], prof)
    d4 = chain_d4(api, main, d2, prof)
    d3 = chain_d3(api, main, d2, prof)
    return {"profile": prof, "main": main, "d2": d2, "d4": d4, "d3": d3}


def create_set(api, db_path: str) -> str | dict:
    """Создание эталонного набора: ДВЕ полные цепочки + фикстура D-10.
    Возвращает 'created' | 'exists' | 'partial' | dict (сущности)."""
    state = detection_state(api)
    if state == "complete":
        skip("эталонный набор D5-REF уже существует — создание пропущено "
             "(идемпотентность; доказательство отсутствия записей — счётчики "
             "в idempotence_check)",
             "набор опознан как полный (detection_state=complete)")
        return "exists"
    if state == "partial":
        raise RuntimeError(
            "обнаружен ЧАСТИЧНЫЙ демо-набор (маркеры D5-REF неполны) — "
            "достройка запрещена во избежание дублей; восстановление: свежая "
            "изолированная БД (run_isolated.py создаёт её автоматически)")
    print("    Создание эталонного набора D5-REF: 2 полные цепочки + D-10 "
          "(детерминированные имена и числа)")
    chain_a = create_chain(api, db_path, CHAIN_A)
    chain_b = create_chain(api, db_path, CHAIN_B)
    d10 = fixture_d10(api, db_path)
    return {
        "org_id": org_id_of(api),
        "chain_a": chain_a, "chain_b": chain_b, "d10": d10,
    }


# ======================================================================== CLI

class _Tee:
    """Трой stdout/stderr в первичный лог прогона (tests/artifacts, вне git)."""

    def __init__(self, *streams) -> None:
        self.streams = streams

    def write(self, s: str) -> int:
        for st in self.streams:
            try:
                st.write(s)
            except Exception:
                pass
        return len(s)

    def flush(self) -> None:
        for st in self.streams:
            try:
                st.flush()
            except Exception:
                pass


def start_log_tee(mode: str):
    """Первичный лог прогона: tests/artifacts/demo_d5_logs/<tool>_<mode>_<stamp>.log.
    Секреты/токены не печатаются ни одним путём инструмента — в лог не попадают."""
    artifacts = BACKEND_DIR / "tests" / "artifacts" / "demo_d5_logs"
    try:
        artifacts.mkdir(parents=True, exist_ok=True)
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        path = artifacts / f"demo_reference_d5_{mode}_{stamp}.log"
        fh = open(path, "w", encoding="utf-8")
        sys.stdout = _Tee(sys.stdout, fh)
        sys.stderr = _Tee(sys.stderr, fh)
        return fh, str(path)
    except OSError:
        return None, None


def artifacts_dump(summary: dict) -> str | None:
    """Артефакт следа набора (plan/lineage/trace/summary/failures) — вне git
    (tests/artifacts)."""
    artifacts = BACKEND_DIR / "tests" / "artifacts"
    try:
        artifacts.mkdir(parents=True, exist_ok=True)
        path = artifacts / f"demo_reference_d5_trace_{dt.datetime.now():%Y%m%d-%H%M%S}.json"
        entities = getattr(artifacts_dump, "_entities", None) or {}
        lineage = {}
        for ch_key in ("chain_a", "chain_b"):
            ch = entities.get(ch_key)
            if ch:
                lineage[ch_key] = lineage_table(ch, ch["profile"])
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"plan": plan_lines(), "chain": trace,
                       "lineage": lineage,
                       "summary": summary,
                       "failures": failures}, fh, ensure_ascii=False, indent=2)
        return str(path)
    except OSError:
        return None


def restore_entities(api) -> dict:
    """Восстановление ссылок набора по детерминированным именам (для --verify
    против живущего контура, созданного ранее): обе цепочки + D-10."""
    projects = api.data("GET", "/projects?page_size=100") or []
    proj_a = next((p for p in projects if "модульный щит" in str(p.get("name") or "")), {})
    proj_b = next((p for p in projects if "дизель-генератор" in str(p.get("name") or "")), {})
    d10 = next((p for p in projects if "D-10" in str(p.get("name") or "")), {})
    quotes = api.data("GET", "/quotes?page_size=100") or []

    def _quote_for(proj: dict) -> dict:
        # СТРОГАЯ привязка: только quote_id проекта (без fallback по маркеру —
        # иначе вторая цепочка может вернуть чужой КП, оба начинаются с D5-REF).
        return next((q for q in quotes
                     if q.get("id") == proj.get("quote_id")), {})

    contracts = api.data("GET", "/contracts?page_size=100") or []

    def _contract_for(proj: dict, quote: dict) -> dict:
        return next((c for c in contracts
                     if c.get("quote_id") == quote.get("id")
                     and c.get("status") == "SIGNED"), {})

    rfqs = api.data("GET", "/rfqs?page_size=100") or []

    def _rfq_for(proj: dict) -> dict:
        # СТРОГАЯ привязка: только rfq_id проекта (без fallback по маркеру).
        return next((r for r in rfqs if r.get("id") == proj.get("rfq_id")), {})

    pos = api.data("GET", "/purchase-orders?page_size=100") or []

    def _po_for(proj: dict, total: float) -> dict:
        return next((p for p in pos if p.get("project_id") == proj.get("id")
                     and abs(float(p.get("total") or 0) - total) < 0.01), {})

    def _chain(prof: dict, proj: dict, po_total: float) -> dict:
        quote = _quote_for(proj)
        contract = _contract_for(proj, quote)
        rfq = _rfq_for(proj)
        po_main = _po_for(proj, po_total)
        dlvs = api.data("GET", "/deliveries?page_size=100") or []
        dlv_main = [d for d in dlvs if d.get("purchase_order_id") == po_main.get("id")]
        acts = api.data("GET", "/acts?page_size=100") or []
        act = next((a for a in acts if a.get("project_id") == proj.get("id")), {})
        wps = api.data("GET", "/work-packages?page_size=100") or []
        wp = next((w for w in wps if w.get("project_id") == proj.get("id")), {})
        # Позиции спецификации — из достоверного lineage БД (spec→PO)
        si_rows = db_rows(MC_DB, "SELECT pi.specification_item_id, si.quantity "
                                 "FROM purchase_order_items pi "
                                 "LEFT JOIN specification_items si "
                                 "ON si.id=pi.specification_item_id "
                                 "WHERE pi.purchase_order_id=? "
                                 "AND pi.specification_item_id IS NOT NULL",
                          (po_main.get("id"),))
        spec_items = [{"id": r[0], "quantity": float(r[1] or 0)} for r in si_rows]
        spec_id = ""
        if spec_items:
            row = db_rows(MC_DB, "SELECT v.specification_id FROM specification_items si "
                                 "JOIN specification_versions v "
                                 "ON v.id=si.specification_version_id "
                                 "WHERE si.id=?", (spec_items[0]["id"],))
            spec_id = (row[0][0] if row else "") or ""
        conflict = (api.data("GET", f"/projects/{proj.get('id')}/truth")
                    or {}).get("conflicts") or [{}]
        return {
            "profile": prof,
            "main": {"project": proj, "contract": contract, "quote": quote, "rfq": rfq},
            "d2": {"po": po_main, "spec": {"id": spec_id},
                   "spec_items": spec_items,
                   "pr": {"id": po_main.get("procurement_request_id", "")},
                   "dlv1": dlv_main[0] if dlv_main else {},
                   "dlv2": dlv_main[1] if len(dlv_main) > 1 else {}},
            "d3": {"act": act, "wp": wp},
            "d4": {"conflict_id": (conflict[0] or {}).get("conflict_id", "")},
        }

    po_d10 = next((p for p in pos if p.get("project_id") == d10.get("id")
                   and abs(float(p.get("total") or 0) - D10_HEADER_TOTAL) < 0.01), {})
    return {
        "org_id": org_id_of(api),
        "chain_a": _chain(CHAIN_A, proj_a, CHAIN_A["po_total"]),
        "chain_b": _chain(CHAIN_B, proj_b, CHAIN_B["po_total"]),
        "d10": {"project": d10, "po": po_d10},
    }


def main() -> int:
    global MC_BASE, MC_DB
    parser = argparse.ArgumentParser(
        description="D-5: эталонный демонстрационный набор MODULCONTROL "
                    "(2 полные цепочки D-1…D-4 + D-10)")
    g = parser.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true", help="план без записи")
    g.add_argument("--create", action="store_true", help="создание (идемпотентно)")
    g.add_argument("--verify", action="store_true", help="контрольные проверки")
    g.add_argument("--idempotence", action="store_true",
                   help="повтор-проверка дублей")
    g.add_argument("--serve", action="store_true",
                   help="создать набор и держать изолированный контур живым")
    args = parser.parse_args()
    mode = next((k for k in ("dry_run", "create", "verify", "idempotence", "serve")
                 if getattr(args, k)), None)
    ledger_mode = mode or "full"  # прогон без аргументов (run_isolated) = полный

    print("D-5 ЭТАЛОННЫЙ ДЕМОНСТРАЦИОННЫЙ НАБОР MODULCONTROL (2 полные цепочки "
          "D-1…D-4 + D-10)")
    print("Изоляция: живой backend :3010, рабочая БД и постоянная SMOKE-организация "
          "не используются")

    if mode == "dry_run":
        print("\nПЛАН СОЗДАНИЯ (dry-run — записи не выполняются):")
        for line in plan_lines():
            print(f"  • {line}")
        if MC_BASE:
            print(f"\nКонтур: {MC_BASE} — задан; dry-run записи не выполняет")
        else:
            print("\nКонтур не задан (standalone): dry-run не требует запуска "
                  "backend; запуск создания — --create или run_isolated.py")
        return 0

    ledger_fh, log_path = start_log_tee(ledger_mode)
    build_summary._started = dt.datetime.now(dt.timezone.utc).isoformat()  # noqa: SLF001
    ledger_reset()
    exit_code = 1
    trace_path = None
    # Защитный барьер smoke_common требует заданный MC_SMOKE_BASE ДО импорта:
    # в standalone-режиме сначала поднимаем изолированный контур (он задаёт
    # MC_SMOKE_BASE/MC_DB_PATH), затем импортируем Api.
    mc_cm = None
    exc_happened = False
    try:
        if MC_BASE and MC_DB:
            context_name = f"внешний изолированный контур ({MC_BASE})"
        else:
            from isolated_backend import isolated_backend  # noqa: PLC0415
            mc_cm = isolated_backend(keep=False)
            mc = mc_cm.__enter__()
            MC_BASE, MC_DB = mc.base, mc.db_path
            os.environ["MC_SMOKE_BASE"] = mc.base
            os.environ["MC_DB_PATH"] = mc.db_path
            context_name = f"standalone изолированный контур (БД {mc.db_path})"
        print(f"Контур: {context_name}")

        from smoke_common import Api as _Api  # noqa: PLC0415
        globals()["Api"] = _Api

        api = _Api()
        token = register_or_login(api, DEMO_EMAIL, DEMO_PASSWORD, DEMO_ORG)
        api.http.headers["Authorization"] = f"Bearer {token}"

        if mode == "verify":
            entities = restore_entities(api)
            verify_set(api, entities)
            isolation_scenes(api, entities)
        elif mode == "idempotence":
            org_id = org_id_of(api)
            idempotence_check(api, org_id)
        else:  # create | serve | полный прогон (run_isolated)
            org_id = org_id_of(api)
            result = create_set(api, MC_DB)
            entities = restore_entities(api) if result == "exists" else result
            entities["org_id"] = entities.get("org_id") or org_id
            if mode in (None, "serve"):
                idempotence_check(api, org_id)
                verify_set(api, entities)
                isolation_scenes(api, entities)
            artifacts_dump._entities = entities  # noqa: SLF001 — для lineage в следе
        trace_path = artifacts_dump(build_summary(ledger_mode, 0))
        if trace_path:
            print(f"След набора зафиксирован: {trace_path}")
        exit_code = 0 if LEDGER["fail"] == 0 else 1
    except Exception:
        exc_happened = True
        exit_code = 1
        raise
    finally:
        summary = build_summary(ledger_mode, exit_code)
        print("\n" + "=" * 76)
        c = summary["checks"]
        print(f"ИТОГО D-5 [{ledger_mode}]: проверок выполнено {c['executed']} "
              f"(PASS {c['pass']}, FAIL {c['fail']}, SKIP {c['skip']}), "
              f"информационных сообщений {c['info']}, попыток повторного создания "
              f"{summary['recreate_attempts']}, exit code {exit_code}")
        if c["fail"]:
            print(f"ИТОГО D-5: FAILED ({c['fail']} провалов):")
            for f in failures:
                print(f"  - {f}")
        elif c["executed"]:
            print("ИТОГО D-5: ВСЕ КОНТРОЛЬНЫЕ ПРОВЕРКИ PASSED — эталонный набор "
                  "(2 полные цепочки D-1…D-4 + D-10) воспроизводим")
        try:
            artifacts_dump(summary)
        except Exception:
            pass
        if ledger_fh is not None:
            print(f"Первичный лог прогона: {log_path}")
            sys.stdout = sys.stdout.streams[0]  # type: ignore[attr-defined]
            sys.stderr = sys.stderr.streams[0]  # type: ignore[attr-defined]
            ledger_fh.close()
        if mc_cm is not None and (mode != "serve" or exc_happened):
            mc_cm.__exit__(None, None, None)

    if mode == "serve" and exit_code == 0:
        print("\n[serve] Демо-контур жив:")
        print(f"[serve]   API: {MC_BASE}")
        print(f"[serve]   БД:  {MC_DB}")
        print("[serve] Проверки в другом терминале:")
        print(f"[serve]   MC_SMOKE_BASE={MC_BASE} MC_DB_PATH={MC_DB}")
        print("[serve]     python3 tests/demo_reference_d5.py --verify")
        print("[serve] Остановка: Ctrl+C")
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            if mc_cm is not None:
                mc_cm.__exit__(None, None, None)
            print("[serve] Контур остановлен.")

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
