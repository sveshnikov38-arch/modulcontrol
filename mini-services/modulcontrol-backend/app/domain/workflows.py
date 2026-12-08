"""Workflow Engine — переходы состояний, независимые от AI (ТЗ 16 ч.1, 10 ч.2, 10.63, 10.88)."""
from __future__ import annotations

from typing import Any

from app.core.errors import AppError

# Статусные машины из ТЗ (Part 10). Каждая сущность — набор допустимых переходов.
# Формат: ENTITY: {from_state: {to_state: {permission, condition?}}}

WORKFLOW_DEFINITIONS: dict[str, dict] = {
    "LEAD": {
        "initial": "NEW",
        "transitions": {
            "NEW": {"QUALIFICATION": {}, "IN_PROGRESS": {}, "ARCHIVED": {}},
            "QUALIFICATION": {"IN_PROGRESS": {}, "LOST": {}, "ARCHIVED": {}},
            "IN_PROGRESS": {"QUOTATION": {}, "LOST": {}, "ARCHIVED": {}},
            "QUOTATION": {"NEGOTIATION": {}, "LOST": {}, "ARCHIVED": {}},
            "NEGOTIATION": {"WON": {}, "LOST": {}, "ARCHIVED": {}},
            # Восстановление из архива (возвращение в воронку)
            "ARCHIVED": {"NEW": {}},
        },
        "terminal": ["WON", "LOST"],
    },
    "RFQ": {
        "initial": "NEW",
        "transitions": {
            "NEW": {"QUALIFICATION": {}, "IN_PROGRESS": {}},
            "QUALIFICATION": {"IN_PROGRESS": {}, "LOST": {}, "ARCHIVED": {}},
            "IN_PROGRESS": {"CLARIFICATION": {}, "QUOTATION": {}},
            "CLARIFICATION": {"IN_PROGRESS": {}, "QUOTATION": {}},  # ответ клиента → продолжение (ТЗ 11 ч.2)
            "QUOTATION": {"NEGOTIATION": {}, "LOST": {}, "ARCHIVED": {}},
            "NEGOTIATION": {"WON": {"permission": "quote.approve"}, "LOST": {}, "QUOTATION": {}},
            # Восстановление из архива (возвращение в обработку)
            "ARCHIVED": {"NEW": {}},
        },
        "terminal": ["WON", "LOST"],
    },
    "QUOTE": {
        "initial": "DRAFT",
        "transitions": {
            "DRAFT": {"CALCULATED": {}, "APPROVAL_REQUIRED": {}, "CANCELLED": {}},
            "CALCULATED": {"MARGIN_CHECK": {}, "DRAFT": {}},
            "MARGIN_CHECK": {"APPROVAL_REQUIRED": {}, "APPROVED": {"permission": "quote.approve"}, "DRAFT": {}},
            "APPROVAL_REQUIRED": {"APPROVED": {"permission": "quote.approve"}, "DRAFT": {}, "REJECTED": {}},
            "APPROVED": {"SENT": {}, "DRAFT": {}},
            "SENT": {"NEGOTIATION": {}, "WON": {"permission": "quote.approve"}, "LOST": {"permission": "quote.approve"}},
            "NEGOTIATION": {"WON": {"permission": "quote.approve"}, "LOST": {"permission": "quote.approve"}, "SENT": {}},
        },
        "terminal": ["WON", "LOST", "CANCELLED", "REJECTED"],
    },
    "CONTRACT": {
        "initial": "DRAFT",
        "transitions": {
            "DRAFT": {"INTERNAL_REVIEW": {}},
            "INTERNAL_REVIEW": {"LEGAL_REVIEW": {}, "DRAFT": {}},
            "LEGAL_REVIEW": {"APPROVAL": {}, "DRAFT": {}},
            "APPROVAL": {"SIGNED": {"permission": "contract.update"}, "DRAFT": {}},
            "SIGNED": {"ACTIVE": {}},
            "ACTIVE": {"COMPLETED": {"permission": "contract.update"}, "CANCELLED": {}},
        },
        "terminal": ["COMPLETED", "CANCELLED"],
    },
    "PROJECT": {
        "initial": "PLANNING",
        "transitions": {
            "PLANNING": {"ACTIVE": {"permission": "project.update"}},
            "ACTIVE": {"ON_HOLD": {}, "COMPLETED": {"permission": "project.update"}},
            "ON_HOLD": {"ACTIVE": {}, "CANCELLED": {"permission": "project.update"}},
        },
        "terminal": ["COMPLETED", "CANCELLED", "ARCHIVED"],
    },
    "CHANGE_REQUEST": {
        "initial": "DRAFT",
        "transitions": {
            "DRAFT": {"SUBMITTED": {}},
            "SUBMITTED": {"ANALYSIS": {}, "CANCELLED": {}},
            "ANALYSIS": {"APPROVAL_REQUIRED": {}, "CANCELLED": {}},
            "APPROVAL_REQUIRED": {"APPROVED": {"permission": "change.approve"}, "REJECTED": {"permission": "change.approve"}},
            "APPROVED": {"IMPLEMENTED": {}},
        },
        "terminal": ["APPROVED", "REJECTED", "CANCELLED", "IMPLEMENTED"],
    },
    "PROCUREMENT_REQUEST": {
        "initial": "DRAFT",
        # P1.5-1 (контракт place-order, официально заморожен):
        # APPROVED → ORDERED исполняется ТОЛЬКО бизнес-операцией POST place-order.
        # PO создаётся сразу со статусом SENT — это РАЗРЕШЁННОЕ ПРОИЗВОДНОЕ
        # СЛЕДСТВИЕ согласованной заявки (derived result of an approved PR):
        # закупочное согласование выполняется один раз на уровне заявки
        # (procurement.approve), поэтому PO-путь DRAFT→REVIEW→APPROVAL→SENT
        # для заказов, производных от заявки, не дублируется. Никаких скрытых
        # переходов: ORDERED без APPROVED невозможен (assert_transition),
        # APPROVED невозможно без procurement.approve.
        "note": "APPROVED→ORDERED via place-order; PO SENT = derived result of approved PR "
                "(single approval at PR level, permission procurement.approve)",
        "transitions": {
            "DRAFT": {"IN_REVIEW": {}},
            "IN_REVIEW": {"APPROVED": {"permission": "procurement.approve"}, "DRAFT": {}},
            "APPROVED": {"ORDERED": {}, "CANCELLED": {}},
            "ORDERED": {"CLOSED": {}},
        },
        "terminal": ["CLOSED", "CANCELLED"],
    },
    "PURCHASE_ORDER": {
        "initial": "DRAFT",
        "transitions": {
            "DRAFT": {"REVIEW": {}},
            "REVIEW": {"APPROVAL": {}, "DRAFT": {}},
            "APPROVAL": {"SENT": {"permission": "procurement.approve"}, "DRAFT": {}},
            "SENT": {"CONFIRMED": {}, "CANCELLED": {}},
            "CONFIRMED": {"PARTIALLY_RECEIVED": {}, "RECEIVED": {}},
            "PARTIALLY_RECEIVED": {"RECEIVED": {}, "PARTIALLY_RECEIVED": {}},
            "RECEIVED": {"CLOSED": {}},
        },
        "terminal": ["CLOSED", "CANCELLED"],
    },
    "DELIVERY": {
        "initial": "EXPECTED",
        # W15-A1 (ТЗ 10.39, R-10-039): статусы BLOCKED и ACCEPTED_WITH_APPROVAL
        # добавлены АДДИТИВНО (существующие переходы/ворота не изменены):
        #   INSPECTION → BLOCKED                  — inspection-отклонение (расхождение,
        #                                           например WRONG_ITEM) блокирует приёмку;
        #   BLOCKED → ACCEPTED_WITH_APPROVAL      — замена СОГЛАСОВАНА (approved substitution):
        #                                           поставка принимается по согласованию;
        #   BLOCKED → REJECTED                    — разногласие не урегулировано → возврат.
        # В supply.transition: BLOCKED требует основания (reason); ACCEPTED_WITH_APPROVAL
        # требует основания и доказательства согласованной замены (approved
        # EquipmentAlternative по оборудованию позиций поставки) — валидация + аудит.
        "transitions": {
            "EXPECTED": {"IN_TRANSIT": {}},
            "IN_TRANSIT": {"RECEIVED": {"permission": "supply.update"}},
            "RECEIVED": {"INSPECTION": {}},
            "INSPECTION": {"ACCEPTED": {"permission": "supply.update"}, "PARTIALLY_ACCEPTED": {"permission": "supply.update"}, "REJECTED": {"permission": "supply.update"},
                           "BLOCKED": {"permission": "supply.update"}},
            "BLOCKED": {"ACCEPTED_WITH_APPROVAL": {"permission": "supply.update"},
                        "REJECTED": {"permission": "supply.update"}},
        },
        "terminal": ["ACCEPTED", "PARTIALLY_ACCEPTED", "REJECTED", "ACCEPTED_WITH_APPROVAL"],
    },
    "SHORTAGE": {
        "initial": "OPEN",
        # Ручные административные решения по недопоставке (roadmap §19).
        # Машина описывает ТОЛЬКО ручные переходы через POST
        # /shortages/{id}/resolve: отмена потребности (CANCELLED — недопоставка
        # не будет дозаказана: потребность снята/дубликат) или административное
        # разрешение (RESOLVED_ADMIN — факт нехватки остаётся фактом, решение
        # закрывает закупочное сопровождение с обязательным основанием).
        # CANCELLED/RESOLVED_ADMIN/CLOSED НЕ взаимозаменяемы: CLOSED ставит
        # только sync_shortage_lifecycle при ФИЗИЧЕСКОМ покрытии.
        # Автоматический жизненный цикл (аудит поставок: OPEN при недопоставке,
        # PARTIALLY_CLOSED→OPEN; Demand recalc: CLOSED/PARTIALLY_CLOSED) ведётся
        # вне этой машины существующим кодом (delivery_audit_service /
        # demand_service) и защищает ручные статусы от перезаписи селектами по
        # SHORTAGE_OPEN_STATUSES=(OPEN, PARTIALLY_CLOSED).
        "note": "manual decisions only via POST /shortages/{id}/resolve "
                "(reason mandatory); auto lifecycle outside this machine",
        "transitions": {
            "OPEN": {"CANCELLED": {"permission": "supply.update"},
                     "RESOLVED_ADMIN": {"permission": "supply.update"}},
            "PARTIALLY_CLOSED": {"CANCELLED": {"permission": "supply.update"},
                                 "RESOLVED_ADMIN": {"permission": "supply.update"}},
            "CLOSED": {},
            "CANCELLED": {},
            "RESOLVED_ADMIN": {},
        },
        "terminal": ["CLOSED", "CANCELLED", "RESOLVED_ADMIN"],
    },
    "WORK_PACKAGE": {
        "initial": "PLANNED",
        # D-6/Z-1 (W5): каждый переход машины несёт явное право — проверка
        # выполняется эндпоинтом по transition_requirements (без копирования
        # проверок в endpoint). Операционные переходы = execution.update
        # (как раньше blanket-проверка эндпоинта); приёмка результата =
        # execution.approve (ACCEPTED — вход ворот закрывающего акта D-1).
        "transitions": {
            "PLANNED": {"READY": {"permission": "execution.update"},
                        "CANCELLED": {"permission": "execution.update"}},
            "READY": {"IN_PROGRESS": {"permission": "execution.update"}},
            "IN_PROGRESS": {"BLOCKED": {"permission": "execution.update"},
                            "COMPLETED": {"permission": "execution.update"}},
            "BLOCKED": {"IN_PROGRESS": {"permission": "execution.update"},
                        "CANCELLED": {"permission": "execution.update"}},
            # D-6/Z-1: приёмка пакета работ — утверждение результата
            # (execution.approve), не правка исполнения.
            "COMPLETED": {"ACCEPTED": {"permission": "execution.approve"}},
        },
        "terminal": ["ACCEPTED", "CANCELLED"],
    },
    # Исполнительная документация (ТЗ 40 ч.2, 10.44: DOCUMENTATION → VERIFICATION
    # → AS-BUILT → APPROVAL). P0 INTEGRITY HARDENING (15.10.2026, дефект 5):
    # раньше статус менялся свободным PATCH (APPROVED без контроля), а легального
    # пути к APPROVED не было вовсе. Теперь: сверка /as-built/{id}/check —
    # единственный путь к CHECKED/CONFLICT (бизнес-сверка с Project Truth,
    # checked_by пишет сервер), утверждение /as-built/{id}/transition —
    # единственный путь к APPROVED и только из CHECKED (проверенный документ);
    # generic PATCH статуса → 409 ENDPOINT_ONLY.
    "AS_BUILT": {
        "initial": "RECEIVED",
        "note": "check = POST /as-built/{id}/check (RECEIVED/CHECKED/CONFLICT → "
                "CHECKED|CONFLICT), approve = POST /as-built/{id}/transition "
                "CHECKED→APPROVED; generic PATCH статуса — 409",
        "transitions": {
            "RECEIVED": {"CHECKED": {"permission": "execution.update"},
                         "CONFLICT": {"permission": "execution.update"}},
            # D-6/Z-1 (W5): утверждение исполнительной документации — approve-право
            # (критерий A-6: «кнопка Утвердить» вызывает /as-built/{id}/transition
            # CHECKED→APPROVED под execution.approve); сверка/пересверка — update.
            "CHECKED": {"APPROVED": {"permission": "execution.approve"},
                        "CONFLICT": {"permission": "execution.update"}},
            "CONFLICT": {"CHECKED": {"permission": "execution.update"}},
        },
        "terminal": ["APPROVED"],
    },
    "ACT": {
        "initial": "DRAFT",
        # Закрывающий документ (ТЗ W7 «акт → системный REVENUE»): управляемое
        # утверждение — единственный путь к APPROVED, который формирует признанную
        # выручку (Revenue ACTUAL, финансовый канон P1.5). approved_by пишет
        # сервер на SUBMITTED→APPROVED и СОХРАНЯЕТСЯ как исторический факт
        # последнего утверждения при последующих переходах (D-1: маркер
        # необратимой заморозки суммы). APPROVED→REJECTED — аннулирование
        # (производная выручка снимается, семантика P1.5 сохранена);
        # REJECTED→DRAFT — доработка. Утверждение требует amount > 0
        # (защита канона: признанная выручка не может быть нулевой/отрицательной).
        # D-1 (W5, корректирующий коммит): изменение суммы акта, прошедшего
        # утверждение, — ТОЛЬКО отдельной записью-версией POST /acts/{id}/correct
        # (execution.approve, причина обязательна): исходная утверждённая запись
        # аннулируется, но сохраняется неизменной (сумма/номер/approved_by),
        # новая версия N+1 проходит повторное согласование этой машиной
        # (DRAFT→SUBMITTED→ворота D-1→APPROVED); замещённая запись терминальна
        # (переходы/удаление — ACT_SUPERSEDED на уровне эндпоинтов).
        "note": "approve = POST /acts/{id}/transition SUBMITTED→APPROVED "
                "(server-side approved_by, amount>0); generic PATCH статуса — 409",
        "transitions": {
            # D-6/Z-1 (W5, 25.10.2026): раздельные права подачи/утверждения
            # (GAP-046, A-6/DEF-024): подача = execution.submit, утверждение/
            # отклонение/аннулирование = execution.approve (решения утверждающей
            # стороны), доработка после отклонения = execution.update (содержание).
            # Права НЕЗАВИСИМЫ: одно не даёт другого; OWNER/ADMIN владеют каталогом
            # целиком, остальные роли — default-deny до решения владельца.
            "DRAFT": {"SUBMITTED": {"permission": "execution.submit"}},
            "SUBMITTED": {"APPROVED": {"permission": "execution.approve"},
                          "REJECTED": {"permission": "execution.approve"}},
            "APPROVED": {"REJECTED": {"permission": "execution.approve"}},
            "REJECTED": {"DRAFT": {"permission": "execution.update"}},
        },
        "terminal": [],
    },
    # MASTER SPEC S4: машина ISSUE без мёртвых состояний (ТЗ 13 ч.1: NEW..CLOSED;
    # новый промпт §9 группа E — «нельзя формально закрыть вопрос, если исходная
    # причина и требуемые доказательства отсутствуют»).
    #  - ACCEPTED_RISK (принятие риска) — легальный терминальный выход из ЛЮБОГО
    #    открытого статуса, только через POST /issues/{id}/resolve (permission
    #    issue.resolve, обязательное обоснование — серверный resolve-эндпоинт).
    #  - RESOLVED — только из IN_PROGRESS (работа велась) через resolve-эндпоинт;
    #    generic PATCH статуса в RESOLVED больше не проходит (устранён обход
    #    требования обоснования).
    #  - CLOSED — из RESOLVED/REJECTED (финализация) либо из открытых статусов
    #    ТОЛЬКО как результат merge дубля (POST /issues/{id}/merge): ручной dedup
    #    НЕ переводит проблему в RESOLVED (новый промпт §11), дубль закрывается
    #    как объединённый с ссылкой на первичную проблему. Проверка условий —
    #    в серверных эндпоинтах, машина определяет допустимость направления.
    #  - Мёртвый ключ "NEW_ANY" удалён (ни один реальный статус не совпадал).
    "ISSUE": {
        "initial": "NEW",
        "transitions": {
            "NEW": {"UNDER_REVIEW": {}, "CONFIRMED": {},
                    "ACCEPTED_RISK": {"permission": "issue.resolve"},
                    "CLOSED": {"permission": "issue.resolve"}},
            "UNDER_REVIEW": {"CONFIRMED": {}, "REJECTED": {},
                             "ACCEPTED_RISK": {"permission": "issue.resolve"},
                             "CLOSED": {"permission": "issue.resolve"}},
            "CONFIRMED": {"IN_PROGRESS": {},
                          "ACCEPTED_RISK": {"permission": "issue.resolve"},
                          "CLOSED": {"permission": "issue.resolve"}},
            "REJECTED": {"CLOSED": {}},
            "IN_PROGRESS": {"RESOLVED": {"permission": "issue.resolve"},
                            "ACCEPTED_RISK": {"permission": "issue.resolve"},
                            "CLOSED": {"permission": "issue.resolve"}},
            "RESOLVED": {"CLOSED": {}},
        },
        "terminal": ["CLOSED", "ACCEPTED_RISK"],
    },
    # MASTER SPEC S4: машина TASK (ТЗ 4.36/9.58; новый промпт §9 — «проверь
    # жизненные циклы… выполнение работ»). Раньше статусы задач менялись
    # generic PATCH без машины. OVERDUE ставит планировщик серверно (мимо API),
    # в машине не определяется. Новая задача создаётся только в initial.
    "TASK": {
        "initial": "NEW",
        "transitions": {
            "NEW": {"IN_PROGRESS": {}, "DONE": {}, "CANCELLED": {}},
            "IN_PROGRESS": {"DONE": {}, "CANCELLED": {}},
        },
        "terminal": ["DONE", "CANCELLED"],
    },
    "RISK": {
        "initial": "DETECTED",
        "transitions": {
            "DETECTED": {"ASSESSED": {}},
            "ASSESSED": {"MITIGATION_PLANNED": {}, "CLOSED": {"permission": "risk.update"}},
            "MITIGATION_PLANNED": {"MONITORED": {}},
            "MONITORED": {"CLOSED": {"permission": "risk.update"}, "MITIGATION_PLANNED": {}},
        },
        "terminal": ["CLOSED"],
    },
    # Требование RFQ (ТЗ 4.12: UNKNOWN..APPROVED). Значения UNKNOWN/EXTRACTED/
    # MATCHED/APPROVED уже используются контуром (импорт, экстракция, ручной
    # подбор); здесь фиксируется ручной переход человека. CLARIFICATION —
    # требование ожидает ответ клиента (открытое уточнение). Автоматическая
    # смена статусов контрактом не определена — AI пишет EXTRACTED/MATCHED как
    # побочный эффект экстракции (существующее поведение), человек ходит по
    # этой машине через POST /rfqs/{id}/requirements/{rid}/transition.
    "REQUIREMENT": {
        "initial": "UNKNOWN",
        "transitions": {
            "UNKNOWN": {"EXTRACTED": {}, "CLARIFICATION": {}, "SUPERSEDED": {}},
            "EXTRACTED": {"MATCHED": {}, "CLARIFICATION": {}, "UNKNOWN": {}, "SUPERSEDED": {}},
            "MATCHED": {"APPROVED": {}, "CLARIFICATION": {}, "EXTRACTED": {}, "SUPERSEDED": {}},
            "CLARIFICATION": {"EXTRACTED": {}, "MATCHED": {}, "SUPERSEDED": {}},
            "APPROVED": {"MATCHED": {}},
            # SUPERSEDED (HARDENING II §3): требование заменено при повторном
            # извлечении (строка документа изменилась/исчезла). История не
            # удаляется — требование остаётся доступным. Восстановление после
            # проверки — только вручную (SUPERSEDED → EXTRACTED).
            "SUPERSEDED": {"EXTRACTED": {}},
        },
        "terminal": [],
    },
}


class WorkflowError(AppError):
    """Ошибка доменного workflow.

    Унаследована от AppError (422, WORKFLOW_ERROR): глобальный обработчик
    app/core/errors.py отдаёт её клиенту понятным конвертом ошибки,
    а не 500 INTERNAL_ERROR (найдено E2E-тестом перехода WP).
    """

    status_code = 422
    code = "WORKFLOW_ERROR"


def can_transition(entity_type: str, from_state: str, to_state: str) -> bool:
    wf = WORKFLOW_DEFINITIONS.get(entity_type)
    if not wf:
        return True  # без workflow-определения переходы не ограничены
    return to_state in (wf["transitions"].get(from_state) or {})


def transition_requirements(entity_type: str, from_state: str, to_state: str) -> dict[str, Any]:
    """Требования перехода: permission и др. (ТЗ 10.63)."""
    wf = WORKFLOW_DEFINITIONS.get(entity_type) or {"transitions": {}}
    return dict((wf["transitions"].get(from_state) or {}).get(to_state) or {})


def assert_transition(entity_type: str, from_state: str, to_state: str) -> None:
    if not can_transition(entity_type, from_state, to_state):
        raise WorkflowError(f"Недопустимый переход {entity_type}: {from_state} → {to_state}. Workflow не разрешает этот переход.")


def initial_state(entity_type: str) -> str:
    wf = WORKFLOW_DEFINITIONS.get(entity_type)
    return wf["initial"] if wf else "NEW"


def allowed_targets(entity_type: str, from_state: str) -> list[str]:
    wf = WORKFLOW_DEFINITIONS.get(entity_type) or {"transitions": {}}
    return list((wf["transitions"].get(from_state) or {}).keys())


def transition_denied_message(entity_type: str, from_state: str, to_state: str) -> str:
    """Единый человеко-понятный текст отказа FSM (E2E-аудит UX, 08.12.2026).

    Правило: пользователь сразу видит ЛЕГАЛЬНЫЕ варианты, а не только факт отказа.
    - из финального/тупикового статуса — объяснение «переходов из этого статуса нет»;
    - переход в тот же статус — «уже в этом статусе» (для лидов same-status
      обрабатывается идемпотентно в эндпоинте, для остальных остаётся отказом).
    """
    targets = allowed_targets(entity_type, from_state)
    if from_state == to_state:
        if targets:
            return (f"{entity_type} уже в статусе {from_state} — переход в тот же статус "
                    f"не требуется. Доступно из {from_state}: {', '.join(targets)}")
        terminal = ", ".join(WORKFLOW_DEFINITIONS.get(entity_type, {}).get("terminal") or [])
        return (f"{entity_type} уже в финальном статусе {from_state} — повторный переход "
                f"не требуется" + (f" (терминальные статусы: {terminal})" if terminal else ""))
    base = f"Недопустимый переход {entity_type}: {from_state} → {to_state}"
    if targets:
        return f"{base}. Доступно из {from_state}: {', '.join(targets)}"
    terminal = ", ".join(WORKFLOW_DEFINITIONS.get(entity_type, {}).get("terminal") or [])
    return (f"{base}. Из финального статуса {from_state} переходы недоступны"
            + (f" (терминальные: {terminal})" if terminal else ""))
