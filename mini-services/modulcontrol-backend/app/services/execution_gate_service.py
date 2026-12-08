"""Материальные ворота исполнения (P1-6): монтаж и закрытие пакетов работ.

Цепочка (ТЗ 36-40 ч.2, 10.40-10.43): Delivery → Received → Installed Equipment →
Work Package → Acceptance → Handover. Уровни ворот РАЗДЕЛЕНЫ:

  BLOCKED           — монтаж невозможен физически: принятое количество = 0
                      (оборудование не поставлено / поставка не принята);
                      обхода нет — значение не выдумывается;
  OVERRIDE_REQUIRED — монтаж превышает принятую поставку (installed + quantity >
                      delivered): возможен ТОЛЬКО с явным override_reason
                      (фиксируется в notes записи и в audit);
  WARNING           — количественных препятствий нет, но есть факторы риска
                      (отклонённые позиции, непринятые остатки) — монтаж
                      разрешён, предупреждение возвращается в ответе/audit.

Гейт подключён к единственному пути создания InstalledEquipment (generic CRUD
POST /installed-equipment, validate_create) и к переходу WORK_PACKAGE → COMPLETED
(закрытие пакета с непроверенным монтажом — только через override_reason).
"""
from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.execution import InstalledEquipment
from app.models.supply import Delivery, DeliveryItem

logger = logging.getLogger("modulcontrol.execution.gate")

GATE_BLOCKED = "BLOCKED"
GATE_OVERRIDE_REQUIRED = "OVERRIDE_REQUIRED"
GATE_PASS = "PASS"
OVERRIDE_MARKER = "[MATERIAL_GATE_OVERRIDE]"


async def _accepted_and_installed(session: AsyncSession, project_id: str,
                                  equipment_id: str | None) -> dict:
    """Принято (accepted) и уже смонтировано (installed) по позиции оборудования проекта."""
    delivered = 0.0
    rejected = 0.0
    if equipment_id:
        rows = (await session.execute(
            select(DeliveryItem, Delivery)
            .join(Delivery, Delivery.id == DeliveryItem.delivery_id)
            .where(Delivery.project_id == project_id,
                   DeliveryItem.equipment_id == equipment_id,
                   Delivery.status.in_(["ACCEPTED", "PARTIALLY_ACCEPTED"])))).all()
        for item, _dl in rows:
            delivered += float(item.accepted_quantity or 0)
            rejected += float(item.rejected_quantity or 0)
        installed_rows = (await session.execute(
            select(InstalledEquipment).where(
                InstalledEquipment.project_id == project_id,
                InstalledEquipment.equipment_id == equipment_id))).scalars().all()
    else:
        installed_rows = (await session.execute(
            select(InstalledEquipment).where(
                InstalledEquipment.project_id == project_id))).scalars().all()
    installed = sum(float(i.quantity or 0) for i in installed_rows)
    return {"delivered": delivered, "installed": installed, "rejected": rejected}


async def evaluate_material_gate(session: AsyncSession, *, project_id: str | None,
                                 equipment_id: str | None, quantity: float = 1.0,
                                 delivery_item_id: str | None = None) -> dict:
    """Оценка материальных ворот монтажа: BLOCKED / OVERRIDE_REQUIRED / PASS (+warnings)."""
    warnings: list[str] = []
    if not project_id:
        return {"status": GATE_BLOCKED, "reasons": ["Монтаж без проекта невозможен: укажите project_id"],
                "warnings": warnings, "delivered": 0.0, "installed": 0.0, "requested": float(quantity or 0)}
    if not equipment_id:
        # Запись без привязки к позиции каталога не проверяемой поставкой — BLOCKED:
        # материальное происхождение монтажа должно быть прослеживаемым (ТЗ 9.110)
        return {"status": GATE_BLOCKED,
                "reasons": ["Монтаж без equipment_id невозможен: невозможно связать монтаж с поставкой"],
                "warnings": warnings, "delivered": 0.0, "installed": 0.0,
                "requested": float(quantity or 0)}
    state = await _accepted_and_installed(session, project_id, equipment_id)
    delivered, installed = state["delivered"], state["installed"]
    requested = float(quantity or 0)
    if state["rejected"] > 0:
        warnings.append(f"По позиции есть отклонённые количества: {state['rejected']:g} (проверьте соответствие)")
    if delivered <= 0:
        return {"status": GATE_BLOCKED,
                "reasons": ["Материальные ворота (P1-6): оборудование не поставлено или поставка не "
                            "принята (ACCEPTED) — монтаж невозможен. Зарегистрируйте поставку: "
                            "POST /deliveries/{id}/receive → /transition ACCEPTED"],
                "warnings": warnings, "delivered": delivered, "installed": installed,
                "requested": requested}
    remaining = delivered - installed
    if requested > remaining + 1e-9:
        return {"status": GATE_OVERRIDE_REQUIRED,
                "reasons": [f"Материальные ворота (P1-6): принято {delivered:g}, уже смонтировано "
                            f"{installed:g}, требуется {requested:g} — монтаж превышает принятую "
                            f"поставку. Возможен только явный override (gate_override_reason)"],
                "warnings": warnings, "delivered": delivered, "installed": installed,
                "requested": requested}
    return {"status": GATE_PASS, "reasons": [], "warnings": warnings,
            "delivered": delivered, "installed": installed, "requested": requested}


async def evaluate_wp_completion_gate(session: AsyncSession, work_package) -> dict:
    """Ворота закрытия пакета работ (WORK_PACKAGE → COMPLETED).

    BLOCKED: у пакета есть связанный монтаж (InstalledEquipment.work_package_id),
    но есть непроверенные записи — закрытие монтажа без верификации запрещено;
    возможен явный override_reason (фиксируется в readiness пакета + audit).
    WARNING: связанного монтажа нет — пакет закрывается свободно (кабельные/
    пусконаладочные работы не требуют оборудования), факторы риска возвращаются.
    """
    linked = (await session.execute(select(InstalledEquipment).where(
        InstalledEquipment.work_package_id == work_package.id))).scalars().all()
    unverified = [i for i in linked
                  if (i.verification_status or i.status) not in ("VERIFIED", "APPROVED")]
    reasons: list[str] = []
    warnings: list[str] = []
    if linked and unverified:
        reasons.append(
            f"Материальные ворота (P1-6): у пакета {len(unverified)} из {len(linked)} записей "
            "монтажа не верифицированы — закройте верификацию "
            "(POST /installed-equipment/{id}/verify) или закройте пакет с явным override_reason")
        return {"status": GATE_BLOCKED, "reasons": reasons, "warnings": warnings,
                "unverified": len(unverified), "linked": len(linked)}
    if not linked:
        warnings.append("У пакета нет связанного монтажа — материальные ворота не применимы")
    return {"status": GATE_PASS, "reasons": reasons, "warnings": warnings,
            "unverified": 0, "linked": len(linked)}


# Ворота готовности Execution Readiness (W15-A1, ТЗ 10.41, реестр R-10-041):
# перед стартом работ (WORK_PACKAGE → IN_PROGRESS) VERNO проверяет:
#   equipment available / documents available / work package approved /
#   prerequisites complete / required permits.
# Каждый чек → bool + текст блокера; READY=false при любом блокере.
# Чек equipment сохраняет прежнюю семантику execution.py (блокер только когда
# есть согласованная потребность и не поставлено ничего) — существующие процессы
# не ломаются; остальные чеки детерминированы по данным БД (ничего не выдумывается).
WP_READINESS_PERMIT_TYPES = ("PERMIT", "PERMISSION", "НАРЯД-ДОПУСК", "РАЗРЕШЕНИЕ")


async def evaluate_wp_readiness_gate(session: AsyncSession, work_package) -> dict:
    """Execution Readiness (ТЗ 10.41) перед WORK_PACKAGE → IN_PROGRESS.

    Возвращает {"status": GATE_PASS|GATE_BLOCKED, "ready": bool, "checks": {...},
    "blockers": [...]}; каждый чек — {"available": bool, "blocker": str|None}.
    Вызывающая сторона (execution.py wp_transition) фиксирует результат в
    wp.readiness (ТЗ 10.41) и при GATE_BLOCKED поднимает 422 со списком блокеров.
    """
    from app.models.documents import Document, DocumentLink
    from app.models.execution import WorkPackage
    from app.models.projects import Project
    from app.services.truth_service import build_project_truth

    checks: dict[str, dict] = {}
    blockers: list[str] = []

    # 1) Equipment available (ТЗ 10.41; прежняя проверка execution.py сохранена)
    project = (await session.execute(select(Project).where(
        Project.id == work_package.project_id))).scalars().first()
    if project is None:
        blocker = "проект пакета работ не найден"
        checks["equipment_available"] = {"available": False, "blocker": blocker}
        blockers.append(f"Equipment available: {blocker}")
    else:
        truth = await build_project_truth(session, work_package.project_id)
        agreed = float(truth.totals.get("agreed") or 0)
        delivered = float(truth.totals.get("delivered") or 0)
        if agreed > 0 and delivered <= 0:
            blocker = ("Equipment available: оборудование не поставлено "
                       f"(согласовано {agreed:g}, поставлено {delivered:g}) — "
                       "зарегистрируйте поставку: POST /deliveries/{id}/receive → /transition ACCEPTED")
            checks["equipment_available"] = {"available": False, "blocker": blocker}
            blockers.append(blocker)
        else:
            checks["equipment_available"] = {"available": True, "blocker": None,
                                             "agreed": agreed, "delivered": delivered}

    # 2) Documents available: документы проекта (Document entity PROJECT или DocumentLink)
    doc_count = 0
    if project is not None:
        docs = (await session.execute(select(Document.id).where(
            Document.organization_id == project.organization_id,
            Document.entity_type.in_(["PROJECT", "project"]),
            Document.entity_id == project.id,
            Document.deleted_at.is_(None)).limit(1))).scalars().first()
        doc_link = (await session.execute(select(DocumentLink.id).where(
            DocumentLink.organization_id == project.organization_id,
            DocumentLink.entity_type.in_(["project", "PROJECT"]),
            DocumentLink.entity_id == project.id).limit(1))).scalars().first()
        doc_count = 1 if (docs or doc_link) else 0
    if doc_count == 0:
        blocker = ("Documents available: к проекту не привязан ни один документ — "
                   "загрузите документ проекта (entity_type=PROJECT)")
        checks["documents_available"] = {"available": False, "blocker": blocker}
        blockers.append(blocker)
    else:
        checks["documents_available"] = {"available": True, "blocker": None}

    # 3) Work package approved: пакет прошёл утверждение к запуску (машина
    # WORK_PACKAGE PLANNED → READY, ТЗ 10.40) — стартовать можно только из READY
    if (work_package.status or "") != "READY":
        blocker = (f"Work package approved: пакет в статусе {work_package.status} — "
                   "утверждение к запуску (PLANNED → READY) обязательно (ТЗ 10.40)")
        checks["work_package_approved"] = {"available": False, "blocker": blocker}
        blockers.append(blocker)
    else:
        checks["work_package_approved"] = {"available": True, "blocker": None}

    # 4) Prerequisites complete: предшествующие по календарю пакеты работ проекта
    # (planned_end <= planned_start этого пакета) должны быть завершены;
    # календарных предпосылок не заявлено → чек пройден (не выдумываем)
    if work_package.planned_start is not None:
        preds = (await session.execute(select(WorkPackage).where(
            WorkPackage.project_id == work_package.project_id,
            WorkPackage.id != work_package.id,
            WorkPackage.planned_end.is_not(None),
            WorkPackage.planned_end <= work_package.planned_start))).scalars().all()
        unfinished = [p for p in preds
                      if (p.status or "") not in ("COMPLETED", "ACCEPTED", "CANCELLED")]
        if unfinished:
            names = ", ".join(sorted(p.name for p in unfinished))[:300]
            blocker = (f"Prerequisites complete: {len(unfinished)} предшествующих пакетов "
                       f"работ не завершено ({names})")
            checks["prerequisites_complete"] = {"available": False, "blocker": blocker}
            blockers.append(blocker)
        else:
            checks["prerequisites_complete"] = {"available": True, "blocker": None,
                                                "predecessors": len(preds)}
    else:
        checks["prerequisites_complete"] = {"available": True, "blocker": None,
                                            "predecessors": None}

    # 5) Required permits/documents: разрешительные документы проекта
    # (document_type PERMIT/PERMISSION/НАРЯД-ДОПУСК/РАЗРЕШЕНИЕ)
    permit_count = 0
    if project is not None:
        permit_row = (await session.execute(select(Document.id).where(
            Document.organization_id == project.organization_id,
            Document.document_type.in_(WP_READINESS_PERMIT_TYPES),
            Document.deleted_at.is_(None),
            (Document.entity_type.in_(["PROJECT", "project"]))
            & (Document.entity_id == project.id)).limit(1))).scalars().first()
        permit_count = 1 if permit_row else 0
    if permit_count == 0:
        blocker = ("Required permits: разрешительный документ проекта не найден — "
                   f"загрузите документ с document_type одним из {list(WP_READINESS_PERMIT_TYPES)}")
        checks["permits_available"] = {"available": False, "blocker": blocker}
        blockers.append(blocker)
    else:
        checks["permits_available"] = {"available": True, "blocker": None}

    ready = not blockers
    return {"status": GATE_PASS if ready else GATE_BLOCKED, "ready": ready,
            "checks": checks, "blockers": blockers}


# Ворота закрывающего акта (D-1, W5 25.10.2026, docs/decisions/
# W5_OWNER_DECISIONS_2026-10-25.md): переход SUBMITTED→APPROVED требует
# ОДНОВРЕМЕННО (1) проверенный as-built проекта и (2) принятый пакет работ.
# Override утверждённой формулировкой D-1 не предусмотрен — ворота строгие
# (closure.override относится к воротам закрытия проекта и не расширяется).
# Соответствие состояний (код — источник истины, документировано в D-1):
#   «as-built = CHECKED»  ↔ AsBuiltDocument.status ∈ {CHECKED, APPROVED}
#     (APPROVED достижим только из CHECKED, т.е. имплицирует проверенность;
#      RECEIVED/CONFLICT не удовлетворяют); as-built должен существовать.
#   «Work Package = ACCEPTED» ↔ WorkPackage.status == ACCEPTED (1:1, терминальный);
#     акт обязан быть привязан к пакету работ (act.work_package_id).
# Ворота оцениваются в момент перехода ДО любых изменений состояния/финансов:
# отказ (BusinessRuleBlocked 409) не меняет ни акт, ни производную Revenue.
# Исторические APPROVED-акты не перепроверяются задним числом (ворота — только
# в момент перехода).
async def evaluate_act_approval_gate(session: AsyncSession, act) -> dict:
    """Ворота утверждения закрывающего акта (D-1): as-built CHECKED ∧ WP ACCEPTED."""
    from app.models.execution import AsBuiltDocument, WorkPackage

    reasons: list[str] = []

    # Условие 1: as-built проекта проверен (все документы в {CHECKED, APPROVED}, ≥1 есть)
    docs = (await session.execute(select(AsBuiltDocument).where(
        AsBuiltDocument.project_id == act.project_id))).scalars().all()
    as_built_checked = bool(docs) and all(
        (d.status or "") in ("CHECKED", "APPROVED") for d in docs)
    if not docs:
        reasons.append(
            "Ворота закрывающего акта (D-1): исполнительная документация (as-built) "
            "отсутствует — as-built = CHECKED обязателен. Проведите сверку: "
            "POST /as-built/{id}/check")
    elif not as_built_checked:
        detail = ", ".join(sorted({(d.status or "?") for d in docs
                                   if (d.status or "") not in ("CHECKED", "APPROVED")}))
        reasons.append(
            f"Ворота закрывающего акта (D-1): as-built не проверен "
            f"({sum(1 for d in docs if (d.status or '') not in ('CHECKED', 'APPROVED'))} из "
            f"{len(docs)} документов в статусе {detail}) — "
            "as-built = CHECKED обязателен. Проведите сверку: POST /as-built/{id}/check, "
            "конфликты должны быть устранены")

    # Условие 2: пакет работ акта принят (ACCEPTED)
    wp = None
    if not act.work_package_id:
        reasons.append(
            "Ворота закрывающего акта (D-1): акт не привязан к пакету работ — "
            "Work Package = ACCEPTED обязателен. Укажите work_package_id акта "
            "(пакет должен быть принят: WORK_PACKAGE COMPLETED→ACCEPTED)")
    else:
        wp = (await session.execute(select(WorkPackage).where(
            WorkPackage.id == act.work_package_id))).scalars().first()
        if wp is None:
            reasons.append(
                "Ворота закрывающего акта (D-1): пакет работ акта не найден — "
                "Work Package = ACCEPTED обязателен")
        elif (wp.status or "") != "ACCEPTED":
            reasons.append(
                f"Ворота закрывающего акта (D-1): пакет работ «{wp.name}» в статусе "
                f"{wp.status} — Work Package = ACCEPTED обязателен. Приёмка пакета: "
                "POST /work-packages/{id}/transition to_status=ACCEPTED")

    if reasons:
        return {"status": GATE_BLOCKED, "reasons": reasons,
                "conditions": {"as_built_checked": as_built_checked,
                               "work_package_accepted": wp is not None
                               and (wp.status or "") == "ACCEPTED"}}
    return {"status": GATE_PASS, "reasons": [],
            "conditions": {"as_built_checked": True, "work_package_accepted": True}}


# ---------------------------------------------------------------------------
# F-6 (MASTER SPEC PROMPT 2): ворота актов на оборудование.
#
# Акт типа EQUIPMENT/INSTALLATION — приёмка оборудования, поэтому его сумма
# должна подтверждаться реестром фактически установленного оборудования
# (ТЗ 36-38 ч.2). Ворота дополняют D-1 (работают только на переходе
# SUBMITTED→APPROVED, отказ не меняет ни акт, ни финансы):
#   1. Реестр установки в объёме пакета работ НЕ пуст;
#   2. В объёме нет отклонённых/конфликтных позиций (REJECTED/CONFLICT —
#      неразрешённые материальные расхождения, P1-6);
#   3. Есть хотя бы одна ВЕРИФИЦИРОВАННАЯ позиция (без верификации акту
#      нечего подтверждать — «не генерировать — доказывать»).
# Позиции INSTALLED с незавершённой проверкой (PENDING) не блокируют акт,
# но возвращаются как предупреждение (факт незавершённого контроля виден).
EQUIPMENT_ACT_TYPES = ("EQUIPMENT", "INSTALLATION")


async def evaluate_equipment_act_gate(session: AsyncSession, act) -> dict:
    """Ворота акта на оборудование (F-6): акт EQUIPMENT/INSTALLATION сверяется
    с реестром установки пакета работ."""
    reasons: list[str] = []
    stmt = select(InstalledEquipment).where(
        InstalledEquipment.project_id == act.project_id)
    if act.work_package_id:
        stmt = stmt.where(InstalledEquipment.work_package_id == act.work_package_id)
    rows = (await session.execute(stmt)).scalars().all()

    total = len(rows)
    verified = [r for r in rows
                if (r.status or "") in ("VERIFIED", "APPROVED")
                or (r.verification_status or "") == "VERIFIED"]
    rejected = [r for r in rows
                if (r.status or "") == "REJECTED"
                or (r.verification_status or "") == "CONFLICT"]
    pending = [r for r in rows if r not in verified and r not in rejected]

    if total == 0:
        reasons.append(
            "Ворота акта на оборудование (F-6): реестр установки в объёме пакета "
            "работ пуст — акту на оборудование нечего подтверждать (ТЗ 38 ч.2). "
            "Зарегистрируйте монтаж: POST /installed-equipment")
    if rejected:
        reasons.append(
            f"Ворота акта на оборудование (F-6): в объёме пакета работ "
            f"{len(rejected)} позиция(й) с отклонением/конфликтом верификации "
            "(REJECTED/CONFLICT) — приёмка оборудования до устранения "
            "материальных расхождений запрещена. Устраните конфликты "
            "(повторная сверка/проверка: POST /installed-equipment/{id}/verify)")
    if total > 0 and not rejected and not verified:
        reasons.append(
            "Ворота акта на оборудование (F-6): в реестре установки пакета нет "
            "ни одной верифицированной позиции — подтверждающего факта для "
            "приёмки оборудования нет (ТЗ 38 ч.2, статус проверки обязателен). "
            "Проведите проверку монтажа: POST /installed-equipment/{id}/verify")

    if reasons:
        return {"status": GATE_BLOCKED, "reasons": reasons,
                "conditions": {"installed_total": total,
                               "verified": len(verified),
                               "rejected_or_conflict": len(rejected),
                               "pending_verification": len(pending)}}
    return {"status": GATE_PASS, "reasons": [],
            "conditions": {"installed_total": total,
                           "verified": len(verified),
                           "rejected_or_conflict": 0,
                           "pending_verification": len(pending)}}
