"""Closure Gate & Override — ЕДИНАЯ точка бизнес-защиты закрытия проекта (P0-4).

Требование протокола P0-4: ни один endpoint или альтернативный путь изменения
статуса проекта не должен позволять перевести проект в COMPLETED при активных
блокерах в обход ворот закрытия.

Модуль — единственный источник оценки блокеров закрытия:
  evaluate_closure_gate()          — детерминированный расчёт блокеров из данных
                                     проекта (недопоставки, открытые критические
                                     проблемы, незакрытые обязательные документы,
                                     финансовые расхождения, прочие критические
                                     ворота готовности);
  active_override()                — легализованный override для проекта;
  enforce_project_closure_gate()   — проверка «можно ли установить COMPLETED».

Все пути установки COMPLETED обязаны проходить через enforce_project_closure_gate:
  - POST /projects/{id}/transition        (projects.py);
  - PATCH  /projects/{id} {"status": ...} (lifecycle_service.enforce_patch_status).
Аудит путей (P0-4 п.9): approval-эндпоинты синхронизируют статус только сущности
"quote" (approvals.py), спец-эндпоинты статус проекта не меняют — других путей нет.

Override здесь НЕ создаётся — только проверяется. Создание — строго через
POST /projects/{id}/closure-override (7-шаговая последовательность + аудит).

Override НЕ исправляет и НЕ удаляет блокеры: недопоставки, проблемы, документы
и финансовые расхождения остаются в системе со своим evidence. Запись фиксирует
осознанное решение бизнеса завершить проект несмотря на блокеры.
"""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service
from app.core.errors import BusinessRuleBlocked
from app.models.finance import Issue
from app.models.projects import ChangeRequest, ClosureOverrideRecord, Contract, Project
from app.models.supply import Shortage

# Переход, на который выдаётся override (конкретный переход, не «закрытие вообще»)
OVERRIDE_TRANSITION = "COMPLETED"

# Статусы issues, которые НЕ считаются открытыми для ворот закрытия
# (та же выборка, что в handover-проверке: RESOLVED не блокирует — решение зафиксировано)
_ISSUE_OPEN_EXCLUDED = ("CLOSED", "REJECTED", "ACCEPTED_RISK", "RESOLVED")

# Типы структурных блокеров (определяются системой, не клиентом)
BLOCKER_SHORTAGE = "SHORTAGE"                    # НЕДОСТАЧА
BLOCKER_OPEN_ISSUE = "OPEN_ISSUE"                # ОТКРЫТАЯ КРИТИЧЕСКАЯ ПРОБЛЕМА
BLOCKER_UNSIGNED_DOCUMENT = "UNSIGNED_DOCUMENT"  # НЕПОДПИСАННЫЙ/ОТСУТСТВУЮЩИЙ ДОКУМЕНТ
BLOCKER_FINANCIAL = "FINANCIAL_DISCREPANCY"      # ФИНАНСОВОЕ РАСХОЖДЕНИЕ
BLOCKER_OTHER_GATE = "OTHER_GATE"                # ДРУГОЙ КРИТИЧЕСКИЙ GATE


async def _open_shortages(session: AsyncSession, project_id: str) -> list[Shortage]:
    return (await session.execute(select(Shortage).where(
        Shortage.project_id == project_id, Shortage.status == "OPEN")
        .order_by(Shortage.created_at))).scalars().all()


async def _open_critical_issues(session: AsyncSession, project_id: str) -> list[Issue]:
    return (await session.execute(select(Issue).where(
        Issue.project_id == project_id, Issue.severity == "CRITICAL",
        Issue.status.notin_(_ISSUE_OPEN_EXCLUDED)).order_by(Issue.created_at))).scalars().all()


async def _open_changes_count(session: AsyncSession, project_id: str) -> int:
    return (await session.execute(select(func.count(ChangeRequest.id)).where(
        ChangeRequest.project_id == project_id,
        ChangeRequest.status.notin_(["APPROVED", "REJECTED", "CANCELLED", "IMPLEMENTED"])))).scalar() or 0


async def evaluate_closure_gate(session: AsyncSession, project: Project,
                                *, persist_check: bool = True) -> dict:
    """Оценка ворот закрытия: структурные блокеры + вердикт (пересчитывается ВСЕГДА).

    Условия блокировки идентичны прежним воротам (аддитивный рефакторинг):
    открытые недопоставки и handover NOT_READY блокировали закрытие до P0-4 —
    они же теперь возвращаются как структурированные блокеры с id/типом/влиянием.

    persist_check=True — handover-проверка пишется в БД (поведение ворот при
    попытке закрытия, как до P0-4); False — оценка без побочных эффектов
    (GET-эндпоинт, оценка override).

    Возвращает {status: BLOCKED|READY_WITH_WARNINGS|READY, blockers: [
        {id, type, description, impact}], warnings, readiness, open_shortages}.
    """
    from app.services.truth_service import compute_handover_result, _missing_documents

    # handover-проверка: то же вычисление, что и прежние ворота
    result = await compute_handover_result(session, project.id)
    if persist_check:
        from app.services.truth_service import run_handover_check

        check = await run_handover_check(session, project.id)
        readiness = {"status": check.readiness_status, "scores": check.scores,
                     "overall": check.overall_score, "reasons": check.reasons}
    else:
        readiness = {"status": result["status"], "scores": result["scores"],
                     "overall": result["overall"], "reasons": result["reasons"]}

    truth = await build_light_truth_margin(session, project.id)
    missing_docs = await _missing_documents(session, project.id)
    shortages = await _open_shortages(session, project.id)
    issues = await _open_critical_issues(session, project.id)
    open_changes = await _open_changes_count(session, project.id)

    blockers: list[dict] = []
    # НЕДОСТАЧА — каждая открытая недопоставка (id = запись Shortage)
    for sh in shortages:
        eq_name = None
        if sh.equipment_id:
            from app.models.equipment import Equipment

            eq_name = (await session.execute(select(Equipment.name).where(
                Equipment.id == sh.equipment_id))).scalar()
        label = eq_name or f"позиция {sh.equipment_id or sh.id[:8]}"
        blockers.append({
            "id": sh.id, "type": BLOCKER_SHORTAGE,
            "description": f"Недопоставка: {label} — не хватает "
                           f"{float(sh.shortage_quantity or 0):g} ед. (статус OPEN)",
            "impact": "Обязательства перед клиентом не выполнены; проект закрыт "
                      "с непоставленным оборудованием",
        })
    # ОТКРЫТАЯ КРИТИЧЕСКАЯ ПРОБЛЕМА
    for iss in issues:
        blockers.append({
            "id": iss.id, "type": BLOCKER_OPEN_ISSUE,
            "description": f"Критическая проблема {iss.number}: {iss.title}",
            "impact": "Критическое отклонение не закрыто и не принято как риск",
        })
    # E2E-аудит (08.12.2026, пункт 1): если договор уже подписан в реестре
    # договоров (FSM ≥ SIGNED), блокер объясняет, что требуется именно ФАЙЛ
    # договора в реестре документов — устраняет «затык непонимания».
    contract_row = None
    if project.contract_id:
        contract_row = (await session.execute(select(Contract).where(
            Contract.id == project.contract_id))).scalars().first()
    # НЕПОДПИСАННЫЙ/ОТСУТСТВУЮЩИЙ ОБЯЗАТЕЛЬНЫЙ ДОКУМЕНТ
    for doc_type in missing_docs:
        blocker = {
            "id": f"doc:{doc_type}", "type": BLOCKER_UNSIGNED_DOCUMENT,
            "description": f"Отсутствует обязательный документ: {doc_type}",
            "impact": "Приёмка-передача без полного пакета документов может быть оспорена",
        }
        if (doc_type == "CONTRACT" and contract_row is not None
                and contract_row.status in ("SIGNED", "ACTIVE", "COMPLETED")):
            blocker["description"] = (
                f"Отсутствует обязательный документ: CONTRACT — договор {contract_row.number} "
                f"подписан в реестре договоров ({contract_row.status}), но его файл не загружен")
            blocker["impact"] = ("Стороны согласовали договор, но подтверждающего файла нет — "
                                 "приёмка-передача без полного пакета документов может "
                                 "быть оспорена")
            blocker["hint"] = ("Загрузите файл договора: Документы → Загрузить, тип CONTRACT, "
                               f"привязка к договору {contract_row.number}")
        blockers.append(blocker)
    # ФИНАНСОВОЕ РАСХОЖДЕНИЕ — отрицательная маржа (FINANCE score 0)
    if truth["margin"] < 0:
        blockers.append({
            "id": "finance:margin_negative", "type": BLOCKER_FINANCIAL,
            "description": f"Финансовое расхождение: маржа отрицательная "
                           f"({truth['margin']:g} ₽)",
            "impact": "Затраты превышают выручку — закрытие фиксирует убыток "
                      "без объяснения расхождения",
        })
    # ДРУГОЙ КРИТИЧЕСКИЙ GATE — измерения handover < 60, не покрытые выше
    scores = readiness["scores"] or {}
    if scores.get("EQUIPMENT") is not None and scores["EQUIPMENT"] < 60:
        blockers.append({
            "id": "gate:EQUIPMENT", "type": BLOCKER_OTHER_GATE,
            "description": f"Подтверждённое оборудование: {scores['EQUIPMENT']:g}% "
                           "от согласованного (установка/подтверждение не завершены)",
            "impact": "Часть оборудования не установлена или не подтверждена актами",
        })
    if scores.get("EXECUTION") is not None and scores["EXECUTION"] < 60:
        blockers.append({
            "id": "gate:EXECUTION", "type": BLOCKER_OTHER_GATE,
            "description": f"Работы завершены: {scores['EXECUTION']:g}% этапов",
            "impact": "Незавершённые работы передаются заказчику без приёмки",
        })
    if scores.get("APPROVALS") is not None and scores["APPROVALS"] < 60:
        blockers.append({
            "id": "gate:APPROVALS", "type": BLOCKER_OTHER_GATE,
            "description": f"Несогласованных изменений: {open_changes}",
            "impact": "Согласования изменений не завершены — объём работ "
                      "не зафиксирован",
        })

    warnings = list(readiness["reasons"] or []) if readiness["status"] == "READY_WITH_WARNINGS" else []
    status = "BLOCKED" if blockers else readiness["status"]
    return {
        "status": status,
        "blockers": blockers,
        "warnings": warnings,
        "readiness": readiness,
        "open_shortages": len(shortages),
    }


async def build_light_truth_margin(session: AsyncSession, project_id: str) -> dict:
    """Маржа проекта — ЕДИНЫЙ канон (PROJECT_CURRENT_MARGIN), тот же расчёт,
    что в Project Truth / finance-summary / /margin (одна точка — finance_canon).

    Признанная выручка (акты APPROVED) − (факт-затраты + незакрытая часть заказов
    нетто по поставкам); ручные ACTUAL-затраты не теряются и не «покрывают» COMMITTED.
    """
    from app.services.finance_canon import compute_project_financials

    canon = await compute_project_financials(session, project_id)
    if canon is None:
        return {"revenue": 0.0, "cost": 0.0, "margin": 0.0}
    return {
        "revenue": canon.revenue["recognized"],
        "cost": canon.cost["current_cost"],
        "margin": canon.margins["current"]["amount"],
        "kind": "PROJECT_CURRENT_MARGIN",
        "committed_open": canon.cost["committed_open"],
        "actual_cost": canon.cost["actual_total"],
        "revenue_prepayments": canon.revenue["prepayments"],
    }


async def active_override(session: AsyncSession, organization_id: str, project_id: str) \
        -> ClosureOverrideRecord | None:
    """Действующий override закрытия для КОНКРЕТНОГО проекта (entity-scoped).

    Валиден только EXECUTED-override данного проекта организации, относящийся
    к переходу COMPLETED при блокерах закрытия. Глобальных override не бывает.
    """
    return (await session.execute(select(ClosureOverrideRecord).where(
        ClosureOverrideRecord.organization_id == organization_id,
        ClosureOverrideRecord.project_id == project_id,
        ClosureOverrideRecord.transition == OVERRIDE_TRANSITION,
        ClosureOverrideRecord.result == "EXECUTED",
    ).order_by(ClosureOverrideRecord.created_at.desc()).limit(1))).scalars().first()


async def enforce_project_closure_gate(session: AsyncSession, project: Project,
                                       to_status: str) -> dict | None:
    """Единая защита: можно ли перевести проект в to_status.

    - to_status != COMPLETED → None (ворота ограничены закрытием);
    - блокеров нет (READY / READY_WITH_WARNINGS) → сводка (легальный путь);
    - блокеры есть + override есть → сводка с пометкой override (легально,
      осознанное завершение с исключением);
    - блокеры есть + override нет → BusinessRuleBlocked 409 со структурным
      перечнем блокеров и подсказкой про управляемый override.

    Organization для поиска override берётся из самого проекта — ворота не
    зависят от того, кто вызвал (transition или PATCH): решение уже зафиксировано.
    """
    if to_status != "COMPLETED":
        return None
    gate = await evaluate_closure_gate(session, project, persist_check=True)
    summary = {
        "readiness": gate["readiness"]["status"],
        "overall": gate["readiness"]["overall"],
        "blockers": gate["readiness"]["reasons"] or [],   # текстовые причины (совместимость)
        "structured_blockers": gate["blockers"],
        "open_shortages": gate["open_shortages"],
    }
    if gate["readiness"]["status"] == "READY_WITH_WARNINGS":
        summary["warnings"] = gate["warnings"]
    if not gate["blockers"]:
        return summary
    override = await active_override(session, project.organization_id, project.id)
    if override:
        summary["override"] = _override_to_dict(override)
        return summary
    descriptions = "; ".join(b["description"] for b in gate["blockers"][:4])
    more = f" (и ещё {len(gate['blockers']) - 4})" if len(gate["blockers"]) > 4 else ""
    raise BusinessRuleBlocked(
        f"Проект нельзя завершить: активных блокеров закрытия — {len(gate['blockers'])}. "
        f"{descriptions}{more}. Устраните блокеры и повторите — либо примените управляемый "
        "override закрытия: POST /projects/{id}/closure-override (право closure.override, "
        "причина по каждому блокеру, влияние, подтверждение, аудит).",
        details={"blockers": gate["blockers"]})


def _override_to_dict(r: ClosureOverrideRecord) -> dict:
    return {
        "id": r.id, "project_id": r.project_id, "transition": r.transition,
        "gate_status": r.gate_status, "blockers_snapshot": r.blockers_snapshot,
        "blocker_resolutions": r.blocker_resolutions,
        "before_state": r.before_state, "after_state": r.after_state,
        "reason": r.reason, "financial_impact": r.financial_impact,
        "schedule_impact": r.schedule_impact, "justification": r.justification,
        "actor": r.actor, "actor_role": r.actor_role,
        "result": r.result, "created_at": r.created_at,
    }


def closure_state(project_status: str, gate_status: str, override_active: bool) -> dict:
    """Однозначная семантика состояний (P0-4, аналог P0-2): три независимых
    измерения + итог, чтобы намеренное «закрыто с исключением» не принимали
    за ошибку или за отсутствие блокеров.

      workflow_status         — где проект в статус-машине (напр. COMPLETED);
      closure_gate_status     — вердикт ворот по текущим данным (BLOCKED
                                сохраняется и после override — блокеры не удалены);
      closure_override_status — ACTIVE (действующий EXECUTED-override) | NONE;
      effective_state         — итог: COMPLETED_WITH_EXCEPTION, если workflow=COMPLETED
                                при действующем override, иначе workflow_status.
    """
    return {
        "workflow_status": project_status,
        "closure_gate_status": gate_status,
        "closure_override_status": "ACTIVE" if override_active else "NONE",
        "effective_state": "COMPLETED_WITH_EXCEPTION"
        if (project_status == "COMPLETED" and override_active) else project_status,
    }


async def record_closure_result(
    session: AsyncSession, project: Project, *,
    gate_status: str = "READY", override_used: bool = False,
    created_by: str | None = None,
) -> dict:
    """Фиксация финансового результата закрытия (ТЗ 9.71; W13-3).

    Срез ЕДИНОГО канона (finance_canon.compute_project_financials) на момент
    закрытия — append-only: новая запись project_closure_results на каждое
    закрытие, история не переписывается. Вызывается из обоих легальных путей
    закрытия: /projects/{id}/transition (COMPLETED) и /closure-override.
    """
    from app.models.finance import ProjectClosureResult
    from app.services.finance_canon import compute_project_financials

    canon = await compute_project_financials(session, project.id, project=project)
    margin_percent = 0.0
    revenue_recognized = cost_current = margin_current = 0.0
    revenue_prepayments = cost_actual = cost_committed_open = 0.0
    currency = getattr(project, "currency", None) or "RUB"
    if canon is not None:
        revenue_recognized = float(canon.revenue.get("recognized") or 0)
        revenue_prepayments = float(canon.revenue.get("prepayments") or 0)
        cost_actual = float(canon.cost.get("actual_total") or 0)
        cost_committed_open = float(canon.cost.get("committed_open") or 0)
        cost_current = float(canon.cost.get("current_cost") or 0)
        margin_current = float(canon.margins.get("current", {}).get("amount") or 0)
        percent = canon.margins.get("current", {}).get("percent")
        margin_percent = float(percent) if percent is not None else 0.0

    override_active = override_used or (await active_override(
        session, project.organization_id, project.id) is not None)
    effective = closure_state(
        "COMPLETED", gate_status if gate_status != "BLOCKED" else "BLOCKED",
        override_active)["effective_state"]

    row = ProjectClosureResult(
        organization_id=project.organization_id, project_id=project.id,
        effective_state=effective, gate_status=gate_status,
        override_used=override_used,
        revenue_recognized=revenue_recognized, revenue_prepayments=revenue_prepayments,
        cost_actual=cost_actual, cost_committed_open=cost_committed_open,
        cost_current=cost_current, margin_current=margin_current,
        margin_percent=margin_percent, currency=currency,
        details={"kind": "PROJECT_CURRENT_MARGIN",
                 "basis": "finance_canon.compute_project_financials",
                 "actual_end_date": str(project.actual_end_date or "")},
        created_by=created_by)
    session.add(row)
    await session.flush()  # id до аудита (audit_logs.entity_id NOT NULL)
    await audit_service.audit(
        session, entity_type="project_closure_result", entity_id=row.id,
        action="CREATE",
        new_value={"project_id": project.id, "effective_state": effective,
                   "revenue": revenue_recognized, "cost": cost_current,
                   "margin": margin_current, "margin_percent": margin_percent},
        organization_id=project.organization_id)
    return {
        "id": row.id, "effective_state": effective, "gate_status": gate_status,
        "override_used": override_used,
        "revenue_recognized": revenue_recognized, "revenue_prepayments": revenue_prepayments,
        "cost_actual": cost_actual, "cost_committed_open": cost_committed_open,
        "cost_current": cost_current, "margin_current": margin_current,
        "margin_percent": margin_percent, "currency": currency,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }
